# Wi-Fi (Track 4 groundwork)

Status: **design + MAC-layer skeleton only. No Wi-Fi driver
exists yet, and QEMU cannot test one** — QEMU 8.2 has no
802.11 device at all (checked 2026-12-15 against
`qemu-system-x86_64 -device help`: no wifi/wlan/802.11,
ath9k or iwl device; USB Wi-Fi passthrough would need real
hardware). This document says plainly what is built, what
the full stack should look like, and in what order.

## What exists today

`drivers/wifi/src/wifi.fer` (kernel fragment, SYS_WIFI 53,
`/bin/wifi`):

- PCI probe for real controllers: class 02:80 (other
  network, where most Wi-Fi chips report), class 0D
  wireless (0D:20 802.11a, 0D:21 802.11b/g, 0D:80 other),
  known vendor ids (Intel, Atheros, Qualcomm, Realtek,
  Broadcom, MediaTek, Ralink). Bus 0 / function 0 like the
  other drivers. In QEMU it reports `present=0`.
- Bounds-checked 802.11 MAC skeleton, all pure functions on
  byte buffers:
  - management-frame validation (length, protocol version,
    type/subtype),
  - probe-request builder (wildcard or directed SSID,
    supported-rates IE, locally administered station MAC),
  - beacon / probe-response parser: BSSID, SSID, DS
    channel, capability, RSN presence, beacon interval,
    with information-element walking that rejects overruns
    and trailing partial IEs,
  - scan-result cache (8 entries, dedupe by BSSID),
  - station state machine (idle → scanning → auth →
    assoc → connected, deauth/disconnect/timeout paths),
  - CRC-32/FCS compute and verify.
- Boot self-test over synthetic frames (8 checks: CRC
  vector, probe build, wildcard/oversized SSID, beacon
  parse, malformed-frame rejection, FCS, cache dedupe,
  state machine). Gate: `tests/qemu/track4.sh wifi`
  checks `mac-selftest=8/8`, `wifi status`, `wifi selftest`,
  and that `wifi scan` fails honestly with ENODEV.

`/bin/wifi status|scan|selftest`. `scan` returns ENODEV
when no controller is present (always, in QEMU) and ENOSYS
if one ever is, until a chipset driver lands.

## Target stack

```
Settings UI / network service
  scan list, join, forget, per-network credentials
        |
WPA supplicant (user space)
  WPA2-PSK (PBKDF2 + 4-way handshake), WPA3-SAE later,
  EAP-TLS for enterprise much later
        |
802.11 MAC (kernel, this skeleton grown up)
  scan/auth/assoc state machine, MLME, power save,
  CCMP/GCMP encryption, A-MPDU aggregation, rate control
        |
chipset driver (kernel)
  DMA rings, firmware loading, calibration, interrupts
        |
Ethernet translation -> existing TCP/IP stack
  (net/tcpip, same interface as virtio-net/e1000)
```

Design decisions:

- **Chipset choice comes first and is a hardware
  decision.** Prefer a chipset with open firmware and
  documented registers (Atheros ath9k-class is the
  classic example: no signed firmware blob, full MAC in
  the driver). Intel iwlwifi and most Realtek/Broadcom
  parts need signed firmware loaded at runtime; that is
  acceptable only if Dat accepts binary firmware in the
  image, and it must be a separate, clearly labelled
  package — Ferra/FerOS code itself stays hand-written.
- **MAC in kernel, supplicant in user space.** The kernel
  owns timing-critical MLME (auth/assoc, power save,
  aggregation); key derivation and the 4-way handshake
  live in a user-space supplicant service talking to the
  kernel over a SYS_WIFI extension, so credential handling
  is restartable and auditable. Pairwise/group keys are
  handed down once and installed in hardware or the CCMP
  software path.
- **Crypto:** CCMP (AES-CCM) first, GCMP later; TKIP/WEP
  never. Ferra packages already carry AES/SHA-256/PBKDF2
  building blocks (see the crypto packages); reuse, do
  not reimplement.
- **Data path:** present an Ethernet-like interface to
  the existing TCP/IP stack (802.11 ↔ 802.3 translation
  in the MAC), so DHCP/DNS/sockets work unchanged.
- **Regulatory:** channel/power tables per country code,
  defaulting to the most restrictive common set until the
  user sets a region in Settings. No monitor mode or
  frame injection in v1.
- **Power save:** PS-Poll / U-APSD basics after basic
  connectivity; interacts with the power track (S3 must
  quiesce the radio and re-init on resume like audio).

## Testing without a QEMU device

- The MAC skeleton self-test (synthetic frames) runs at
  every boot and in the track4 gate.
- Next step before any chipset work: a **virtual radio**
  (hwsim-style) — two in-kernel MAC instances exchanging
  frames through a loopback medium — so scan/auth/assoc,
  the supplicant handshake and the Ethernet translation
  can be gated in QEMU end to end without RF hardware.
- Real-chipset bring-up can only be verified on physical
  hardware; until then no Wi-Fi claim beyond this
  document is made.

## Order of work

1. Virtual radio + MLME completion (auth/assoc frames,
   open-system first) with QEMU gate.
2. WPA2-PSK supplicant service + CCMP, gated over the
   virtual radio.
3. Chipset driver for the chosen hardware (firmware
   loading decision first), verified on a real machine.
4. Settings UI (scan list, join dialog), power-save,
   S3 quiesce/resume.
