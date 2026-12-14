#!/bin/sh
# tests/qemu/group4.sh — Group 4 real-hardware gates (QEMU-emulated
# devices; driver in tests/host/group4-drive.py). Subcommands:
#   uefi     OVMF boot via the EFI loader + ESP to the shell
#   acpi     RSDP/XSDT/MADT/FADT parse, SMP ids, reboot, poweroff
#   storage  AHCI + NVMe disks: probe, roundtrip, FerFS persist
#   net      Intel e1000 NIC: ARP, ping, HTTP via hostfwd
#   usb      xHCI + HID keyboard/mouse via QEMU monitor input
#   gop      OVMF + GOP framebuffer Desktop + screenshot
# Usage: ./tests/qemu/group4.sh <subcommand>
# Run ./scripts/build.sh first (Server artifacts in build/).
set -e
cd "$(dirname "$0")/../.."
case "${1:-}" in
uefi|acpi|storage|net|usb|gop)
    [ -f build/feros.elf ] || { echo "FAIL: build/feros.elf missing (run ./scripts/build.sh)"; exit 2; }
    if [ "$1" = gop ] && [ ! -f build/desktop/feros-desktop.elf ]; then echo "FAIL: desktop kernel missing (run ./scripts/build.sh desktop)"; exit 2; fi
    exec python3 tests/host/group4-drive.py "$1"
    ;;
*)
    echo "usage: $0 uefi|acpi|storage|net|usb|gop" >&2
    exit 2
    ;;
esac
