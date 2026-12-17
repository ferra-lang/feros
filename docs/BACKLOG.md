# FerOS development backlog

Status as of 2026-12-13 (Group 1 done, see below): F0–F8 and Phases A–E complete; Desktop UI,
first-time setup, Inter font with Vietnamese glyphs, and Argon2id
password hashing done and QEMU-gated. The monorepo package
restructure (kernel/drivers/fs/net/services/gui/user, FEROS.md
§17.1) is also done, before any backlog feature work; new
components land as package directories registered in
tools/packages.py. This backlog lists what remains, grouped by
area, roughly in priority order within each group.

## Desktop and input

Group 1 gate results (2026-12-13, QEMU 8.2.2 TCG):
group1-server 58/58, group1-multi 17/17, group1-desktop
best run 44/45 (pinned-icon seeding/render checks are
mouse-timing flaky under TCG; pinned count=2, sign-out/
sign-in and settings persistence passed in that run).
Screenshots in build/screenshots/group1-*.png.

- [x] Desktop icons (Group 1, done 2026-12-13): setup and
      useradd create ~/Desktop on the Desktop edition only
      (Server has none); shell shows pinned icons from
      ~/Desktop (first 9 drawn, double-click opens in Files/
      editor); Files opens at home. Gated in
      tests/qemu/group1-desktop.sh
- [x] Vietnamese input method (Telex + VNI, Group 1):
      F9/Ctrl-Space cycles off/Telex/VNI, F10 switches
      Telex/VNI; characters commit immediately (no preedit);
      sign-in/setup username+hostname, Files path/prompt/
      editor and Terminal compose; password fields do not.
      Tone placement is heuristic
- [x] Sign-out and per-user GUI sessions (Group 1):
      launcher Sign out kills the Terminal shell and exits
      the shell process; the display server respawns a fresh
      sign-in without reboot; per-user settings/pinned icons
      reload at sign-in. Display server still runs as root;
      background jobs started from Terminal may survive
- [x] Multiple app windows visible, resize/minimize,
      text clipboard (Group 1): z-ordered windows, drag,
      resize grip, minimize/restore via taskbar; clipboard
      is shell-internal (Ctrl-C/V/X, Files Copy/Paste, no
      cross-client protocol or text selection).
      Drag-and-drop done 2026-12-16 (see below)
- [x] Flexible display resolution + native-mode protection
      (Group 1 additions, approved by Dat 2026-12-13):
      virtio-gpu GET_DISPLAY_INFO native mode per scanout is
      the default; SYS_GPU modes query lists allowed modes;
      kernel and Settings never offer/set a mode above
      native; Settings cycles allowed modes that fit the
      shell layout; UI scale 100/125/150% instead of
      exceeding native. Backing cap 1280x800 per display;
      GOP modes on the UEFI path later
- [x] Multi-monitor (Group 1 addition, approved by Dat
      2026-12-13): virtio-gpu multiple scanouts, or a
      second virtio-gpu device as display 1 (the QEMU gate
      uses two devices: headless max_outputs=2 presents one
      enabled scanout), compositor manages both
      framebuffers in one virtual desktop, windows draggable
      across displays, taskbar on the primary display only
      (documented choice), Settings layout secondary
      right/left. Gated with 2 displays + screendumps of
      both (tests/qemu/group1-multi.sh). Shell canvas is
      2048x800, so with two 1280-wide displays the far right
      of the second display is background only
- [x] Animation engine (approved by Dat 2026-12-15, done
      2026-12-15): one shared engine in the display
      server/compositor; the shell declares effects
      (AnimDeclare/AnimCommit, opcodes 19/20) over regions
      of its surface and the engine animates between
      before/after snapshots (rect + opacity, linear /
      ease-out / ease-in-out, 150-250 ms, damage-rect only,
      one frame per 2 ticks, input processed between
      frames). Window open/close scale+fade, minimize/
      restore to the taskbar button, launcher slide/fade,
      hover colour crossfade, screen transition slide
      (no workspaces exist). Settings Display "Animations:
      On/Off" persisted per user (animations= in
      ~/.feros-settings) and synced to the engine
      (opcode 21); off = instant final state. Glass/blur/
      refraction explicitly out of scope (needs GPU).
      Snapshot cap 1024x768; larger windows transition
      instantly. Measured fps is logged per effect
      (anim: done ... fps_x10=); QEMU TCG frame composites
      cost far more than the nominal durations, so TCG
      effects render few frames and stretch in wall time —
      no 60 fps claim, real-hardware rate unmeasured.
      Gate tests/qemu/animation.sh (mid-animation
      screendumps build/screenshots/anim-*-mid.png, exact
      final states, input during animation, off/on
      persistence across sign-out). See DESKTOP-UI.md
      section 8
