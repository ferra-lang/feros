# FerOS Desktop — quality roadmap

Direction set by Dat, 2026-12-15: **Desktop puts user experience
first, and performance is part of user experience.** The target is
an experience comparable to Windows/macOS. "Lightweight/compact" is
internal implementation discipline, not an excuse for missing
features (see FEROS.md §0).

This document plans the quality-desktop wave in dependency order.
Sizes are honest order-of-magnitude estimates for a small team with
AI assistance, QEMU-gated at every step; real-hardware numbers come
only after drivers run on physical machines.

## Wave order and why

1. **GPU acceleration** — foundation. Animation, glass/blur, the
   browser and media all need it; CPU compositing measured in QEMU
   (hover ~10.8 fps, large window 0.3–0.8 fps) cannot deliver the
   target experience.
2. **Browser** — the single most expected desktop application.
   Built new in layers in pure Ferra (below); each layer usable.
3. **Desktop applications** — editor, media, mail, office basics.
   Partly parallel with the browser once GPU compositing exists.
4. **Real-hardware drivers** — Wi-Fi, audio, Bluetooth. Parallel
   track; QEMU-emulated devices first, physical machines after.

## 1. GPU acceleration

Scope, in order:

- virtio-gpu 2D acceleration: hardware blits, scaled/alpha
  compositing of window surfaces in the display server; damage-rect
  compositing moved off the CPU.
- Frame pacing: vsync-aligned presentation, measured fps targets
  (60 fps window animation at 1920×1080 on real hardware as the
  acceptance bar; QEMU numbers reported separately and honestly).
- Glass/blur effects (backdrop blur, translucency) on the GPU path,
  with the existing flat theme as fallback and a Settings toggle.
- virtio-gpu 3D (virgl) exploration for OpenGL-class workloads;
  open GPU compute API later (no CUDA — FEROS.md §12.2.4).
- Real GPU drivers (Intel/AMD first, open documentation) after the
  virtio path is solid; NVIDIA via signed GSP firmware unmodified
  (FEROS.md §12.2).

Gates: QEMU screendump pixel checks per effect; fps measurement
harness in the animation gate; desktop-ui regression stays green;
input latency measured during animation.

Size: 2D compositing is a medium project (weeks). 3D/real drivers
are large (months) and hardware-dependent.

