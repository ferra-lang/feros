# FerOS audio — Track 4 (quality-desktop wave)

Status 2026-12-15: **playback works on QEMU-emulated
virtio-sound**; Intel HD Audio is probed only. No physical
hardware has been tested; every claim below is QEMU-emulated
until a real machine runs it.

## What works

- **virtio-sound driver** (`drivers/audio`, virtio device type
  25, PCI `1AF4:1059`, QEMU `-device virtio-sound-pci`) over
  the modern virtio transport shared with virtio-gpu. Control
  queue (0) and TX queue (2); event (1) and RX (3) queues are
  not used yet.
- Stream discovery via `PCM_INFO`: first output stream
  offering S16 at 48000 Hz, else 44100 Hz. Fixed v1 format:
  **S16LE stereo** at that rate, 32 KiB device buffer, 4 KiB
  periods.
- **PCM playback path**: `SYS_AUDIO` (51) op 3 writes user
  PCM synchronously, one period at a time, polled used-ring
  completion (the blk/net pattern). The kernel applies the
  master gain while copying into the DMA buffer.
- **Volume control**: master volume 0–100 + mute
  (`SYS_AUDIO` ops 1/2), applied as a linear gain. This is a
  software gain, not a codec mixer control.
- **Intel HD Audio probe**: PCI class 04:03 (QEMU `intel-hda`
  / ich9), BAR0 map, controller reset, codec presence mask
  from `STATESTS`, reported in status. No HDA playback yet;
  with only HDA present, writes return `ENODEV`.
- **`/bin/audio`** (Desktop/Dev editions): `status`,
  `volume <0-100>`, `mute|unmute`, `tone [hz] [ms]` (sine
  with click fades), `play <file.wav>` (PCM S16 mono/stereo,
  nearest-sample resample to the device rate; same-format
  files stream, converted files capped at 48 KiB in v1),
  `stop`.

## Gate

`tests/qemu/track4.sh audio` boots the Desktop edition with
`-device virtio-sound-pci` on QEMU's **wav audiodev** plus an
`intel-hda` + `hda-output` pair, plays a 440 Hz tone at
volume 50 and a 660 Hz wav at volume 100, then analyses the
captured wav host-side (Goertzel per region): both tones must
be present at the right frequency/duration and the half-volume
peak must be roughly half the full-volume peak. Mute/unmute
and `errors=0` are checked through `audio status`.

## Limits (honest)

- One output stream, one writer at a time in practice: no
  per-app streams, no software mixing, no capture/microphone.
- Synchronous polled TX: a write blocks the caller (and, in
  the syscall handler, timer/network progress) for the period
  duration. Interrupt-driven double-buffering with a blocking
  ring is the next step before media/browser audio.
- No jack detection events, no channel maps, no format/rate
  negotiation beyond the fixed S16 stereo choice.
- HDA playback (codec verbs, stream descriptors, pin widgets)
  is not built; real laptops mostly expose HDA, so this is
  the gap that matters for physical hardware.
- Bus 0 / function 0 PCI only, like the other drivers.

## Next steps

1. Interrupt-driven TX ring + per-app streams with a user-space
   mixer service (per-app volume, the roadmap item).
2. Capture path (RX queue) for microphone.
3. HDA playback for real hardware; USB audio class after USB
   bulk/isochronous exists.