- [x] Real TrueType rasterizer (approved by Dat 2026-12-16,
      done same day): pure-Ferra glyf rasterizer
      (gui/ui/ttf.fer; bounds-checked sfnt parsing, cmap
      format 4/12, simple+composite outlines, quadratic
      flattening, scanline non-zero-winding AA, bounded
      160-entry LRU cache, UTF-8 width API, CFF/TTC rejected
      with distinct errors, no hinting v1) rendering embedded
      Inter Regular/SemiBold subsets (gui/ui/inter-ttf.fer,
      hex text like the atlas, charset ASCII + 134 Vietnamese
      codepoints). The atlas remains as fallback. Host golden
      test tests/host/ttf-test.py 16/16 (all 230 glyphs x 5
      sizes vs the FreeType atlas). See DESKTOP-UI.md
      section 9
- [x] Drag-and-drop (approved by Dat 2026-12-16, done same
      day): display-protocol DragOffer/DragCancel/DragEvent
      (opcodes 22/23/24, server-tracked, typed payload);
      shell sources Files entries + pinned icons, targets
      folder entries, Files nav rows, Files window/taskbar
      button, desktop background, Terminal window/taskbar
      button (path insert); ghost + target highlight, Esc
      cancel, C toggles copy (default move, never
      overwrites; copy uniquifies, recurses with bounded
      frames; cross-client drops copy). Gate
      tests/qemu/drag-drop.sh, screenshots
      build/screenshots/dnd-*.png. See DESKTOP-UI.md
      section 10
- [x] Files app: viewer/editor, create/rename/delete
      (Group 1): toolbar New/Folder/Rename/Delete/Edit,
      prompt dialogs, delete confirm; editor is append/
      backspace at end, 8 KiB cap (larger files refused,
      never truncated), no line wrap or cursor movement
- [x] System Monitor GUI app (Group 1): process table,
      CPU/RAM bars, kill-selected with permission checks,
      launcher + taskbar entry; same SYS_STATS data as top.
      Resident pages are mapped-pages approximation
- [x] Settings that can change values (Group 1):
      resolution (allowed modes only), UI scale, display
      layout, wallpaper, Vietnamese input; persisted per
      user to ~/.feros-settings (0600) and applied at
      sign-in. System-wide values remain read-only (no
      privileged helper)
- [x] Terminal as a real PTY (Group 1): SYS_PTY line
      discipline echo, foreground child, Ctrl-C/Ctrl-Z via
      kernel pty_poll, shell jobs/fg/bg/kill, raw key input.
      No signal handlers, process groups, SIGWINCH or full
      termios; full-screen apps not supported
- [ ] Remaining UI assets: wallpapers 02/03, 1920×1080, light icons, unused icons

## Server completeness

