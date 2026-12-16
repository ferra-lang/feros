# Bluetooth (Track 4 groundwork)

Status: **design + HCI skeleton only. No Bluetooth driver
exists yet, and QEMU cannot test one** — QEMU 8.2 has no
Bluetooth device (checked 2026-12-15 against
`qemu-system-x86_64 -device help`: no virtio-bluetooth, no
usb-bt; QEMU's old BlueZ-based emulated HCI was removed
years ago). This document says plainly what is built,
what the full stack should look like, and in what order.

## What exists today

`drivers/bluetooth/src/bluetooth.fer` (kernel fragment,
SYS_BT 54, `/bin/bt`):

- Probe for a virtio-bluetooth device (virtio type 40, PCI
  1AF4:1068) and PCI class 0D:11 Bluetooth. Bus 0 /
  function 0 like the other drivers. In QEMU it reports
  `present=0`. USB Bluetooth (class E0:01) cannot even be
  probed yet: the xHCI driver enumerates HID only and has
  no bulk/isochronous transfer support, which HCI over USB
  requires.
- HCI H4 transport skeleton, all bounds-checked pure
  functions on byte buffers:
  - command packet builder (opcode OGF/OCF, param length),
  - event header parser with declared-length validation,
  - Command Complete parser (num packets, opcode, status),
  - LE Advertising Report parser (event/address type,
    BD_ADDR, AD data, RSSI),
  - ACL header build/parse (handle, packet-boundary flag),
  - ACL fragment reassembly into an L2CAP payload
    (first/continuing fragments, handle tracking, length
    and overflow checks).
- Boot self-test over synthetic packets (9 checks: Reset
  command bytes, parameterised command, Command Complete,
  malformed-event rejection, LE advertising report with a
  complete-local-name AD structure, malformed LE reports,
  ACL roundtrip, reassembly, reassembly errors). Gate:
  `tests/qemu/track4.sh bt` checks `hci-selftest=9/9`,
  `bt status`, `bt selftest`, and that `bt scan` fails
  honestly with ENODEV.

`/bin/bt status|scan|selftest`. `scan` returns ENODEV when
no controller is present (always, in QEMU) and ENOSYS if
one ever is, until an HCI transport driver lands.

## Target stack

```
Settings UI / bluetooth service
  discovery list, pairing prompts, device management
        |
Profiles: HOGP (keyboards/mice), A2DP (audio), HID,
  file transfer later
        |
ATT/GATT + SMP (pairing, bonding, key storage)
        |
L2CAP (channels, segmentation, credit-based flow)
        |
HCI (this skeleton grown up)
  command/event flow control, ACL/SCO queues
        |
Transport driver
  USB (bulk + isochronous) | UART H4 | virtio-bluetooth
```

Design decisions:

- **Transport first, and it is gated on USB.** Most real
  controllers are USB (class E0:01: bulk endpoints for
  ACL, interrupt endpoint for events, isochronous for
  SCO voice). That needs bulk + isochronous transfers in
  the xHCI driver, which do not exist yet — that USB work
  is the prerequisite for any real Bluetooth. UART H4
  (many laptop combo cards) and virtio-bluetooth (if a
  future QEMU adds it) plug into the same HCI layer.
- **HCI + L2CAP in kernel, profiles in user space.**
  Timing and flow control (HCI command credits, ACL
  buffer counts from the controller) live in the kernel;
  SMP pairing UI, bonding-key storage and profiles live
  in a restartable bluetooth service. Bonding keys are
  stored per-user with the same permissions discipline as
  the rest of the system (0600, root-managed service).
- **LE first.** BLE scanning, GATT client and HOGP
  (keyboards/mice — the desktop-relevant profile) before
  BR/EDR classic. A2DP audio after the audio track's
  per-app mixing exists; SCO voice last.
- **Security:** LE Secure Connections (ECDH) only, no
  legacy Just-Works downgrade for bonded devices,
  numeric-comparison pairing UI in Settings. The Ferra
  crypto packages already carry the needed primitives.
- **Power:** controller quiesce on S3 suspend and
  re-init on resume, like the audio driver; wake-on-
  Bluetooth is out of scope for v1.

## Testing without a QEMU device

- The HCI skeleton self-test (synthetic packets) runs at
  every boot and in the track4 gate.
- Next step before transport work: a **virtual HCI
  controller** in-kernel (a scripted fake that answers
  Reset, Read BD_ADDR, LE scan enable and injects
  advertising reports), so the HCI command flow, L2CAP
  and GATT client can be gated in QEMU end to end.
- Real-controller bring-up can only be verified on
  physical hardware (USB dongle or laptop combo card);
  until then no Bluetooth claim beyond this document is
  made.

## Order of work

1. xHCI bulk + isochronous transfers (USB prerequisite,
   shared with other USB device classes).
2. Virtual HCI controller + HCI command flow control,
   LE scan, gated in QEMU.
3. L2CAP + ATT/GATT client + SMP pairing, gated over
   the virtual controller.
4. USB HCI transport on real hardware; HOGP input into
   the existing input path; Settings UI.
5. A2DP once audio mixing exists.
