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

## Compiler-on-FerOS stages

- **Stage 1 done (2026-12-14): Ferra target for FerOS user
  space.** `ferra build prog.fer --target feros-x86_64` on
  the Linux host emits an ELF64 FerOS user program (load
  base 0x2000000, `int 0x80` FerOS syscall ABI via a
  runtime translation trampoline, bump heap in the
  loader-mapped region, args from the argv page). Hosted
  subset: `println!`, `std::env::args`, heap types,
  `std::fs` read/write/append, stdin, `std::time` at FerOS
  resolution, sleep/yield, atomics, single-threaded
  Mutex/channels. Not yet: `std::net`, thread spawn/async,
  `read_dir`, `current_dir` (compile errors), and the
  target exists only in the Rust compiler — the
  Ferra-written compiler and `--emit-asm` ports are the
  Stage 3 port. Design: Ferra repo
  `docs/design/FEROS-TARGET.md`. Gate:
  `tests/qemu/feros-target.sh` compiles hello, fib(10)=55
  and a file-reading program on the host and runs all
  three on FerOS in QEMU (serial evidence
  `build/screenshots/stage1-serial.log`).
- **Stage 2 done (2026-12-14): FerFS large files.**
  The chained-indirect layout is unchanged; the chain cap
  rises 16 -> 512 blocks, so the format maximum file is
  65,289 blocks = 33,427,968 bytes (was 1,176,064). The
  bitmap extends into the old padding sectors 23-31
  (skipping sector 22, the disk-encryption header), 13
  bitmap sectors in all, so a volume holds at most 53,280
  sectors = 27,279,360 bytes. No field changes meaning and
  the superblock version stays 1: the kernel now honours
  the superblock geometry (`total`, `bitmap_sectors`)
  instead of assuming 16,384 sectors, and
  `tools/mkferfs.py --sectors N` builds a large volume
  (default stays the legacy 16,384 sectors, byte-identical
  to a pre-Stage-2 image; `--slots` requires the legacy
  size because the A/B slot offsets are fixed). A blank
  disk still formats at the legacy size, so formatting
  never swallows the A/B slot area; large volumes are
  created explicitly with `--sectors`. Sequential large
  I/O stays linear via a chain-block cache and a bitmap
  allocation hint in the FS state page. Gate:
  `tests/qemu/stage2-largefile.sh` (13/13, QEMU TCG,
  minimal kernel, 53,280-sector volumes): an 8 MiB file
  embedded by mkferfs checks in the guest (FNV-1a32
  a7b89dc5), an 8 MiB file written on FerOS reads back
  with the same checksum, both persist across reboot, a
  16 MiB embedded file checks (ee549dc5), and a 16 MiB
  file written on FerOS checks; the host extracts every
  file and verifies the bitmap used-set equals the
  reachable block set. Serial evidence:
  `build/screenshots/stage2-boot*.log`. Measured on the
  loaded gate host with `cache=unsafe` (see the gate
  script): 8 MiB write 25.9 s / check 15.0 s, 16 MiB
  write 53.9 s / check 29.9 s. With the default QEMU
  cache on the workspace filesystem, host fsync per
  sector write made an 8 MiB write exceed 15 min
  (6.1 MiB in 900 s) — FerFS writes bitmap + container +
  data sector per 512-byte block, so large-file write
  throughput is host-cache-bound, not format-bound.

- **Stage 3 done (2026-12-14): the Ferra-written compiler
  runs on FerOS and compiles programs on-device.** The
  `feros-x86_64` target was ported into the Ferra-written
  compiler (`ferra-src-clean/`: driver plumbing, the
  `int 0x80` translation trampoline, the FerOS ELF writer),
  bootstrap stage2 == stage3 byte-identical on Linux
  (5,849,528 bytes). Both compilers also gained the
  stdlib pieces the compiler itself needs on FerOS:
  `read_dir` over `SYS_LIST`, `current_dir` returning
  `"/"` (no per-process cwd), `run_capture` as a failure
  stub (so `ferra test` cannot execute test binaries
  on-device), and `--feros-heap <MiB>` (1..56) for the
  PT_NOTE heap request. `/bin/ferra` in the gate image is
  built by stage-1 of the Ferra-written compiler with
  `--target feros-x86_64 --feros-heap 48`: 5,852,344
  bytes, in a 53,280-sector volume with the gate sources.
  Gate: `tests/qemu/stage3-compiler.sh` — 5 host checks +
  19/19 guest checks, QEMU TCG, minimal kernel, 512 MiB
  RAM. On FerOS: `ferra --version` prints `ferra 4.7.0`;
  `ferra build /home/stage3.fer --target feros-x86_64`
  (fib + file IO + `read_dir`/`current_dir`) took 30.0 s
  wall including exec (the loader eagerly zeroes the
  48 MiB heap) and the output printed `fib=55`, the file
  contents, `cwd=/` and the `/home` entries, and wrote a
  copy the shell then read back; as a stretch,
  `examples/wordfreq.fer` compiled on-device in 39.2 s
  and printed `3 the / 2 fox / 1 quick`. Serial evidence:
  `build/screenshots/stage3-serial.log`. Host-side checks
  the same day: Rust unit tests 547/547, Ferra-written
  compiler e2e 175/175, LSP harness 144/144.