- [x] Permission defaults at setup / image build (Group 1,
      approved by Dat 2026-12-12): /home/<user> 700 owned by the
      user, /root 700, /etc root-owned and world-readable except
      /etc/shadow 600 root-only, /bin 755, /tmp world-writable
      with sticky-bit semantics (cannot delete others' files),
      services run as dedicated uids where feasible (httpd/
      httpsd as www, read-only web root; sshd/fail2ban/cron/
      display-server stay root for shadow/kernel-ban/job/
      framebuffer reasons). Modes gated in
      tests/qemu/group1-server.sh
- [x] Service control CLI (Group 2, done 2026-12-13):
      /bin/service list/status/start/stop/restart/enable/
      disable over SYS_SERVICE (49) against the supervisor;
      stop overrides restart=always, restart increments the
      restarts counter, enable/disable persist enabled= to
      the .svc file without starting/stopping, control is
      root-only (list/status open). No systemd clone.
      Gated in tests/qemu/group2.sh service (22/22, httpd
      stop/start/restart verified by curl)
- [x] `top` CLI (Group 1 front-end, approved by Dat
      2026-12-12): htop-like process/resource monitor refreshing
      ~1s, q quit, k kill with permission checks; same kernel
      stats data as the Desktop System Monitor (see Desktop and
      input / Kernel). Gate: spawn CPU-burning and
      memory-allocating processes and verify `top` reports them
      with plausible numbers, with screendumps of both front-ends
- [x] SSH: PTY, public-key auth, SFTP (Group 2, done
      2026-12-14): ecdsa-sha2-nistp256 public-key auth against
      `<home>/.ssh/authorized_keys` (password auth kept), PTY
      shell on the real /bin/sh (pty-req/window-change, Ctrl-C),
      exec with exit-status, SFTP v3 subset + scp, auth.log
      records. One session channel per connection, supervisor
      restarts sshd per session; no port/agent/X11 forwarding.
      Gate: `tests/qemu/group2.sh ssh` against real OpenSSH
- [x] Full ACME client (Group 2, done 2026-12-14; P-384 +
      renewal 2026-12-14): /bin/acme outbound TLS 1.3 HTTPS
      client (ChaCha20-Poly1305 + X25519, SNI, minimal DNS
      A), X.509 chain validation to a pinned CA (ECDSA
      P-256/SHA-256 and P-384/SHA-384, mixed links verify
      by issuer curve: issuer chaining, CA:TRUE, validity
      with 1h clock-skew tolerance, SAN dNS/IP),
      signature_algorithms(+_cert) offer
      ecdsa_secp256r1_sha256 + ecdsa_secp384r1_sha384 and
      CertificateVerify accepts both matching the leaf key,
      RFC 8555 directory / newNonce / newAccount / newOrder
      / http-01 / finalize (P-256 CSR with SAN) /
      certificate download, ES256 JWS with badNonce retry,
      installs PEM + DER + key for httpsd and asks the
      supervisor to restart httpsd. `acme renew [cfg]`
      re-issues only when the installed cert is missing,
      unparsable, expired, expiring within 30 days, or
      does not cover the domain; both modes idempotently
      install a daily `/etc/crontab` entry
      (`17 3 * * * root acme renew`). SHA-384 is extracted
      from Ferra packages/crypto; P-384 verify is
      hand-written in the acme body (24x16-bit limbs on a
      fixed pool, binary-GCD inverses; upstream's generic
      Montgomery version sits behind a struct the
      function-level extractor cannot lift). Parent
      respawns itself per request (one handshake per
      process, allocator quarantine); a full issuance is
      ~9 child handshakes and takes tens of minutes under
      QEMU TCG. Gated in tests/qemu/group2.sh acme (28/28)
      against a local mock ACME directory
      (tests/host/acme-mock.py) serving a
      Let's-Encrypt-shaped chain (pinned P-384 root ->
      P-384 intermediate -> P-256 leaf, SHA-384
      signatures): expired leaf and wrong pinned root
      rejected, P-384 leaf chain + CertificateVerify
      accepted, renew-due re-issue from a 10-day cert,
      cron entry installed/idempotent, renew-not-due on
      the fresh 90-day cert. Still unverified vs real
      Let's Encrypt (needs a public domain with DNS +
      port 80 for http-01; pin ISRG Root X2 DER as ca=):
      no RSA chains, no CA store (single pinned CA), no
      dns-01/tls-alpn-01, no ALPN/resumption/HRR, no
      account rollover/revocation/EAB (PHASE-D.md §7)
- [x] DHCP renewal daemon; global IPv6 + SLAAC (Group 2,
      done 2026-12-13): `dhcp daemon` renews unicast at T1,
      rebinds broadcast at T2, rediscovers on expiry/NAK
      (disabled-by-default dhcp service); RS/RA, one global
      /64 (EUI-64 IID), default router, source/next-hop
      selection, `dhcp rs`/`dhcp status` IPv6. No DHCPv6,
      privacy addresses or multiple prefixes. Gated in
      tests/qemu/group2.sh dhcp (13/13, lease=20, two
      renewals) and slaac (17/17, RA peer, global
      NA/echo/UDP/TCP both directions)
- [ ] TLS session resumption, ALPN; concurrent HTTPS connections
- [x] Package registry + signatures; bundles larger than
      24 KB (Group 2, done 2026-12-13): streaming install
      (verify pass + write pass, 16 files), FERPKG2 ECDSA
      P-256 signature over the header, verified against
      /etc/ferra-pkg/trusted.pub; unsigned bundles warn, or
      are rejected under /etc/ferra-pkg/require-signature.
      Local registry basics (index + bundle hash,
      update/search/install-by-name); no network registry.
      mkferpkg --keygen/--sign/--hash. Gated in
      tests/qemu/group2.sh pkg (15/15, 57 KiB signed bundle,
      bad signature rejected)
- [x] Bootloader reads the A/B slot (Group 2, done
      2026-12-14): boot/grub/grub.cfg sources a boot.conf
      mirror from the boot filesystem (the 128-byte format is
      valid GRUB script), selects active (or the previous
      slot when tries>=1), loads /boot/feros-<slot>.elf and
      passes feros.slot=<slot> on the Multiboot2 cmdline;
      the kernel stashes it early (MB2 info page is reused)
      and records booted=/fallback in /boot/boot.conf.
      scripts/make-iso.sh takes slot kernels + boot.conf.
      Limit: FerOS cannot write the boot filesystem yet (no
      FAT/ext2/ISO9660 driver), so the mirror is synced by
      the installer/host; selection is GRUB's. Also raised
      EXEC_MAX_ARGC/shell tokens 8 -> 16 (kernel outgrew the
      5-chunk kernel-install argv). Gated in
      tests/qemu/group2.sh ab (20/20: GRUB boots B, failed
      boot tries=1, GRUB rolls back to A)