Status (Track 1, 2026-12-15): first slice landed and QEMU-gated
(tests/qemu/gpu.sh). Honest protocol limit: virtio-gpu 2D has no
blit/fill/alpha commands — host work is TRANSFER/FLUSH/SET_SCANOUT
plus the hardware cursor plane, and all three are now used
(batched present, device-composited cursor, accel command list
with CPU fallback, caps query). Glass/blur ships as shell-side
downsample backdrop blur + tint with a Settings toggle and flat
fallback (default off). Virgl first steps (feature negotiation,
capset query, context + 3D resource probe) are in the driver but
unverified on a GL device: this host has no /dev/dri and no
libEGL, so QEMU refuses virtio-gpu-gl-pci ("egl: no drm render
node available") and plain virtio-gpu-pci reports virgl=0,
cursor=1. SUBMIT_3D compositing, vsync (no refresh source in
virtio-gpu), 1920x1080/60 fps on real hardware, and real GPU
drivers remain open. Animation fps before/after (same gate,
QEMU TCG, guest-tick elapsed; host shared with other tracks, so
treat as order-of-magnitude): hover 10.8 -> 11.6 fps,
launcher 5.1 -> 10.8/10.6 fps, large window open/close
0.3-0.8 -> 0.8-1.2 fps (minimize 1.6, restore 1.3, screen
transition 0.8-1.4). The remaining cost is guest-CPU
compositing under TCG emulation; these numbers say nothing
about real-hardware frame rates. Gates: gpu.sh 27/27
(virgl boot skipped, no host GL), animation.sh 38/39 (one
serial-log interleave flake on the animations-off sync
check; toggle, persistence and instant close all passed).

## 2. Browser (written new, in layers)

Explicit non-goal: **porting Chromium or Firefox.** Both are tens
of millions of lines of C++/Rust needing a full POSIX/libc stack,
hundreds of libraries and GPU infrastructure; porting either is a
multi-year project that would destroy FerOS's auditability. Servo's
architecture (Rust, parallel layout, WebRender-style GPU rendering)
is the reference to learn from, not a codebase to embed.

Layers, each shippable:

1. **Document layer:** HTML parser (error-recovering), DOM, CSS
   parser + cascade, block/inline/flex layout, text shaping on the
   Inter atlas path (TrueType rasterizer is Dat's team's track),
   image decoding (PNG/JPEG), HTTPS fetch over Ferra TLS 1.3,
   scrolling, links, history, tabs. Reads documentation/news/simple
   sites well.
2. **Script layer:** JavaScript engine in pure Ferra (parser,
   bytecode VM, GC for JS objects only — Ferra itself stays no-GC),
   DOM bindings, events, timers, fetch/XHR. Interactive sites start
   working.
3. **Web platform layer:** forms, cookies/storage, WebSocket,
   canvas 2D, media elements, workers, service workers,
   WebAssembly. Modern web apps become usable.
4. **Hardening:** process isolation per tab/site, sandboxing,
   permission prompts (camera/mic/location), safe-browsing lists,
   auto-update via ferra-pkg.

Status (2026-12-16): layers 1-2 exist as FerBrowser
(ferra-lang/ferbrowser, Stages 1-5: document + script layers on
Linux, v0.4.0) and Stage 6 put the shell on FerOS:
`/bin/ferbrowser` in the Desktop/Dev editions with tabs,
history, address bar and link clicking, rendering through the
vendored core; plain HTTP is implemented over kernel sockets
(not yet gate-proven: the shell panics on about the sixth
navigation from allocation churn under the 56 MiB heap cap),
HTTPS and page JavaScript are not wired in the shell yet. Gate:
`tests/qemu/ferbrowser.sh`, screenshot
`build/screenshots/ferbrowser-feros.png`.

Gates per layer: WPT-style test subsets, golden screenshots of a
fixed page corpus in QEMU, fuzzing of every parser (HTML/CSS/JS)
under the security-audit rules, performance budget per page load.

Size: layer 1 is large (months); a browser competitive with
Chrome/Firefox on the modern web is a multi-year programme. The
honest claim at each layer is exactly what that layer renders —
never "full web compatibility" before it is measured.

## 3. Desktop applications

- **Editor:** syntax highlighting (Ferra first), tabs, find/replace,
  LSP client integration (`ferra lsp` exists), git integration once
  the pure-Ferra git client lands on FerOS.
- **Media:** image viewer, audio player (after audio driver), video
  player (codecs in pure Ferra: start with open formats).
- **Mail:** IMAP/SMTP client over Ferra TLS, local store, search.
- **Office basics:** document viewer/editor (plain text + Markdown
  first, ODF subset later), spreadsheet basics, PDF viewer.
- **System:** app store front-end over ferra-pkg + registry,
  software update UI, backup tool.

Gates: QEMU desktop-ui style gates per app, file-format round-trip
tests, accessibility basics (keyboard navigation everywhere).

Size: each app small-to-medium; the set is a steady programme, not
one project.

## 4. Real-hardware drivers

- **Wi-Fi:** 802.11 stack + one chipset family first (open firmware
  path), WPA2/WPA3, NetworkManager-class settings UI.
  Status (Track 4, 2026-12-15): MAC skeleton + PCI probe +
  design (docs/WIFI.md), self-test 8/8 gated; QEMU has no
  802.11 device, chipset driver not built yet.
- **Audio:** HD Audio (QEMU-emulated first), mixer, per-app volume,
  low-latency path for media/browser.
  Status (Track 4, 2026-12-15): virtio-sound playback +
  master volume/mute capture-verified, Intel HDA probe only
  (docs/AUDIO.md); HDA playback/mixer/per-app remain.
- **Bluetooth:** HCI + HID/audio profiles, pairing UI.
  Status (Track 4, 2026-12-15): HCI H4 skeleton + probe +
  design (docs/BLUETOOTH.md), self-test 9/9 gated; QEMU 8.2
  has no Bluetooth device, transport not built yet.
- **Power:** ACPI battery/thermal, suspend/resume, brightness —
  laptop experience depends on it.
  Status (Track 4, 2026-12-15): ACPI status (presence only)
  + S3 suspend/resume QEMU-gated (docs/POWER.md); battery
  charge/thermal/brightness/SCI events remain.
- **Input:** precision touchpad gestures, HiDPI scaling polish.

Gates: QEMU-emulated device gates first; physical-hardware test
matrix documented per driver before any "supported" claim.

Size: each driver medium-to-large; Wi-Fi is the largest.

## Principles for the wave

- Experience quality is the acceptance criterion; performance
  numbers (fps, latency, boot, RAM) are measured and published per
  gate, QEMU and real hardware labelled separately.
- Missing features are "not built yet", never "omitted to stay
  light".
- Everything stays pure Ferra, packaged, memory-safe; `unsafe`
  confined to drivers/MMIO with SAFETY justifications.
- Server edition targets do not regress: Desktop quality work must
  not bloat the Server image (edition declarations enforce this).
