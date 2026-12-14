# Self-build: FerOS builds its own disk image

Status: delivered subset, gated 2026-12-14
(`tests/qemu/selfbuild.sh`). FerOS assembles its own FerFS
disk image from an edition declaration, on FerOS itself,
with a tool written in Ferra (`/bin/mkimage`,
`user/mkimage/`). No xorriso, no grub-mkrescue, no host
image tools are involved in that step.

## What works

`mkimage` runs on FerOS and:

- parses an edition declaration (the `editions/*.toml`
  format; a small TOML subset: sections, strings, booleans,
  string lists, comments);
- validates it against an embedded copy of the package
  registry (edition names + `requires`, kept in sync with
  `tools/packages.py`): unknown names, duplicates, missing
  required components, unmet dependencies and an
  inconsistent `httpd_autostart` are errors, mirroring
  `tools/edition.py`;
- assembles a FerFS disk image with the same structure
  `tools/mkferfs.py` produces (superblock, inode table,
  free-space bitmap, direct + indirect + chained-indirect
  files, directory blocks), the same default config
  (`/etc/passwd`, locked `/etc/shadow` 0600, firewall,
  crontab, network defaults, service declarations,
  `/boot/boot.conf`), `/etc/edition` (manifest, with a
  `built by: mkimage` provenance line) and
  `/etc/edition.toml` (the canonical declaration, so the
  image can rebuild itself);
- copies the declared package ELFs from `/bin` on the
  running system (plus `/etc/httpd.conf` and `/www*` when
  httpd is declared) — a declared package that is not
  installed on the builder is an error, never silently
  dropped;
- streams the image to a file
  (`mkimage build <decl> <out.img>`) or over TCP
  (`mkimage send <decl> <ip:port>`; host side:
  `python3 tools/recv-image.py <port> <out.img>`), which is
  how an image leaves the machine. The send protocol is a
  1000-byte header block naming the size, then paced
  1000-byte chunks (FerOS TCP keeps one unacked segment and
  `SYS_SEND` caps at 1024 bytes);
- accepts `--packages a,b,c` and `--name X` overrides (the
  custom-edition workflow on-device) and `--sectors N` to
  pad the image to a target disk size.

Every host-built edition image now also carries its
declaration at `/etc/edition.toml`
(`tools/mkferfs.py --edition-decl`, passed by
`scripts/build.sh`), so any installed system that includes
the `mkimage` package (the `dev` template does) can rebuild
its own edition image in place:

```
mkimage check /etc/edition.toml
mkimage build /etc/edition.toml /home/feros.img
mkimage send  /etc/edition.toml 10.0.2.2:9000
```

The gate builds a builder edition on the host, boots it,
runs `mkimage check`/`build`/`send` on FerOS (including a
dependency-violating override that must be rejected),
verifies the received image's structure on the host, boots
the self-built image (first-time setup, root login,
`/bin/hello`), and runs `mkimage check /etc/edition.toml`
inside it — the self-build loop closes.

## Honest limits (what is NOT done)

- **The Ferra compiler does not run on FerOS.** This is the
  main gap against the original backlog item. The pinned
  compiler is a 5.9 MB Linux ELF: larger than the FerFS
  maximum file size (1,176,064 bytes), built for the Linux
  syscall ABI (FerOS has its own), and its Ferra-written
  source tree is ~30 MB. There is also no assembler/linker
  on FerOS (the host build links with GNU `as`/`ld`).
  Packaging the compiler therefore needs, in order: a Ferra
  target for FerOS user space (syscall ABI + runtime), a
  compiler build that fits FerFS file/disk limits (or a
  larger FerFS), and an assembler/linker port. Until then
  `mkimage` assembles **prebuilt** package ELFs already
  installed on the builder; it does not compile anything.
- **The kernel is not rebuilt on-device.** Kernel modules
  and `httpd_autostart` are compiled into the kernel as
  `EDITION_*` constants by the host build. `mkimage` warns
  when the declared modules differ from the running
  system's `/etc/edition`; such an image must be booted
  with a kernel built for its declaration
  (`./scripts/build.sh`). Declared *packages* are genuinely
  selected on-device.
- **No bootable ISO from FerOS.** A GRUB ISO carries ~291
  files (GRUB modules, fonts, the El Torito boot image,
  5.9 MB total) — host artifacts that do not fit FerFS
  limits and cannot be generated on-device today. The
  self-built artifact is the FerFS **disk image**; boot it
  with a kernel ELF (`qemu -kernel feros.elf -drive
  file=<img>,if=virtio,format=raw`) or put it next to a
  host-built ISO. Host ISO creation still uses
  grub-mkrescue/xorriso (`scripts/make-iso.sh`).
- **Exact-size disks.** The kernel requires the superblock
  total to equal the disk capacity (capped at 16384
  sectors), so an image must be presented/written at
  exactly its sector count. Default images are exact-fit
  plus headroom for runtime writes; `--sectors 16384` pads
  to the usual 8 MiB disk, but that size only fits via
  `send` (a FerFS file holds at most 2297 sectors).
- Desktop wallpaper/icon assets (`/share/feros/*`) are not
  copied yet (mkimage warns); the Desktop edition still
  needs a host build for its assets. The Vietnamese sample
  file `mkferfs.py` installs in `/home` is not reproduced.
- No A/B kernel slots in the self-built image
  (`mkferfs.py --slots` equivalent).

## Sizes

A minimal self-built image (shell + hello + sh + login +
setup + mkimage + top) is well under 1 MiB; the exact
sector count is printed by `mkimage` and checked by the
gate. Images are capped at the 16384-sector FerFS volume
and 120 inodes, like host-built images.