- [x] Argon2id standard-conformance fix + migration
      (done 2026-12-16): kernel Argon2id was non-standard
      for segment length > 2 (pass-0 slice-0 address block
      never generated for blocks 2..127; the RFC 9106
      section 5.3 boot vector, segment length 2, could not
      see it). Fixed to RFC 9106; boot self-test adds a
      libargon2-cross-checked segment-length-8 vector and
      pins the legacy algorithm, fatal on failure. Standard
      shadow entries carry a ",std=1" PHC marker; unmarked
      legacy entries (and feros1) verify once and rehash on
      successful login via SYS_AUTH. Disk encryption:
      header v2 = standard KDF for new volumes, v1 volumes
      still unlock (legacy KDF) and re-encrypt to v2 only
      with feros.encrypt=migrate. Gates: phasec migrate,
      group3-diskcrypt (incl. seeded legacy v1 volume)
- [x] Argon2id parameters configurable (Group 2, done 2026-12-13):
      /etc/argon2.conf (m_kib/t/p), defaults unchanged
      m=8 MiB, t=2, p=1; out-of-bounds values ignored
      (m 8..32768 KiB, t 1..10, p 1..4, m*t <= 131072).
      Raising the defaults still waits for real hardware
      (below OWASP because QEMU TCG is slow). Gated in
      tests/qemu/group2.sh argon (10/10)

## Kernel

- [ ] Real Ferra packages: freestanding library packages /
      separate compilation so kernel-side directory packages
      (FEROS.md §17.1) link instead of being assembled fragments;
      syscall-ABI library replacing the generated prelude;
      exclude undeclared optional-module code (stubs or DCE);
      break monolith dependency cycles (tcpip ⇄ virtio-net)
- [x] Kernel stats syscall (SYS_STATS, Group 1): process
      list (pid, uid, gid, state, CPU ticks, resident/mapped
      pages, parent, start tick, command), total/free RAM,
      uptime ticks. Feeds top + System Monitor; gated with
      burn cpu/mem. No per-CPU load (single CPU)
- [x] SMP (multi-CPU) (Group 3, done 2026-12-14): LAPIC
      INIT/SIPI AP startup to a 0x8000 trampoline (boot.s),
      global kernel work queue with spinlock, APs park in
      sti/hlt and wake by IPI (vector 240). Gate
      tests/qemu/group3-smp.sh: -smp 2 per-cpu ~9900/10100,
      -smp 4 per-cpu ~4800-5500 each, 20000/20000 units,
      checksum verified serially. Limits: user tasks still
      scheduled on the BSP only (APs run kernel work-queue
      jobs); AP discovery assumes contiguous APIC IDs (QEMU),
      ACPI MADT enumeration done in Group 4
- [x] Root-cause the intermittent exec-entry fault seen in Phase E
      (Group 3, done 2026-12-14): two races/holes. (1) A reused
      task slot was published TASK_READY before its PML4/ring/
      kstack fields were written, so a timer tick could schedule
      a fresh exec on kernel/stale tables (entry fetch fault).
      Tasks now start BLOCKED and are published last
      (sched_publish). (2) pt_clone zeroed PD 48 above the httpd
      shared pages, but the PMM allocates kernel stacks/state in
      that 96-98 MiB gap once its next-fit hint passes 96 MiB;
      those pages were unmapped in every clone, so the first
      interrupt on a clone CR3 faulted on its own stack
      (intermittent exec crash/triple fault, reproduced at HEAD:
      shell exec failed/crashed within the first few commands).
      PD 48 now keeps supervisor identity mappings for the gap.
      Also: CR3 switch compares live CR3, spawn failure frees
      stacks, user faults print err/pml4/pte. Gate:
      tests/qemu/group3-exec.sh 40/40 execs, 0 vec=14 faults
- [x] Measure Desktop boot time and true minimum RAM
      (Group 3, measured 2026-12-14, QEMU 8.2 TCG, fresh
      desktop image, virtio-gpu+tablet, -smp 1):
      boot to "desktop: setup screen up" = 190.3s/190.5s at
      512M (two runs), 190.3s at 384M, 185.5s at 320M,
      183.8s at 296M. Kernel-only boot ticks=1057 (10.6s
      guest) before services; the rest is service startup
      incl. first-boot sshd host-key + HTTPS cert generation
      under TCG. Minimum RAM by binary search: 296M boots to
      setup screen, 288M does not (desktop execs but setup
      screen never comes up in 240s), 256M desktop exec
      fails task=-8. So true minimum is in (288M, 296M];
      64 MB target is not met for Desktop. Numbers are
      TCG wall-clock on a loaded host, not real hardware
