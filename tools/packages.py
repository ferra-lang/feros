#!/usr/bin/env python3
"""packages.py — the FerOS package registry (monorepo layout).

FerOS source is split into packages in this one repo (like Ferra's
core packages), approved by Dat 2026-12-12:

  kernel/     core: boot, mm, sched, syscall, ipc, auth, main
  drivers/    one package per driver (serial, timer, ps2,
              virtio-blk, virtio-net, virtio-gpu, virtio-input,
              plus common driver state / ring buffers)
  fs/         ferfs, vfs
  net/        tcpip (kernel stack), dhcp + dns (user programs)
  services/   httpd, httpsd, sshd, cron, fail2ban, supervisor
              (kernel-resident init shell + service supervision)
  gui/        display-server, desktop, apps, ui (unchanged)
  user/       CLI programs only, one package directory each

Every package directory carries a ferra.toml declaring its name,
version and dependencies. This module is the single registry the
build tools share: tools/edition.py validates edition declarations
against it (and checks each declared package's ferra.toml agrees
with it), tools/gen-user.py generates program sources into the
package directories, and scripts/build.sh builds only the packages
an edition declares, from the directories named here.

Honest limit (see docs/FEROS.md §17.1): these are directory
packages, not yet real Ferra packages. Ferra's freestanding build
compiles one .fer file and has no separate compilation / linking
of package libraries into a freestanding image, so kernel-side
packages are source fragments (src/*.fer) that edition.py
assembles, in KERNEL_FRAGMENTS order, into the single kernel
source Ferra compiles; user programs are single generated .fer
files (tools/prelude.fer + src/<name>.body.fer) linked with GNU
ld. The ferra.toml dependencies are therefore semantic (checked
by edition.py) but not yet consumed by Ferra's package manager.

CLI (for gate scripts):
  packages.py dir <name>   print the package directory
  packages.py list         print "name dir" for every package
"""
import os
import sys