- **Stage 4 done (2026-12-15): a real FerOS package is
  rebuilt on FerOS, and mkimage uses the Stage 2 limits.**
  The package is `/bin/top`: its shipped source
  `user/top/top.fer` (24,800 bytes, the generated single
  file = `tools/prelude.fer` + `src/top.body.fer`) is
  compiled unchanged on FerOS by `/bin/ferra`
  (5,847,728 bytes, heap 48 MiB), installed as `/bin/top`
  via `/bin/sh` `rm`/`mv` (the recovery shell has no
  rm/mv builtins), and `top --once` behaves the same
  before and after. Three compiler gaps blocked this;
  all are fixed (Ferra repo
  `docs/design/FEROS-TARGET.md` §10): `int imm8` joined
  the direct-emitter `asm!` whitelist in both compilers
  (the prelude issues every syscall as
  `asm!("int 128...")`); the Ferra-written compiler's
  std::io buffered-prelude trigger now mirrors the Rust
  AST-based trigger instead of scanning interned strings
  (it injected the prelude into every FerOS program,
  whose prelude defines `read_line`; `top.fer` now checks
  as 127 items in both compilers, was 143); and the
  FerOS program stack reservation rose 256 KiB -> 2 MiB
  in both compilers, because codegen recursion overflowed
  256 KiB on-device and silently corrupted the allocator
  state in the writable `.rodata` tail below the stack,
  dying with a spurious "out of memory" in runtime
  emission. The driver also no longer runs the Linux
  emitter before overwriting it for freestanding/FerOS
  targets. `mkimage` now uses the Stage 2 FerFS limits:
  package cap 1,176,064 -> 33,427,968 bytes, layout cap
  2,297 -> 65,289 blocks, volume cap 16,384 -> 53,280
  sectors, bitmap extension sectors 23-31 (skipping the
  encryption header at 22), superblock `bitmap_sectors`
  written from the volume total; legacy-size images are
  unchanged in structure. Gate:
  `tests/qemu/stage4-rebuild.sh` — 9 host checks + 25/25
  guest checks (boot 1) + 7/7 (inner boot), QEMU TCG,
  minimal kernel, 512 MiB RAM. Measured in the passing
  run: on-device `top.fer` rebuild 87.2 s (45.9 s and
  46.6 s in two earlier runs the same night; TCG timing
  varies with host load), rebuilt `top` 62,584 bytes vs
  host-built 44,040 bytes; `mkimage` assembled a
  20,000-sector image in 22.8 s embedding the 5,847,728-
  byte compiler as `/bin/burn` (no shipped package
  exceeds the old cap, so the compiler under a registry
  name is the multi-MB package), host verification:
  inner total=20000, bitmap_sectors=5, used_blocks=12084,
  embedded burn bytes identical, inner `/bin/top` is the
  on-device-rebuilt binary; the self-built image then
  boots, `hello` runs, and the rebuilt `top --once`
  works inside it. Serial evidence:
  `build/screenshots/stage4-serial.log` and
  `stage4-inner-serial.log`. Note the output image must
  go to `/home`, not `/tmp` (a 256 KiB ramdisk). Host
  checks the same night: Rust unit tests 549/549,
  bootstrap stage2 == stage3 byte-identical
  (5,844,912 bytes), fib=55, wc=4 13 75, stage3 gate
  re-run 5 host + 19/19 guest, selfbuild gate re-run
  20/20 (legacy-size mkimage images unchanged).