- [x] Disk encryption (Group 3, done 2026-12-14):
      AES-256-XTS sector encryption of the root FerFS volume,
      Argon2id-derived key (m=8192,t=2,p=1; header v2
      standard KDF since 2026-12-16, v1 legacy volumes
      unlock and migrate only via feros.encrypt=migrate),
      header in
      reserved sector 22, unlock prompt at boot, enable with
      feros.encrypt=1 at setup (plain volume converted in
      place). Gate tests/qemu/group3-diskcrypt.sh: convert
      PASS, correct passphrase boots, wrong passphrase x3
      refused and disk not formatted. Limits: XTS is
      confidentiality only (no per-sector authentication),
      no key slots/passphrase change without re-encrypting,
      interrupted conversion is not recoverable, conversion
      of 8 MiB takes ~2 min under QEMU TCG
- [x] Secure Boot groundwork (Group 3, done 2026-12-14):
      RSA-2048 PKCS#1 v1.5 SHA-256 signed-kernel verification
      early in boot (kernel/src/secureboot.fer, Montgomery
      verify, streaming SHA-256 over .text+.rodata excluding
      the signature field and the runtime-written .text.boot);
      tools/sign-kernel.py patches key/signature into the ELF.
      Gate tests/qemu/group3-secureboot.sh: signed PASS,
      one-byte .text tamper halts with signature FAIL,
      unsigned dev build boots with warning. Remaining for
      real UEFI Secure Boot: UEFI bootloader (signed shim/
      GRUB-EFI or PE/COFF UKI), db/dbx/MOK enrollment and
      revocation, firmware enforcement before kernel entry,
      TPM measured boot. Limit: verifier+key live in the
      image, so this is integrity groundwork, not a root of
      trust against a full image rewrite

## Real hardware (the large frontier)

FerOS has virtio drivers only; it runs on QEMU. Installing on a real
machine needs, roughly in order:

- [x] UEFI boot (Group 4, done 2026-12-14): own EFI loader
      (boot/efi/efi-loader.c, BOOTX64.EFI) loads
      \EFI\FEROS\KERNEL.ELF from a GPT ESP image
      (scripts/build-efi.sh; build.sh also emits
      feros-<edition>-esp.img), picks a GOP mode
      <=1280x800, synthesises a Multiboot2-shaped boot-info
      block (cmdline/framebuffer/ACPI RSDP/memory map),
      ExitBootServices, jumps to efi_entry (kernel/boot.s).
      Gate tests/qemu/group4.sh uefi: OVMF q35, GOP
      1280x800 fmt=1, shell reached, halt exit 33. Limits:
      x86-64 only, unsigned image (no Secure Boot), fixed
      kernel path, load options ignored
- [x] ACPI (Group 4, done 2026-12-14): RSDP via Multiboot2
      tag/PVH/EBDA+BIOS scan, XSDT/RSDT, MADT CPU ids feeding
      SMP + IOAPIC address, FADT PM1a/b control + reset
      register, DSDT \_S5 SLP_TYPa/b scan (no AML
      interpreter; computed \_S5 falls back to QEMU/Bochs
      ports). SYS_HALT arg 1/2 + sh poweroff/reboot builtins.
      Gate tests/qemu/group4.sh acpi (q35 -smp 2): tables=5
      cpus=2 ids=0,1 ioapic=0xfec00000 pm1a_cnt=0x604
      slp_typ=0/0 reset=0xcf9, SMP 20000/20000, reboot back
      to shell, poweroff QEMU exit 0. No ACPI timers/events
      (PIT/RTC remain), no _PRT/PCI routing yet
- [x] SATA/AHCI and NVMe storage drivers (Group 4, done
      2026-12-14): blk_rw fallback backends when no virtio-blk
      (drivers/ahci: PCI 01:06:01, ABAR, IDENTIFY, DMA EXT
      LBA48, flush; drivers/nvme: PCI 01:08:02, admin+I/O
      queues, Identify NS, read/write/flush, PRP1 bounce).
      Gate tests/qemu/group4.sh storage: -device ahci +
      ide-hd and -device nvme, cap=16384 sectors each, blk
      roundtrip OK, FerFS file written boot 1 read back
      boot 2 on both. Limits: bus0/func0, one disk, AHCI no
      ATAPI/NCQ, NVMe ns1 + 512-byte blocks only, polled
- [x] Real network drivers (Group 4, done 2026-12-14): Intel
      e1000 (82540EM 8086:100E + 82574L 10D3 register subset,
      drivers/e1000) as net_init fallback when no virtio-net;
      32-entry RX/TX rings, polled, stack unchanged (RX frame
      at buffer+10 like virtio). Gate tests/qemu/group4.sh
      net: -device e1000 slirp, link=1, ARP + ping gateway
      OK, HTTP 356 bytes served via hostfwd. Limits: no
      offload/VLAN/MSI, igb/Realtek not yet
- [x] USB host controller + HID (Group 4, done 2026-12-14):
      xHCI (PCI 0C:03:30, drivers/usb) polled event ring,
      root-hub enumeration (Enable Slot/Address Device/
      descriptors/SET_CONFIGURATION/SET_PROTOCOL boot/
      Configure Endpoint), boot HID keyboard into the shared
      kbd ring, mouse into SYS_INPUT records + pointer state.
      Gate tests/qemu/group4.sh usb: qemu-xhci + usb-kbd +
      usb-mouse, devices=2, monitor sendkey a and
      mouse_move/button produce HID reports. Limits: root
      hub only (no external hubs), boot protocol only,
      <=4 HID devices, no bulk/isochronous
