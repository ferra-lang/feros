<div align="center">

# FerOS

**An experimental, server-first x86-64 operating system written in Ferra.**

[Quick start](#quick-start) · [Features](#features) · [Editions](#editions) · [Testing](#tests) · [Documentation](#documentation)

</div>

---

FerOS is a ground-up operating system built with
[Ferra](https://github.com/ferra-lang/ferra) in freestanding mode. It boots
through GRUB/Multiboot2, QEMU PVH or its own UEFI loader; runs isolated
ring-3 processes; and provides storage, networking, system services,
remote administration and an optional graphical desktop.

The system is developed as one integrated source tree, from the kernel and
device drivers to TLS, SSH, desktop applications and build tooling. The
Ferra compiler also runs on FerOS and can compile applications on-device.

> **Project status:** experimental and intended for research and development,
> not production deployment. The completed work is exercised by automated
> QEMU gates, but FerOS has not yet been validated on physical hardware.
> Current scope and remaining work are tracked in
> [docs/BACKLOG.md](docs/BACKLOG.md).

## Design principles

- **One auditable stack.** Kernel, drivers, services and applications are
  implemented in Ferra and versioned together.
- **Server capabilities first.** Networking, service supervision, secure
  remote access and recoverable A/B boot are first-class system features.
- **User-space isolation.** Applications run in ring 3 with separate address
  spaces and access hardware through a defined syscall ABI.
- **Verification before claims.** Features are documented with executable
  QEMU gates; unsupported and unverified areas remain explicit.

## Features

| Area | What works |
|---|---|
| **Kernel** | Long-mode boot, 4 KiB paging (2 MiB pages above 1 GiB, up to 16 GiB), slab heap, preemptive round-robin scheduler, per-process CR3, SMP (APs run kernel work), ACPI (MADT/FADT, poweroff/reboot) |
| **Boot** | GRUB ISO (Multiboot2), QEMU PVH, own UEFI loader with GOP framebuffer, A/B kernel slots, signed-kernel verification (RSA-2048) |
| **Syscalls** | `int 0x80` ABI: process, file, socket, shm, pipe, gpu, input, kill/signals, stats, rename, PTY (negative-errno returns) |
| **Drivers** | Serial, PIT/RTC, PS/2, virtio-blk/net/gpu/input, AHCI (SATA), NVMe, Intel e1000, xHCI USB + HID keyboard/mouse, UEFI GOP |
| **Filesystem** | FerFS on disk + ramdisk (files up to 33 MB, volumes up to 27 MB), AES-256-XTS disk encryption, VFS with mounts, devfs, FHS tree, owner/group/mode checks |
| **Network** | Ethernet, ARP, IPv4, IPv6 (link-local + SLAAC), ICMP, UDP, TCP, DHCP client with renewal, DNS resolver, firewall, fail2ban |
| **Services** | Supervisor + service control CLI, cron, users + login (Argon2id), `ferra-pkg`, A/B kernel slots |
| **Servers** | `httpd` (static files, routing, JSON), `httpsd` (TLS 1.3), `sshd` (password + public-key auth, PTY, SFTP/scp), ACME client (P-256/P-384) |
| **Self-build** | `/bin/mkimage` builds a FerFS disk image on FerOS; `/bin/ferra` compiles programs on FerOS (`--target feros-x86_64`) and rebuilt `/bin/top` from source |
| **Desktop** | Display server/compositor (multi-monitor, native modes, UI scale), sign-in + setup + sign-out, Inter + Vietnamese Telex/VNI IME, Files/Terminal/Settings/System Monitor, pinned ~/Desktop icons |

## Editions

One source tree, four templates, plus your own. Each edition is a
declaration in [`editions/`](editions/), validated by
`tools/edition.py` ([docs/EDITIONS.md](docs/EDITIONS.md)).

| Edition | Contents | Output |
|---|---|---|
| **Minimal** | Required modules only: shell + hello + sh, no networking | `build/minimal/` |
| **Server** (default) | Kernel, network, services, httpd/httpsd/sshd | `build/feros-server.{elf,img,iso}` |
| **Desktop** | Server + virtio-gpu, display server, desktop, GUI apps | `build/desktop/feros-desktop.{elf,img,iso}` |
| **Dev** | Server + Desktop + `/bin/mkimage` self-build tool | `build/dev/` |

Custom: `python3 tools/edition.py new minimal my.toml`, then `add` or
`remove` packages (dependencies checked), then `./scripts/build.sh my.toml`.

## Quick start

Requirements (Linux host):

- Ferra **4.5.0+** binary ([ferra-lang/ferra](https://github.com/ferra-lang/ferra)).
  Set the path with `FERRA=/path/to/ferra`. The compiler-on-FerOS
  gates need a 4.7.0 build that knows `--target feros-x86_64`
  (`FERRA_BIN=...`).
- GNU `as` / `ld`, `python3`
- QEMU: `apt-get install -y qemu-system-x86`
- ISO (optional): `apt-get install -y grub-pc-bin grub-common xorriso`

```sh
./scripts/build.sh            # Server edition
./scripts/build.sh desktop    # Desktop edition
./scripts/build.sh minimal    # also: dev, or a saved my.toml
./scripts/build.sh check      # Server + structural checks
./scripts/make-iso.sh         # GRUB ISO -> build/feros.iso

./tests/qemu/boot.sh          # boot + kernel self-tests
```

## Tests

Every phase has a QEMU gate script in [`tests/qemu/`](tests/qemu/); host-side
peers and drivers live in [`tests/host/`](tests/host/).

| Script | Covers |
|---|---|
| `boot.sh` | F1–F8 kernel self-tests + VGA |
| `f4.sh` … `f8.sh` | Drivers, filesystem persistence, shell, networking, web server |
| `phasea.sh [conc\|ram\|iso]` | Concurrency, large RAM, ISO boot |
| `phaseb.sh` | Edition builds and toggles |
| `phasec.sh all` | Services, users, packages, firewall, cron, A/B slots |
| `phased.sh all` | DHCP, DNS, IPv6, crypto, HTTPS, SSH, fail2ban, ACME |
| `phasee.sh all` | GPU, input, shm, pipe, desktop, editions |
| `group1-server.sh` | Permissions/sticky /tmp, rename, top/burn, PTY job control |
| `group1-desktop.sh` | IME, Files CRUD/editor, Settings, resolution/UI scale, Monitor, sign-out, pinned icons |
| `group1-multi.sh` | Two displays, drag across, layout, native-mode resolution |
| `group2.sh all` | Argon2id, service control, DHCP renewal, SLAAC, packages, SSH, ACME, A/B boot |
| `group3-*.sh` | SMP, disk encryption, signed kernel, exec fault regression |
| `group4.sh` | UEFI, ACPI, AHCI/NVMe, e1000, USB HID, GOP desktop |
| `selfbuild.sh`, `custom-edition.sh` | On-device image build, custom editions |
| `feros-target.sh`, `stage2-largefile.sh`, `stage3-compiler.sh`, `stage4-rebuild.sh` | Ferra programs and the compiler running on FerOS |

## Repository layout

Source is split into packages in this one repo (monorepo, like
Ferra's core packages; FEROS.md §17.1). Every package directory
carries a `ferra.toml` (name/version/dependencies);
`tools/packages.py` is the registry the build tools share.

```
kernel/       core package (boot, mm, sched, syscall, ipc, auth,
              main in src/*.fer) + boot/ISR stubs, linker script
drivers/      one package per driver: serial, timer, ps2, virtio-blk,
              virtio-net, virtio-gpu, virtio-input, ahci, nvme, e1000,
              usb, gop, common
fs/           ferfs, vfs
net/          tcpip (kernel stack), dhcp + dns (user programs)
services/     httpd, httpsd, sshd, cron, fail2ban, supervisor
gui/          display-server, desktop, apps, ui
user/         CLI programs only, one package directory each
rootfs/       files installed into the disk image (etc/, www/, www2/)
editions/     edition declarations (server.toml, desktop.toml)
boot/         GRUB configuration, UEFI loader (efi/)
scripts/      build.sh, check.sh, make-iso.sh
tools/        build-time tools (package registry, edition
              validation/assembly, FerFS image, code generators)
tests/qemu/   QEMU gate scripts
tests/host/   host-side test peers and drivers
docs/         design, per-phase notes and history
```

Kernel-side packages are source fragments assembled by
`tools/edition.py` into the single kernel source Ferra compiles
freestanding; generated programs carry a header saying so: edit
the package's `src/<name>.body.fer` or `tools/prelude.fer`, not
the generated `<package>/<name>.fer`. See FEROS.md §17.1 for
what is a real package vs a directory package today.

## Documentation

- [docs/FEROS.md](docs/FEROS.md): full design, 10 module groups across 4 layers
- [docs/HISTORY.md](docs/HISTORY.md): what each phase delivered
- [docs/BACKLOG.md](docs/BACKLOG.md): done and open work
- [docs/HARDWARE.md](docs/HARDWARE.md): UEFI, ACPI, storage, network, USB, GOP
- [docs/SECURITY.md](docs/SECURITY.md): security audit
- [docs/SELFBUILD.md](docs/SELFBUILD.md): self-build and compiler-on-FerOS
- [docs/EDITIONS.md](docs/EDITIONS.md), [docs/SETUP.md](docs/SETUP.md), [docs/DESKTOP-UI.md](docs/DESKTOP-UI.md)
- [docs/phases/](docs/phases/): decisions, bugs found and measured gates per phase

## Design at a glance

- Monolithic kernel, ring 0 / ring 3, x86-64 ELF64, QEMU + virtio first
- 4 layers: applications → system services → kernel → drivers
- UI lives in user space only; Wayland-style merged display server + compositor
- SMP for kernel work; user tasks still run on the boot CPU. No swap

## Known limits

- Verified on QEMU (TCG) only; real-hardware drivers are tested on emulated devices
- User tasks scheduled on the boot CPU only; up to two virtio-gpu displays (1280×800 backing cap each, never above native); no 3D acceleration
- Passwords use Argon2id (m=8 MiB, t=2 — below OWASP while QEMU TCG is the test target)
- QEMU user networking drops guest UDP on some hosts; UDP gates use a socket peer
- The compiler on FerOS cannot yet compile itself or the kernel (memory cap 56 MiB per program); no bootable ISO built on FerOS
- UEFI image is unsigned; no real GPU acceleration, audio, Wi-Fi or Bluetooth

## Contributing

Issues and focused pull requests are welcome. Before submitting a change,
run the QEMU gate for the affected subsystem and include the exact command
and result in the pull request. Architecture, package and test conventions
are documented under [`docs/`](docs/).

## License

No open-source license has been published yet. Until one is added, the
repository remains all rights reserved by default.
