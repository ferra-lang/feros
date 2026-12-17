# FerOS security

First audit pass: Group 5, 2026-12-14 (see docs/BACKLOG.md).
This document is the threat model, the audit findings, the
per-release audit cadence, and the vulnerability reporting
process. It describes the system as it is, including known
limits; it is not a claim of certification or of resistance to
a determined attacker with physical access.

## Threat model

Assets: account credentials (`/etc/shadow`, Argon2id), user
files and their permissions, service integrity (sshd, httpsd,
httpd, supervisor), the kernel and boot chain (signed kernel,
A/B slots, optional disk encryption), and availability of the
machine.

Attackers in scope, strongest first:

1. **Unauthenticated network peer** — can send arbitrary
   Ethernet/IP/TCP/UDP/ICMP frames, DHCP/DNS replies, TLS
   ClientHellos to httpsd, and SSH banners/KEXINIT/auth attempts
   to sshd. Must not crash the kernel or a service, must not
   authenticate, and must not read or write files.
2. **Unprivileged local user** (ring-3 task with a uid/gid) —
   can call every syscall with arbitrary arguments and pointers.
   Must not gain root or another user's uid/gid, read files its
   permissions deny, kill or signal other users' tasks, or
   escape its address space (`user_ptr_ok` on every user
   pointer).
3. **Malicious or corrupted on-disk image** — FerFS structures
   (superblock, inodes, directory entries, block pointers) and
   config files (`.svc`, httpd, firewall) are attacker-shaped
   when a disk is crafted or corrupted. Parsing them must not
   read/write outside the volume or the target buffer.
4. **Malicious file content** — PNGs and other files a user or
   service opens (icons, wallpapers) are parsed by the GUI
   toolkit; a malformed file must error, not panic.

Out of scope for now: physical attackers (disk encryption and
signed boot raise the bar but are not evaluated against a lab
attacker), side channels beyond the auth timing burn below,
denial of service by resource exhaustion from a local user,
and supply-chain attacks on the Ferra toolchain itself.

Trust boundaries: ring 3 → ring 0 only through `int 0x80`
syscalls with validated pointers; network → kernel only
through `net_rx_frame`; disk → kernel only through FerFS
sector I/O; network → services only through their socket
parsers. The supervisor/init runs as root and starts services
as their configured uid/gid (default root when a `.svc` file
names no user — service authors must set `user=`).

## What protects what

- Passwords: Argon2id (RFC 9106) in `/etc/shadow` (0600);
  `SYS_AUTH` verifies in kernel context so callers never read
  the shadow file, burns a full Argon2id for unknown/locked
  users to blunt timing probing, zeroes password copies, and
  upgrades legacy hashes on login. Standard entries carry a
  `,std=1` PHC marker (see the 2026-12-16 fix below). `SYS_SETUID` accepts only
  the exact uid+gid just authenticated (`auth_pack` in
  `kernel/src/auth.fer`); `SYS_SETPASS` requires root or a
  fresh auth as that user.
- Permissions: FerFS owner/group/other mode bits checked on
  open/read/write/mkdir/unlink/rename, sticky-bit rule on
  `/tmp` (01777), home/root 0700, chmod owner-or-root, chown
  root-only. No setuid-exec semantics exist.
- Tasks: `SYS_KILL` is root-or-same-uid; exec-as, service
  control, firewall reload, and halt are root-only, checked in
  the syscall handler before deferring to main.
- Boot: signed-kernel verification, A/B slot fallback,
  first-boot setup with no baked-in passwords, optional
  AES-256-XTS disk encryption.
- Network services: sshd (password + public-key, fail2ban
  bans) and httpsd (TLS 1.3) run as their service uid.

## Audit findings (2026-12-14)

Fuzzing (`tests/security/fuzz.py`, 127,000 bounded iterations
per gate run over verbatim parser sources with corpus seeds
and canary checks) and logic review found and fixed:

1. **httpsd unauthenticated crash**: `parse_client_hello`
   indexed the ClientHello through unbounded `vslice`/`get16`
   helpers; a crafted session-id/cipher-suite length panicked
   the service. Helpers are now bounds-clamped in httpsd,
   sshd, and acme; key-share and supported-versions parsing
   check lengths against the buffer.
2. **FerFS volume escape**: `fs_read_sector`/`fs_write_sector`
   had no volume bound, so crafted inode block pointers could
   read/write past the FerFS volume — kernel memory on a
   ramdisk, the A/B slots on disk. Sectors at or past
   `FSK_TOTAL` are now rejected.
3. **`.svc` config overflow**: `copy_range_cstr` with `cap == 0`
   (reachable from `svc_parse` command tokenization) underflowed
   to a huge copy. Guarded.
4. **Setuid gid escalation**: `SYS_SETUID` bound only the
   authenticated uid, letting a freshly authenticated user
   claim any gid including group root. `TA_AUTH` now binds
   uid+gid (see above).