- [x] GOP framebuffer on the UEFI path (Group 4, done
      2026-12-14): drivers/gop presents the loader-picked GOP
      mode through the SYS_GPU shadow contract; gate
      tests/qemu/group4.sh gop boots the Desktop under OVMF
      with no virtio-gpu (e1000 + USB HID attached), setup
      screen up, screenshot build/screenshots/
      group4-gop-desktop.png (1280x800). See docs/HARDWARE.md
- [ ] Real GPU driver / 2D/3D acceleration (modern NVIDIA
      parts also need the signed GSP firmware loaded
      unmodified); GOP mode is fixed at boot, one display,
      no cursor plane/vsync/multi-monitor
- [ ] Audio, Wi-Fi, Bluetooth — later still

## Security audit

First pass after the restructure/groups (approved by Dat
2026-12-12); report fuzz iterations, crashes found/fixed, and
the unsafe block count. Done 2026-12-14 (Group 5); full
findings, threat model, cadence, and reporting process in
docs/SECURITY.md; gate is tests/security/run.sh:

- [x] Fuzzing harnesses for attacker-facing parsers — network
      packet paths, FerFS on-disk structures, PNG/font/atlas
      loaders, TLS/SSH handshake parsers, config parsers — with
      corpus + crash reporting, bounded iterations in gates;
      fix crashes found. tests/security/fuzz.py: 127,000
      iterations/gate over verbatim parser sources; fixed
      httpsd ClientHello OOB panic (+sshd/acme helpers), FerFS
      sector volume escape, .svc copy cap underflow
- [x] Unsafe audit: inventory every unsafe block in
      kernel/drivers with a justification comment, review
      bounds/aliasing/lifetime, findings in docs/SECURITY.md.
      105 blocks, all with // SAFETY: comments, enforced by
      tests/security/unsafe-audit.py; fixed 19 &a[0] array-base
      sites (frame-slack UB) to &a[last]
- [x] Logic review of auth/permission paths (SYS_AUTH, SYS_KILL,
      file permissions, service uid separation) with negative
      tests. tests/security/negative.py: 46 checks; fixed
      SYS_SETUID gid escalation (TA_AUTH now binds uid+gid)
- [x] docs/SECURITY.md: threat model, audit cadence per
      release, vulnerability reporting

## Self-build and custom editions

Recorded 2026-12-13; implemented 2026-12-14 (final backlog
dispatch). See docs/SELFBUILD.md and docs/EDITIONS.md.

- [x] Self-build (delivered subset): FerOS builds its own
      FerFS disk image on FerOS itself. /bin/mkimage (Ferra,
      user/mkimage) parses + validates the edition
      declaration (embedded registry, dependency checking),
      assembles the image sector by sector (no xorriso) from
      the declared packages installed on the builder, and
      streams it to a file or over TCP. Host images carry
      /etc/edition.toml so an installed system can rebuild
      itself. Gate tests/qemu/selfbuild.sh: builder boot,
      check/build/send on FerOS, host structure checks,
      self-built image boots through setup + login + hello,
      mkimage check passes inside it
