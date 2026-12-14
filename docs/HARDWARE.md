# FerOS hardware support (Group 4, 2026-12-14)

Real-hardware paths, verified on QEMU-emulated devices
(TCG, no KVM on the build host). Gates:
`tests/qemu/group4.sh {uefi|acpi|storage|net|usb|gop}`.
Nothing here has run on physical hardware yet.

## Boot: UEFI

Own EFI loader (`boot/efi/efi-loader.c`, freestanding C,
no gnu-efi) on a GPT ESP image (`build/feros-<edition>-esp.img`:
`/EFI/BOOT/BOOTX64.EFI` + `/EFI/FEROS/KERNEL.ELF`). It loads
the kernel ELF at its linked address, picks a GOP mode
(<= 1280x800, direct framebuffer, BGRX preferred), copies the
ACPI RSDP and the UEFI memory map into a Multiboot2-shaped
boot-info, calls ExitBootServices, and jumps to the kernel.
BIOS/Multiboot2 (GRUB ISO) and QEMU PVH paths are unchanged.
Limits: x86-64 only, unsigned EFI image (no Secure Boot),
fixed kernel path, load options ignored.

## ACPI

RSDP from the Multiboot2 tag, PVH start info, or BIOS scan;
XSDT preferred, RSDT fallback, checksums validated. MADT CPU
IDs feed SMP bring-up (no ACPI: contiguous probing as before).
FADT gives PM1 control + reset register; `poweroff` writes
`\_S5` SLP_TYP|SLP_EN (static DSDT package scan — no AML
interpreter, computed `\_S5` unsupported), `reboot` uses the
reset register, then 8042 pulse, then triple fault.
No ACPI timers/events, no `_PRT` PCI IRQ routing.

## Storage: AHCI + NVMe

Fallback order after virtio-blk: AHCI (PCI 01:06:01, first
SATA port, IDENTIFY, READ/WRITE DMA EXT, FLUSH, no ATAPI,
no NCQ), then NVMe (PCI 01:08:02, admin + one I/O queue pair,
namespace 1, 512-byte blocks only). Both polled, single disk,
bus 0 function 0, behind the same `blk_rw` contract, so
FerFS/Ferra-pkg work unchanged. Gate boots each twice on one
image: file written on boot 1 is read back on boot 2.

## Network: Intel e1000

82540EM/82541/82574L register subset (8086:100E/100F/10D3),
BAR0 MMIO, 32-entry RX/TX rings, polled, MAC from RAL/RAH or
EEPROM. Same TCP/IP stack as virtio-net; fallback when no
virtio-net is present. No checksum/TSO offload, VLAN, or MSI;
igb and Realtek are not implemented. Gate: gateway ping plus
HTTP from the host through slirp hostfwd.

## USB: xHCI + HID

xHCI (PCI 0C:03:30), polled event ring, root-hub enumeration
(Enable Slot, Address Device, descriptors, SET_CONFIGURATION,
SET_PROTOCOL boot, Configure Endpoint), up to 4 HID devices.
Boot keyboard feeds the shared keyboard ring; boot mouse
feeds SYS_INPUT records and the pointer state. Limits: root
hub only (no external hubs), boot protocol only (no report
descriptor parsing), no bulk/isochronous/storage devices.

## Display: GOP framebuffer

On the UEFI path without virtio-gpu, the GOP framebuffer is
the display: a RAM shadow the display server draws into,
SYS_GPU flush copies damaged rects to GOP memory (RGBX
converted, BGRX direct). The mode is whatever the EFI loader
picked at boot — GOP mode setting needs Boot Services, which
are gone after ExitBootServices, so there is exactly one
mode, one display, no hardware cursor, no vsync or page
flipping, and flush is a CPU copy through a cache-disabled
mapping (slower than virtio-gpu transfer).

Real-GPU limits, honestly: there is no GPU driver. No 2D/3D
acceleration, no GPU compute, no multi-monitor on the GOP
path, no EDID beyond the firmware mode list. A modern NVIDIA
card would need NVIDIA's signed GSP firmware unmodified plus
a large driver effort; Intel/AMD integrated graphics would
need their own display-engine drivers. GOP is the standard
firmware-framebuffer answer until then — it is what the
desktop runs on for real hardware today.

## Not done

Audio, Wi-Fi, Bluetooth (BACKLOG, later). Physical-hardware
bring-up (real SATA/NVMe/NIC quirks, firmware variance) is
untested; QEMU devices are well-behaved.