- **Stage 5 done (2026-12-16): demand-paged big heap; the
  compiler checks its own sources on FerOS.** A PT_NOTE
  heap request above 56 MiB (up to 1536 MiB;
  `--feros-heap` cap raised in both compilers) places the
  heap at 64 GiB (`USER_BIGHEAP_BASE`, above the 16 GiB
  identity map, so it collides with no argv/httpd/FB/SHM
  window and needs no PMM reservation for the pages
  underneath). The loader maps only image + stack; heap
  pages are demand-mapped in 4 MiB chunks. A not-present
  ring-3 fault inside the heap, or a syscall whose buffer
  argument points at untouched heap pages (read into a
  freshly reserved Vec), defers to main like exec — the
  fault handler never allocates, so there is no PMM race
  with main — main maps the chunk, and the faulting
  instruction / `int 0x80` (RIP rewound over it)
  re-executes. Demand pages are not on the load list;
  reap walks the heap page tables and frees exactly what
  is present, logging mapped/freed pages. Threads inherit
  the process heap size. The loader also unmaps a stack
  guard page (first page above the file image) for
  Ferra direct ELFs, so stack overflow faults instead of
  corrupting the `.rodata` tail (Stage 4 root cause);
  prelude/as-ld ELFs keep their `.bss` layout. Old
  binaries are unaffected: no pre-Stage-5 compiler could
  request more than 56 MiB, so the request size alone
  selects the heap base in both runtimes. Gate:
  `tests/qemu/stage5-big-heap.sh`, QEMU TCG, minimal
  kernel, 3072 MiB RAM. Measured 2026-12-16 on the loaded
  shared host: the probe
  (`tests/feros-target/big-heap-probe.fer`, heap
  1024 MiB) touched 320 MiB of heap densely and printed
  `probe len=41943040 pagesum=573440` in 31.3 s;
  `/bin/ferra` (6,717,656 bytes, heap 1536 MiB, built by
  the Rust compiler) ran `ferra check /home/src/main.fer`
  over its own sources (33 files, 3,846,906 bytes, in the
  image as `/home/src/*.fer`) and printed
  `ok: parsed 2398 items, typechecked ok, borrowchecked
  ok` in 1378.8 s wall under TCG (1814.2 s in the
  gate-script run, 8/8 guest checks, same loaded host). Host reference the same
  day: stage-1 checking `main.fer` peaked at 777.2 MiB
  RSS (29.9 s), so the check needs ~14x the old 56 MiB
  cap. Serial evidence:
  `build/screenshots/stage5-serial.log`. The Ferra-repo
  runtime hunks (`src/elf.rs`, `src/main.rs`,
  `ferra-src-clean/codegen_codegen.fer`) landed in Ferra
  commit `2457a1c` together with allocator v2 (the files
  were shared with that track); the `driver.fer` cap
  raise is a separate Ferra commit.

## Kernel / self-rebuild feasibility (Stage 4 assessment, updated Stage 5)

Measured on the host with the Ferra-written compiler
(stage2) unless stated; RSS is peak child RSS.

- **Compiler memory: check unlocked (Stage 5), full
  self-build still blocked.** The demand-paged big heap
  raises the cap 56 MiB -> 1536 MiB and the compiler now
  checks its own sources on FerOS (above). A full
  self-build still does not fit: on the host 2026-12-16
  stage-1 building `main.fer` was OOM-killed at
  3,684.5 MiB peak RSS on the shared host (allocator v2;
  the Stage 4 assessment measured 1,702.7 MiB with the
  older allocator), so codegen needs well over the
  1536 MiB heap cap — the cap itself is bounded by
  `heap_bytes` being i32 in the Ferra-written codegen.
  Unlock: a compiler memory diet (arena/freeing
  discipline, streaming phases, dropping the expanded
  program before codegen) and/or widening heap_bytes to
  i64 plus a higher cap. Vec growth is a concrete
  contributor: doubling realloc plus exact size-class
  free lists retain ~2x the live buffer (measured with
  the Stage 5 probe: 320 MiB live OOMed a 1024 MiB heap
  without reserve-first).
- **No freestanding path in the on-device compiler.**
  The Ferra-written compiler has no `--emit-asm` at all
  ("unknown flag"), and the kernel build is
  `--emit-asm` + GNU `as`/`ld` with `kernel/boot.s`,
  `kernel/isr.s` and `kernel/linker.ld`. Direct
  freestanding compilation of the assembled kernel
  (`build/minimal/kernel-main.fer`, 1,011,420 bytes at
  Stage 5) fails in codegen: `cannot parse asm! operand
  'feros_boot_flags'` (symbol operands in `asm!`), at
  1,457.6 MiB host RSS when it fails (2026-12-16,
  stage-1; the Stage 4 assessment measured 456.8 MiB
  with the older allocator). Checking the same kernel
  source (`check --target freestanding-x86_64`, 1,613
  items) peaks at only 123.2 MiB RSS, so an on-device
  kernel *check* fits the Stage 5 big heap; it is
  codegen/asm, not memory, that blocks a kernel build.
  There is no
  assembler or linker on FerOS. Unlock, in order:
  symbol operands in the direct emitter, then either an
  on-device assembler/linker or a direct-emitter kernel
  layout that replaces boot.s/isr.s/linker.ld.