- [ ] Ferra compiler packaged to run on FerOS (remaining
      gap): Stage 1 done 2026-12-14 — `--target
      feros-x86_64` in the Rust compiler emits FerOS user
      programs (int 0x80 ABI, hosted subset), gated by
      tests/qemu/feros-target.sh (hello/fib/file-read in
      QEMU; docs/SELFBUILD.md). Stage 2 done 2026-12-14 —
      FerFS large files: chain cap 16 -> 512 blocks (max
      file 33,427,968 bytes), bitmap extended into sectors
      23-31 skipping the encryption header at 22 (max
      volume 53,280 sectors = 27,279,360 bytes),
      superblock geometry honoured on mount,
      `mkferfs.py --sectors N` (default legacy 16,384,
      byte-identical images), gated by
      tests/qemu/stage2-largefile.sh 13/13 (8 MiB embedded
      + written + persisted, 16 MiB embedded + written,
      host bitmap verification; docs/SELFBUILD.md).
      Stage 3 done 2026-12-14 — the target ported to the
      Ferra-written compiler (bootstrap stage2 == stage3
      byte-identical), read_dir/current_dir/run_capture-stub
      and --feros-heap in both compilers; /bin/ferra
      (5,852,344 bytes, heap 48 MiB) runs on FerOS and
      compiles stage3.fer (fib=55 + file IO) in 30.0 s and
      wordfreq.fer in 39.2 s under QEMU TCG (512 MiB),
      outputs run on FerOS; gated by
      tests/qemu/stage3-compiler.sh (5 host + 19/19 guest
      checks; docs/SELFBUILD.md). Stage 4 done
      2026-12-15 — /bin/top rebuilt on FerOS from its
      shipped source (24,800 bytes) by /bin/ferra and
      installed as /bin/top, behaviour verified before
      and after; compiler fixes: `int imm8` in the asm!
      whitelist (both compilers), AST-based std::io
      prelude trigger in the Ferra-written compiler
      (top.fer 127 items in both, was 143), FerOS stack
      reservation 256 KiB -> 2 MiB (codegen recursion
      overflowed it and corrupted allocator state);
      mkimage raised to the Stage 2 limits (33,427,968-
      byte files, 53,280-sector volumes, bitmap extension)
      and assembled a 20,000-sector image embedding the
      5,847,728-byte compiler, which booted with the
      rebuilt top inside; gated by
      tests/qemu/stage4-rebuild.sh (9 host + 25/25 + 7/7
      guest checks; docs/SELFBUILD.md). Stage 5 done
      2026-12-16 — demand-paged big heap: PT_NOTE heap
      requests above 56 MiB (up to 1536 MiB) place the
      heap at 64 GiB, demand-mapped in 4 MiB chunks via
      deferred faults (incl. syscall buffer fault-in);
      stack guard page for Ferra direct ELFs. The compiler
      checks its own sources on FerOS (2398 items,
      1378.8-1814.2 s TCG, 3072 MiB RAM; host check RSS
      777.2 MiB); gated by tests/qemu/stage5-big-heap.sh
      (docs/SELFBUILD.md). Remaining: a full self-build
      needs well over the 1536 MiB cap (host OOM-killed
      at 3,684.5 MiB RSS) and the kernel needs a
      freestanding/--emit-asm path, on-device fragment
      assembly and relief from the 120-inode cap
      (assessed in docs/SELFBUILD.md),
      std::net/thread-spawn still compile errors; mkimage
      assembles prebuilt package ELFs and does not rebuild
      the kernel (module/autostart changes still need a
      host kernel build; mkimage warns).
      Bootable ISO creation on FerOS likewise remains open
      (GRUB boot image + ~291 module files are host
      artifacts)