# Registry fields:
#   dir       package directory (repo-relative)
#   toml      [package] name in <dir>/ferra.toml (defaults to key)
#   kind      "kernel"  kernel-side fragment package, assembled
#                       into the kernel source; always assembled,
#                       edition modules gate initialisation
#             "module"  kernel-side package an edition declares
#                       by its legacy module name (see "edition")
#             "program" ring-3 program an edition may include;
#                       built/installed only when declared
#             "lib"     source library included into programs
#   edition   legacy edition-declaration name (module/program);
#             defaults to the registry key
#   status    required / optional (edition declarations)
#   requires  edition names that must also be declared
#   deps      semantic package dependencies (ferra.toml
#             [dependencies] must declare exactly these)
#   desc      one-line description
PACKAGES = {
    # ---- kernel core + always-assembled kernel-side packages ----
    "kernel": dict(dir="kernel", kind="kernel", deps=[],
                   desc="kernel core: boot, mm, sched, syscall, ipc, auth, main"),
    "driver-common": dict(dir="drivers/common", toml="common",
                          kind="kernel", deps=["kernel"],
                          desc="shared driver state page + ring buffers"),
    "virtio-input": dict(dir="drivers/virtio-input", kind="kernel",
                         deps=["kernel", "virtio-gpu"],
                         desc="virtio-input tablet/keyboard (modern transport in virtio-gpu)"),
    "ahci": dict(dir="drivers/ahci", kind="kernel",
                 deps=["kernel", "driver-common"],
                 desc="AHCI/SATA storage (blk_rw fallback backend)"),
    "nvme": dict(dir="drivers/nvme", kind="kernel",
                 deps=["kernel", "driver-common"],
                 desc="NVMe storage (blk_rw fallback backend)"),
    "e1000": dict(dir="drivers/e1000", kind="kernel",
                  deps=["kernel", "driver-common", "tcpip"],
                  desc="Intel e1000 NIC (net fallback backend)"),
    "usb": dict(dir="drivers/usb", kind="kernel",
                deps=["kernel", "driver-common"],
                desc="USB xHCI host + HID keyboard/mouse"),
    "gop": dict(dir="drivers/gop", kind="kernel",
                deps=["kernel", "driver-common", "virtio-gpu"],
                desc="UEFI GOP framebuffer (display fallback)"),
    # Track 4 real-hardware drivers (quality-desktop wave).
    "audio": dict(dir="drivers/audio", kind="kernel",
                  deps=["kernel", "driver-common", "virtio-gpu"],
                  desc="virtio-sound playback + Intel HDA probe (SYS_AUDIO)"),
    "power": dict(dir="drivers/power", kind="kernel",
                  deps=["kernel", "driver-common"],
                  desc="ACPI power status + S3 suspend/resume (SYS_POWER)"),
    "wifi": dict(dir="drivers/wifi", kind="kernel",
                 deps=["kernel", "driver-common"],
                 desc="802.11 MAC skeleton + PCI probe (SYS_WIFI)"),
    "bluetooth": dict(dir="drivers/bluetooth", kind="kernel",
                      deps=["kernel", "driver-common"],
                      desc="Bluetooth HCI skeleton + probe (SYS_BT)"),
    "supervisor": dict(dir="services/supervisor", kind="kernel",
                       deps=["kernel", "vfs"],
                       desc="kernel-resident init: embedded shell + service supervision"),
    # ---- edition kernel modules (legacy names kept) ----
    "serial": dict(dir="drivers/serial", kind="module", status="required",
                   requires=[], deps=["kernel", "driver-common"],
                   desc="COM1 serial driver (IRQ4)"),
    "timer": dict(dir="drivers/timer", kind="module", status="required",
                  requires=[], deps=["kernel"],
                  desc="PIT timer ~100 Hz + PIC + CMOS RTC"),
    "ps2": dict(dir="drivers/ps2", kind="module", status="required",
                edition="keyboard", requires=[],
                deps=["kernel", "driver-common"],
                desc="PS/2 keyboard driver (IRQ1)"),
    "virtio-blk": dict(dir="drivers/virtio-blk", kind="module",
                       status="required", requires=[],
                       deps=["kernel", "driver-common"],
                       desc="virtio-blk disk driver (legacy PCI transport)"),
    "ferfs": dict(dir="fs/ferfs", kind="module", status="required",
                  requires=["virtio-blk"], deps=["kernel", "virtio-blk"],
                  desc="FerFS filesystem"),
    "vfs": dict(dir="fs/vfs", kind="module", status="required",
                requires=["ferfs"], deps=["kernel", "ferfs"],
                desc="VFS + devfs + ELF loader"),
    "virtio-net": dict(dir="drivers/virtio-net", kind="module",
                       status="optional", requires=[],
                       deps=["kernel", "driver-common", "tcpip"],
                       desc="virtio-net NIC driver"),
    "tcpip": dict(dir="net/tcpip", kind="module", status="optional",
                  edition="networking", requires=["virtio-net"],
                  deps=["kernel", "virtio-net"],
                  desc="TCP/IP stack (Ethernet/ARP/IPv4/IPv6/ICMP/UDP/TCP)"),
    "virtio-gpu": dict(dir="drivers/virtio-gpu", kind="module",
                       status="optional", requires=[],
                       deps=["kernel", "driver-common"],
                       desc="virtio-gpu framebuffer driver + modern virtio transport"),
    # ---- ring-3 programs (built/installed only when declared) ----
    "shell": dict(dir="services/supervisor", toml="supervisor",
                  kind="program",
                  status="required", requires=[], deps=["kernel", "vfs"],
                  desc="kernel-embedded init shell (no disk file)"),
    "hello": dict(dir="user/hello", kind="program", status="optional",
                  requires=[], deps=[], desc="/bin/hello"),
    "args": dict(dir="user/args", kind="program", status="optional",
                 requires=[], deps=[], desc="/bin/args"),
    "nettest": dict(dir="user/nettest", kind="program", status="optional",
                    requires=["networking"], deps=[],
                    desc="/bin/nettest socket test program"),
    "dnstest": dict(dir="user/dnstest", kind="program", status="optional",
                    requires=["networking"], deps=[],
                    desc="/bin/dnstest DNS diagnostic"),
    "netlisten": dict(dir="user/netlisten", kind="program",
                      status="optional", requires=["networking"], deps=[],
                      desc="/bin/netlisten TCP listen test program"),
    "httpd": dict(dir="services/httpd", kind="program", status="optional",
                  requires=["networking"], deps=[],
                  desc="/bin/httpd + /etc/httpd.conf + /www + /www2"),
    "top": dict(dir="user/top", kind="program", status="optional",
                requires=[], deps=[], desc="/bin/top process monitor (SYS_STATS)"),
    "burn": dict(dir="user/burn", kind="program", status="optional",
                 requires=[], deps=[], desc="/bin/burn CPU/memory load (stats gate)"),
    "service": dict(dir="user/service", kind="program", status="optional",
                    requires=[], deps=[],
                    desc="/bin/service service control CLI (SYS_SERVICE)"),
    "audio-cli": dict(dir="user/audio", toml="audio", kind="program",
                      edition="audio", status="optional",
                      requires=[], deps=[],
                      desc="/bin/audio tone/wav playback + volume (SYS_AUDIO)"),
    "power-cli": dict(dir="user/power", toml="power", kind="program",
                      edition="power", status="optional",
                      requires=[], deps=[],
                      desc="/bin/power status/suspend/poweroff/reboot (SYS_POWER)"),
    "wifi-cli": dict(dir="user/wifi", toml="wifi", kind="program",
                     edition="wifi", status="optional",
                     requires=[], deps=[],
                     desc="/bin/wifi status/scan/selftest (SYS_WIFI)"),
    "bt-cli": dict(dir="user/bt", toml="bt", kind="program",
                   edition="bt", status="optional",
                   requires=[], deps=[],
                   desc="/bin/bt status/scan/selftest (SYS_BT)"),
    "crashy": dict(dir="user/crashy", kind="program", status="optional",
                   requires=[], deps=[],
                   desc="/bin/crashy test daemon (Phase C service gate)"),
    "sh": dict(dir="user/sh", kind="program", status="optional",
               requires=[], deps=[], desc="/bin/sh user-space shell"),
    "login": dict(dir="user/login", kind="program", status="optional",
                  requires=["sh"], deps=[], desc="/bin/login console login"),
    "useradd": dict(dir="user/useradd", kind="program", status="optional",
                    requires=[], deps=[], desc="/bin/useradd create user"),
    "passwd": dict(dir="user/passwd", kind="program", status="optional",
                   requires=[], deps=[], desc="/bin/passwd change password"),
    "setup": dict(dir="user/setup", kind="program", status="optional",
                  requires=["login", "sh"], deps=[],
                  desc="/bin/setup first-time setup wizard"),
    "ferra-pkg": dict(dir="user/ferra-pkg", kind="program",
                      status="optional", requires=[], deps=[],
                      desc="/bin/ferra-pkg package manager"),
    "fw": dict(dir="user/fw", kind="program", status="optional",
               requires=["networking"], deps=[],
               desc="/bin/fw firewall tool"),
    "cron": dict(dir="services/cron", kind="program", status="optional",
                 requires=[], deps=[], desc="/bin/cron cron daemon"),
    "dhcp": dict(dir="net/dhcp", kind="program", status="optional",
                 requires=["networking"], deps=[],
                 desc="/bin/dhcp DHCP client"),
    "dns": dict(dir="net/dns", kind="program", status="optional",
                edition="resolve", requires=["networking"], deps=[],
                desc="/bin/resolve DNS resolver"),
    "v6test": dict(dir="user/v6test", kind="program", status="optional",
                   requires=["networking"], deps=[],
                   desc="/bin/v6test IPv6 test program"),
    "httpsd": dict(dir="services/httpsd", kind="program", status="optional",
                   requires=["networking"], deps=[],
                   desc="/bin/httpsd TLS 1.3 HTTPS server"),
    "sshd": dict(dir="services/sshd", kind="program", status="optional",
                 requires=["networking"], deps=[],
                 desc="/bin/sshd SSH-2 server"),
    "fail2ban": dict(dir="services/fail2ban", kind="program",
                     status="optional", requires=["networking"], deps=[],
                     desc="/bin/fail2ban auth ban daemon"),
    "acme": dict(dir="user/acme", kind="program", status="optional",
                 requires=["networking"], deps=[],
                 desc="/bin/acme ACME client (RFC 8555)"),
    "cryptotest": dict(dir="user/cryptotest", kind="program",
                       status="optional", requires=[], deps=[],
                       desc="/bin/cryptotest crypto vectors + big file"),
    "mkimage": dict(dir="user/mkimage", kind="program",
                    status="optional", requires=[], deps=[],
                    desc="/bin/mkimage on-device FerFS image builder (self-build)"),
    "guitest": dict(dir="tests/guitest", kind="program", status="optional",
                    requires=["virtio-gpu"], deps=[],
                    desc="/bin/guitest Phase E gate program"),
    "display-server": dict(dir="gui/display-server", kind="program",
                           status="optional", requires=["virtio-gpu"],
                           deps=[],
                           desc="/bin/display-server compositor service"),
    "desktop": dict(dir="gui/desktop", kind="program", status="optional",
                    requires=["display-server"], deps=["ui", "apps", "setup"],
                    desc="/bin/desktop shell client"),
    "gui-apps": dict(dir="gui/apps", toml="apps", kind="program",
                     status="optional", requires=["display-server"],
                     deps=["ui"],
                     desc="/bin/gui-apps second GUI client window"),
    "ferbrowser": dict(dir="gui/browser", kind="program",
                       status="optional", requires=["display-server"],
                       deps=["ui"],
                       desc="/bin/ferbrowser FerBrowser shell (Stage 6)"),
    # ---- source libraries ----
    "ui": dict(dir="gui/ui", kind="lib", deps=[],
               desc="vendored ui toolkit + display-client + Inter font"),
    "apps": dict(dir="gui/apps", kind="lib", deps=["ui"],
                 desc="Files/Terminal/Settings windows (included into desktop)"),
}