- **Kernel fragment assembly is host Python.**
  `tools/edition.py` concatenates the 50
  `KERNEL_FRAGMENTS` sources and rewrites `EDITION_*`
  constants per edition; there is no Python on FerOS and
  `mkimage` embeds only registry packages from `/bin`.
  Unlock: port the fragment assembly (a small Ferra
  program could do the concatenation) once the compiler
  can build kernel-sized inputs.
- **Source size is not the blocker it was recorded as.**
  The compiler sources are 49 files / 3,934,674 bytes —
  they fit one 27,279,360-byte volume (the earlier
  "~30 MB tree" counted stage binaries). All FerOS
  `.fer` sources are 120 files / 4,353,764 bytes. The
  binding constraint is the 120-inode cap: 49 compiler
  files plus a system image's files fit, but a full
  FerOS tree (120 `.fer` files before any system files)
  does not. Unlock: raise the inode cap (format change)
  or ship sources as a tar-like archive file.
- **mkimage legacy caps are gone (Stage 4, above).**
  Remaining mkimage limits: 120 inodes, prebuilt ELFs
  only (it compiles nothing), no kernel/ISO assembly.
- **Stack guard: done (Stage 5)** for Ferra direct ELFs
  (PT_NOTE present): the loader unmaps the first page
  above the file image, below the 2 MiB stack
  reservation. Prelude/as-ld ELFs are unchanged.

Ordered unlock list for on-device kernel/self-rebuild:
(1) compiler memory diet (full self-build heap) and/or
i64 heap_bytes + higher cap; (2) `asm!` symbol operands
in the direct emitter; (3) on-device fragment assembly;
(4) inode cap or source archive; (5) assembler/linker
or direct kernel layout. The larger loader heap window
from the Stage 4 list is done (Stage 5).

## Honest limits (what is NOT done)

- **The compiler checks itself on FerOS (Stage 5) but
  cannot yet build itself or the kernel there.** It runs
  on FerOS, compiles ordinary single-file programs
  (Stage 3), rebuilds a real user package from source
  (Stage 4), and with the 1536 MiB demand-paged big heap
  parses/typechecks/borrowchecks its own 33 source files
  on-device. A full self-build needs well over that heap
  (host stage-1 self-build OOM-killed at 3,684.5 MiB RSS
  2026-12-16), and the kernel additionally needs the
  missing freestanding/`--emit-asm` path, on-device
  fragment assembly and relief from the 120-inode cap
  (see the feasibility assessment above). Syscall
  buffers in the big heap fault in at syscall entry, but
  only the argument pages (+64 KiB span) are pre-mapped;
  a buffer the kernel copies through a path that does
  not validate with user_ptr_ok first is not covered.
  `mkimage` still
  assembles **prebuilt** package ELFs; it does not
  compile anything. `std::net` and thread spawn/`async`
  remain compile errors on the FerOS target, `munmap`
  leaks until exit (bump heap), and QEMU TCG is the only
  verification — no physical hardware.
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
- **mkimage builds Stage 2-size images (Stage 4).**
  On-device `mkimage` caps files at 33,427,968 bytes and
  volumes at 53,280 sectors, the format maxima; the
  A/B slot offsets are unchanged, so a large self-built
  volume must not be placed where slots are expected.
- **Volume size comes from the superblock.** The kernel
  mounts a volume at its superblock total (up to 53,280
  sectors) when the disk holds at least that much, so an
  image may be followed by A/B slots; a superblock
  claiming more than the disk holds is rejected. An old
  (pre-Stage-2) kernel still rejects a large volume and
  would format it — do not downgrade a disk carrying a
  large volume or a file with more than 16 chain blocks.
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
gate. Self-built and host-built images both go to
53,280 sectors (`mkimage --sectors` /
`mkferfs.py --sectors`). Both are capped at 120 inodes. A big-heap program's
resident pages are bounded by guest RAM, not the
1536 MiB window: untouched chunks cost no frames.
