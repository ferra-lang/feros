# FerOS power management — Track 4 (quality-desktop wave)

Status 2026-12-15: ACPI power status and S3 suspend/resume
work on QEMU q35 (emulated). No physical hardware tested.
Poweroff/reboot correctness comes from Group 4 ACPI
(`\_S5` SLP_TYPa/b, FADT reset register) and is re-verified
by this track's gate.

## What works

- **ACPI power status** (`drivers/power`, `SYS_POWER` 52):
  FADT PM1 event/control blocks, `\_S3`/`\_S4` SLP_TYPa/b from
  the DSDT, FACS presence, SCI interrupt, and DSDT presence
  scan for battery (`PNP0C0A`), AC adapter (`ACPI0003`),
  thermal zone, lid/power/sleep buttons and EC. On QEMU q35
  all of battery/AC/thermal/lid/buttons/EC are **absent**
  (gate-verified) and reported as such.
- **S3 suspend to RAM** (`power suspend`, root): FACS waking
  vector → AP trampoline at 0x8000 (patched with an A20-enable
  stub, since firmware resume may enter with A20 off) →
  `power_resume_entry` → restored main-loop context (saved
  registers/return address live in the power state page, not
  on the stack: the suspending pass reuses its stack region
  for its own calls before entering S3, which would clobber
  a stack-saved context). Resume
  re-initialises PIC/PIT/serial/keyboard/LAPIC/TSS and the
  polled drivers QEMU resets across S3 (blk, net, audio, usb,
  and virtio-gpu when it was up). The session, tasks and RAM
  contents survive; AP CPUs do not resume (marked offline,
  user tasks run on the BSP anyway).
- **`/bin/power`** (Desktop/Dev): `status`, `suspend`,
  `poweroff`, `reboot`.

## Gate

`tests/qemu/track4.sh power`: q35 `-smp 2` + virtio-sound,
booted from the GRUB ISO — QEMU reloads the `-kernel` ELF
(zeroing BSS, including the main stack) on the S3 wake
reset, which no real boot path does, so `-kernel` boot
cannot resume.
Checks status (`s3=yes`, `battery=no` on QEMU), suspends,
wakes via QEMU monitor `system_wakeup`, then verifies the
shell, `resumes=1`, exec-from-disk (blk reinit) and audio
status (virtio-sound reinit) after resume; finally reboot
back to shell and poweroff with QEMU exit 0.

## Limits (honest)

- **No AML interpreter**: battery charge, AC online state,
  thermal readings and lid state cannot be evaluated
  (`_BST`/`_PSR`/`_TMP` are AML methods). Presence only.
  Real laptop support needs at least a bounded AML evaluator
  for the power methods, or EC register access per model.
- Wake sources: only firmware/QEMU wakeup is verified.
  Lid/power-button/RTC wake needs SCI + GPE handling, which
  is not built (no ACPI event interrupts yet).
- S4 (hibernate) SLP types are parsed but hibernation is not
  implemented (needs a resume image on disk).
- No CPU idle states (C-states), frequency scaling, display
  brightness, or thermal throttling.
- Suspend is served by the main loop; a wedged main loop
  would delay it. Device re-init after resume allocates fresh
  queues (old pages leak per suspend cycle).
- Desktop display after resume: virtio-gpu is re-initialised
  when it was up, but the display server's surfaces are not
  re-created by this track; a full desktop resume test is
  still owed.

## Next steps

1. SCI/GPE event handling (power button, lid, battery events).
2. Bounded AML evaluator for `_BST`/`_BIF`/`_PSR`/`_TMP`, or
   EC-based battery readout where documented.
3. RTC wake alarm, brightness via GPU/backlight driver,
   C-state idle in the scheduler.