# Kernel source assembly order: (package, fragment path). This is
# the original kernel/main.fer order — the 2026-12-12 restructure
# partitioned that file along these boundaries without moving a
# line, so assembling every fragment reproduces it byte for byte
# (tools/edition.py generate-kernel then rewrites only the
# EDITION_* constants). Optional-module fragments (tcpip,
# virtio-net, virtio-gpu) are always assembled: core code calls
# into them unconditionally and Ferra freestanding has no
# separate compilation or dead-code elimination to exclude them;
# the edition declaration gates their initialisation instead
# (EDITION_NET / EDITION_GPU), exactly as before the split.
KERNEL_FRAGMENTS = [
    ("kernel", "kernel/src/boot.fer"),
    ("kernel", "kernel/src/mm.fer"),
    ("kernel", "kernel/src/selftest.fer"),
    ("kernel", "kernel/src/sched-consts.fer"),
    ("kernel", "kernel/src/syscall-abi.fer"),
    ("kernel", "kernel/src/sched-state.fer"),
    ("driver-common", "drivers/common/src/driver-state.fer"),
    ("kernel", "kernel/src/state.fer"),
    ("driver-common", "drivers/common/src/ringbuf.fer"),
    ("serial", "drivers/serial/src/serial.fer"),
    ("timer", "drivers/timer/src/pit.fer"),
    ("ps2", "drivers/ps2/src/ps2.fer"),
    ("virtio-blk", "drivers/virtio-blk/src/virtio-blk.fer"),
    ("ahci", "drivers/ahci/src/ahci.fer"),
    ("nvme", "drivers/nvme/src/nvme.fer"),
    ("virtio-gpu", "drivers/virtio-gpu/src/virtio-gpu.fer"),
    ("virtio-input", "drivers/virtio-input/src/virtio-input.fer"),
    ("gop", "drivers/gop/src/gop.fer"),
    ("kernel", "kernel/src/ipc.fer"),
    ("tcpip", "net/tcpip/src/stack.fer"),
    ("tcpip", "net/tcpip/src/ipv6.fer"),
    ("tcpip", "net/tcpip/src/rx.fer"),
    ("virtio-net", "drivers/virtio-net/src/virtio-net.fer"),
    ("e1000", "drivers/e1000/src/e1000.fer"),
    ("usb", "drivers/usb/src/usb.fer"),
    ("audio", "drivers/audio/src/audio.fer"),
    ("tcpip", "net/tcpip/src/sockets.fer"),
    ("tcpip", "net/tcpip/src/netcfg.fer"),
    ("ferfs", "fs/ferfs/src/ferfs.fer"),
    ("vfs", "fs/vfs/src/vfs.fer"),
    ("vfs", "fs/vfs/src/devfs.fer"),
    ("vfs", "fs/vfs/src/elf.fer"),
    ("vfs", "fs/vfs/src/helpers.fer"),
    ("timer", "drivers/timer/src/pic.fer"),
    ("kernel", "kernel/src/sched.fer"),
    ("kernel", "kernel/src/syscall.fer"),
    ("vfs", "fs/vfs/src/lock.fer"),
    ("kernel", "kernel/src/syscall-dispatch.fer"),
    ("kernel", "kernel/src/irq.fer"),
    ("kernel", "kernel/src/tasks.fer"),
    ("kernel", "kernel/src/selftest-progs.fer"),
    ("supervisor", "services/supervisor/src/shell.fer"),
    ("timer", "drivers/timer/src/rtc.fer"),
    ("supervisor", "services/supervisor/src/supervisor.fer"),
    ("kernel", "kernel/src/auth.fer"),
    ("kernel", "kernel/src/ab-slots.fer"),
    ("kernel", "kernel/src/smp.fer"),
    ("kernel", "kernel/src/diskcrypt.fer"),
    ("kernel", "kernel/src/secureboot.fer"),
    ("kernel", "kernel/src/acpi.fer"),
    ("power", "drivers/power/src/power.fer"),
    ("wifi", "drivers/wifi/src/wifi.fer"),
    ("bluetooth", "drivers/bluetooth/src/bluetooth.fer"),
    ("kernel", "kernel/src/main.fer"),
]


def edition_name(pkg):
    return PACKAGES[pkg].get("edition", pkg)


def by_edition_name(name, kind):
    """Registry key for an edition-declared name of the given kind
    ("module" / "program"), or None."""
    for pkg, info in PACKAGES.items():
        if info["kind"] == kind and edition_name(pkg) == name:
            return pkg
    return None


def main(argv):
    os.chdir(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    if len(argv) == 3 and argv[1] == "dir":
        pkg = argv[2]
        if pkg not in PACKAGES:
            pkg = by_edition_name(pkg, "program") or \
                by_edition_name(pkg, "module")
        if pkg is None:
            print(f"unknown package '{argv[2]}'", file=sys.stderr)
            return 1
        print(PACKAGES[pkg]["dir"])
        return 0
    if len(argv) == 2 and argv[1] == "list":
        for pkg in sorted(PACKAGES):
            print(pkg, PACKAGES[pkg]["dir"])
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