5. **Array-base UB**: 19 kernel/driver sites used `&a[0]` as a
   byte-buffer base; Ferra arrays descend in memory, so that
   writes upward out of the array and relied on frame slack.
   Changed to `&a[last]`; the audit script rejects regressions
   in kernel/drivers.

No crashes were found in the PNG/inflate decoder, SSH string
framing, DHCP options, DNS name decode, Inter atlas/UTF-8
decode, or the `net_rx_frame` receive path at the gate
iteration count.

### Known limits / accepted risks

- ~205 `&a[0]` array-base sites remain in user/services/gui
  code (outside the kernel/drivers scope of this pass). They
  work today via frame slack; migrate them to `&a[last]` and
  extend `unsafe-audit.py` to the whole tree.
- 594 `unsafe` blocks exist tree-wide; 105 in kernel/drivers
  now carry `// SAFETY:` justifications and are inventoried by
  `tests/security/unsafe-audit.py`. The rest (mostly syscall
  asm and buffer pointers in user programs) are not yet
  inventoried.
- Argon2id parameters (m=8 MiB, t=2) are below OWASP
  recommendations because of QEMU hash latency; raise them
  when performance allows (configurable per install).
- Services without `user=` in their `.svc` file run as root;
  a numeric `user=` resolves to that uid/gid directly.
- Fuzzing is mutation of small seeds at bounded iterations,
  not coverage-guided; the TLS/SSH handshake state machines
  beyond the extracted parsers, and the GUI toolkit beyond
  PNG/UTF-8, are not yet fuzzed.
- `tests/qemu/boot.sh` currently fails its page-fault-line
  check at the Group 4 HEAD as well as after this audit
  (pre-existing, not a security regression); fix the gate or
  the line it expects.

## Argon2id non-standard addressing (fixed 2026-12-16)

The kernel Argon2id shipped 2026-12-12 generated the
data-independent address block in pass 0 slice 0 only at
block indices divisible by 128, but filling there starts at
block 2, so blocks 2–127 used a zero/stale address block.
Hashes were self-consistent within FerOS but did not verify
against reference libraries at production parameters
(segment length 2048). The RFC 9106 §5.3 boot vector has
segment length 2 and fills nothing in slice 0, so it passed
throughout; the boot self-test now also checks a
libargon2-cross-checked segment-length-8 vector and pins
the legacy algorithm, fatal on failure.

Migration: standard shadow entries are marked `,std=1` in
the PHC parameter list; unmarked `$argon2id$` entries (and
older `feros1` entries) verify once with their legacy
algorithm and are rehashed to standard Argon2id on
successful login through `SYS_AUTH`, covering console
login, desktop sign-in, `passwd`, and SSH password auth;
`SYS_SETPASS` (setup/`useradd`/`passwd`) only writes
standard entries. A wrong password never upgrades an entry,
and the unknown/locked-user timing burn is unchanged.
Disk encryption: header-v1 volumes (legacy KDF) still
unlock with the legacy algorithm and log a hint; new
volumes are header v2 (standard KDF); re-encryption of a
v1 volume to v2 happens only with the explicit
`feros.encrypt=migrate` kernel command line after a
successful unlock, since there is no key-wrapping layer
and an interrupted re-encryption is unrecoverable.
Residual risk: accounts that never log in keep a legacy
(non-standard, still memory-hard) hash until their next
successful login, and v1 disk volumes keep the legacy KDF
until the operator migrates them.

## Audit cadence

Per release (every version bump that ships an image):

1. Run `tests/security/run.sh` (unsafe inventory, 46
   auth/permission negative tests, 127k fuzz iterations).
   All three must pass.
2. Run a longer fuzz pass: `python3 tests/security/fuzz.py
   --scale 10` (~1.27M iterations) and record iterations and
   crashes in the release notes.
3. Re-inventory `unsafe`: any new block in kernel/drivers
   needs a `// SAFETY:` justification (enforced by the audit
   script); review new blocks for bounds/aliasing/lifetime.
4. Review diffs touching auth, permissions, syscall dispatch,
   network receive, FerFS, and the sshd/httpsd parsers against
   the threat model above; add a negative test or corpus seed
   for every bug found.
5. Add corpus seeds for any new attacker-facing parser before
   it ships.

A full audit pass like this one (fuzz + unsafe + logic review)
repeats when a new attacker-facing surface lands (new network
service, new filesystem, new privilege mechanism) or at least
once per major version.

## Reporting a vulnerability

FerOS is a small project; there is no security team or bug
bounty. If you find a vulnerability:

- Do not publish exploit details before the maintainer has had
  a chance to fix it. Open a private report to the maintainer
  (Dat) through the repository's private vulnerability
  reporting channel if enabled, otherwise contact the
  maintainer directly through the project's public channels
  and ask for a private thread.
- Include: affected version/commit, the surface (syscall,
  service, parser, on-disk structure), a minimal reproducer
  (input file, packet, or program), and observed vs expected
  behavior.
- Expect an acknowledgement within a week. Fixes land as a
  commit with a regression test (negative test or corpus seed)
  and a note in this file's findings; credit is given in the
  commit unless you ask otherwise.