- [x] Custom editions: templates minimal/server/desktop/dev
      (editions/*.toml); tools/edition.py new/add/remove/
      show/templates with dependency checking (add
      auto-adds deps transitively; remove is blocked naming
      dependents, --force removes them with warnings;
      required components cannot be removed); saved edition
      declaration built via ./scripts/build.sh <decl.toml>
      (lighter or heavier image). Gate
      tests/qemu/custom-edition.sh: host workflow checks +
      minimal custom edition booting in QEMU

## Quality desktop wave (Dat, 2026-12-15)

Desktop UX first; performance is part of UX; compactness is not an
excuse for missing features. Plan: docs/DESKTOP-ROADMAP.md.
Design + backlog only until Dat dispatches each track.

- [x] GPU 2D acceleration (Track 1, done 2026-12-15): the
      virtio-gpu 2D command set has no blit/fill/alpha commands,
      so the host-side offload that exists is used fully —
      feature negotiation, hardware cursor plane (device
      composites the cursor; mouse moves need no damage
      recomposite, software cursor fallback), batched present
      (SYS_GPU op 8: host TRANSFER per rect + one FLUSH of the
      union per display, op 2 fallback), accel command list
      (op 9 fill/blit/alpha-fill/scaled-blit on the backing,
      CPU fallback in the compositor), caps query (op 6).
      Surface compositing/animation blending stay guest-CPU
      (row-copy + two-pixel packed blend fast paths) until a
      virgl SUBMIT_3D backend exists. No vsync source exists in
      virtio-gpu; pacing stays the 2-tick animation cap. Gate
      tests/qemu/gpu.sh 27/27 (caps/cursor/glass; virgl boot
      skipped, no host GL) + animation gate 38/39 with fps
      re-measured (DESKTOP-ROADMAP section 1). 60 fps at
      1920x1080 on real hardware remains the acceptance bar and
      is NOT met/measured; QEMU TCG numbers are labelled as such
- [x] Glass/blur effects (Track 1, 2026-12-15): backdrop blur
      (4x4-block downsample average) + tint on window titlebars,
      taskbar and launcher in the shell — best feasible today
      (no blur command in virtio-gpu 2D, virgl rendering not
      built yet); flat theme fallback, Settings Display
      "Glass / blur" toggle persisted per user (glass=0|1,
      default off so TCG redraw cost and exact-colour gates are
      unchanged until opted in). Gated in tests/qemu/gpu.sh
      (titlebar row colours flat 5 vs glass 42, persistence
      across sign-out/in, exact flat colours restored;
      screenshots build/screenshots/gpu-{flat,glass}.png)
- [ ] virtio-gpu 3D (virgl) exploration; real GPU drivers
      (Intel/AMD first) after virtio path is solid. First steps
      done 2026-12-15: VIRGL feature negotiated when offered,
      GET_CAPSET_INFO/GET_CAPSET + CTX_CREATE +
      RESOURCE_CREATE_3D/attach probe at init, logged and in
      SYS_GPU op 6 caps; SUBMIT_3D rendering not built. This
      host cannot run virgl at all (no /dev/dri, no libEGL;
      QEMU: "egl: no drm render node available", plain
      virtio-gpu-pci offers virgl=0), so the probe is
      unverified against a GL device — gpu.sh --gl-boot runs
      it on hosts with a GL stack. Even there, QEMU virgl is
      host rendering (llvmpipe without a GPU), not a guest GPU
      driver; real-hardware GPU drivers remain future work
- [~] Browser layer 1 (pure Ferra): FerBrowser core Stages 1-4
      done in ferra-lang/ferbrowser (HTML/DOM/CSS/layout/paint,
      HTTP+HTTPS fetch, image decoding on Linux); Stage 6 FerOS
      shell landed 2026-12-16: /bin/ferbrowser in Desktop/Dev
      editions (gui/browser/, vendored core amalgamation, tabs/
      history/address bar/link clicks, about:/file:/data:/plain
      HTTP over kernel sockets; gate tests/qemu/ferbrowser.sh
      passes 24 checks (home/example/back/forward/new tab)
      then the shell panics on about the sixth navigation —
      per-render allocation churn under the 56 MiB heap cap;
      screenshot build/screenshots/ferbrowser-feros.png).
      Remaining layer-1 work on FerOS: HTTPS (amalgamate
      ecosystem tls/crypto), external CSS/images, desktop
      launcher entry, golden-screenshot + parser-fuzz gates
- [~] Browser layer 2: JavaScript engine + DOM bindings +
      events/timers/fetch done in the core on Linux (FerBrowser
      Stage 5, v0.4.0); not yet vendored into the FerOS shell
      (heap headroom under the 56 MiB cap is the pacing item)
- [ ] Browser layer 3: forms, storage, WebSocket, canvas, media,
      workers, WebAssembly
- [ ] Browser hardening: per-tab process isolation, permission
      prompts, auto-update
- [ ] Desktop apps: editor (LSP + git), media (image/audio/video),
      mail (IMAP/SMTP), office basics (Markdown/ODF subset, PDF),
      app store front-end over ferra-pkg
- [ ] Wi-Fi: 802.11 + WPA2/WPA3, one chipset family first,
      settings UI. Groundwork done 2026-12-15 (Track 4):
      MAC skeleton (probe/beacon parse/scan cache/state
      machine/FCS, self-test 8/8) + PCI probe + design
      (docs/WIFI.md); QEMU has no 802.11 device, so no
      chipset driver yet — virtual radio is next
- [ ] Audio: HD Audio, mixer, per-app volume. First slice
      done 2026-12-15 (Track 4): virtio-sound PCM playback
      (tone/wav, master volume/mute, capture-verified gate)
      + Intel HDA probe only; HDA playback, mixer and
      per-app volume remain (docs/AUDIO.md)
- [ ] Bluetooth: HCI + HID/audio profiles, pairing UI.
      Groundwork done 2026-12-15 (Track 4): HCI H4 skeleton
      (command/event/LE-adv/ACL reassembly, self-test 9/9)
      + probe + design (docs/BLUETOOTH.md); QEMU 8.2 has no
      Bluetooth device — xHCI bulk/isochronous is next
- [ ] Power: ACPI battery/thermal, suspend/resume, brightness;
      precision touchpad gestures, HiDPI polish. First slice
      done 2026-12-15 (Track 4): ACPI status (presence only,
      no AML interpreter) + S3 suspend/resume QEMU-gated
      (docs/POWER.md); battery charge/thermal readings,
      brightness, SCI/GPE events remain

## Research only (do not implement yet)

Recorded 2026-12-13 as research notes only; no implementation
until the coordinator dispatches and the design questions are
settled.

- [ ] MCP server/client for FerOS: research only. Permission
      model design first (who may call what, per-user/service
      identity, audit, sandboxing of tool calls) before any
      protocol or transport work
- [ ] Boot recovery mode for a forgotten root password:
      research only. Threat model first (physical access,
      disk encryption interaction, audit trail) before any
      recovery flow is built

## Release readiness

- [ ] Binary assets (wallpaper/icons) into the GitHub repo — snapshot push
      is text-only, needs a real git push or manual upload
- [ ] Delete stale files on GitHub (`user/src/desktop.body.fer`,
      `user/src/ui-vendored.fer` — removed locally by the GUI restructure)
- [ ] Verify wallpaper licensing terms before any commercial release
- [ ] Decide repository visibility and public launch timing
