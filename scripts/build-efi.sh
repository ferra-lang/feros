#!/bin/sh
# scripts/build-efi.sh — build the UEFI loader and an ESP image
# (Group 4). The ESP is a FAT16 image holding:
#   /EFI/BOOT/BOOTX64.EFI   boot/efi/efi-loader.c (fallback path)
#   /EFI/FEROS/KERNEL.ELF   the kernel ELF given as $1
# Boot it with OVMF, e.g.:
#   qemu-system-x86_64 -bios /usr/share/OVMF/OVMF_CODE_4M.fd \
#     -drive file=build/efi-esp.img,format=raw,if=ide \
#     -drive file=build/test-disk.img,format=raw,if=virtio ...
# (tests/qemu/group4.sh uefi does exactly this with pflash.)
# Needs: clang, ld.lld, mtools (mformat/mmd/mcopy).
# Usage: ./scripts/build-efi.sh [kernel.elf] [out-esp.img]
set -e
cd "$(dirname "$0")/.."
KERNEL_ELF="${1:-build/feros.elf}"
OUT_ESP="${2:-build/efi-esp.img}"
for tool in clang ld.lld mformat mmd mcopy; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "FAIL: $tool not installed (needed for the UEFI ESP)" >&2
        exit 2
    fi
done
if [ ! -f "$KERNEL_ELF" ]; then
    echo "FAIL: $KERNEL_ELF missing — run ./scripts/build.sh first" >&2
    exit 2
fi
mkdir -p build/efi
clang --target=x86_64-unknown-windows -ffreestanding \
    -fno-stack-protector -mno-red-zone -O2 -Wall \
    -c boot/efi/efi-loader.c -o build/efi/efi-loader.o
# ld.lld dispatches on argv[0]: as lld-link it links PE/COFF.
ln -sf "$(command -v ld.lld)" build/efi/lld-link
./build/efi/lld-link -subsystem:efi_application -entry:efi_main \
    build/efi/efi-loader.o -out:build/efi/BOOTX64.EFI
rm -f "$OUT_ESP"
# 64 MiB GPT disk with one 32 MiB FAT16 ESP partition at LBA
# 2048 (OVMF does not boot a partitionless FAT superfloppy on
# a fixed disk). GPT written by python3; FAT via mtools at the
# partition offset.
dd if=/dev/zero of="$OUT_ESP" bs=1M count=64 2>/dev/null
python3 - "$OUT_ESP" <<'PYEOF'
import binascii, struct, sys, uuid
path = sys.argv[1]
total_sectors = 64 * 1024 * 1024 // 512
first, last = 2048, 2048 + 32 * 1024 * 1024 // 512 - 1
esp_type = uuid.UUID("C12A7328-F81F-11D2-BA4B-00A0C93EC93B").bytes_le
part_guid = uuid.UUID("4645524F-5300-4000-8000-000000000001").bytes_le
disk_guid = uuid.UUID("4645524F-5300-4000-8000-000000000000").bytes_le
entry = esp_type + part_guid + struct.pack("<QQQ", first, last, 0)
entry += "FEROS ESP".encode("utf-16-le").ljust(72, b"\0")
entries = entry.ljust(128 * 128, b"\0")
def header(my_lba, alt_lba, entries_lba):
    h = b"EFI PART" + struct.pack("<IIII", 0x10000, 92, 0, 0)
    h += struct.pack("<QQQQ", my_lba, alt_lba, 34, total_sectors - 34)
    h += disk_guid + struct.pack("<QIII", entries_lba, 128, 128,
                                 binascii.crc32(entries) & 0xffffffff)
    crc = binascii.crc32(h.ljust(92, b"\0")) & 0xffffffff
    return h[:16] + struct.pack("<I", crc) + h[20:]
with open(path, "r+b") as f:
    mbr = bytearray(512)
    mbr[446 + 4] = 0xEE
    struct.pack_into("<II", mbr, 446 + 8, 1, min(total_sectors - 1, 0xffffffff))
    mbr[510:512] = b"\x55\xaa"
    f.write(mbr)
    f.seek(512); f.write(header(1, total_sectors - 1, 2).ljust(512, b"\0"))
    f.seek(2 * 512); f.write(entries)
    f.seek((total_sectors - 33) * 512); f.write(entries)
    f.seek((total_sectors - 1) * 512)
    f.write(header(total_sectors - 1, 1, total_sectors - 33).ljust(512, b"\0"))
PYEOF
ESP_OFF=1048576
mformat -i "$OUT_ESP@@$ESP_OFF" -F ::
mmd -i "$OUT_ESP@@$ESP_OFF" ::/EFI
mmd -i "$OUT_ESP@@$ESP_OFF" ::/EFI/BOOT
mmd -i "$OUT_ESP@@$ESP_OFF" ::/EFI/FEROS
mcopy -i "$OUT_ESP@@$ESP_OFF" build/efi/BOOTX64.EFI ::/EFI/BOOT/BOOTX64.EFI
mcopy -i "$OUT_ESP@@$ESP_OFF" "$KERNEL_ELF" ::/EFI/FEROS/KERNEL.ELF
echo "built $OUT_ESP ($(wc -c < "$OUT_ESP") bytes, kernel $KERNEL_ELF)"
