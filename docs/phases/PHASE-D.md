# Phase D — Server completeness part 2 (2026-12-11)

Phase D adds the network-facing server pieces that Phase C left
open: DHCP, DNS, IPv6 basics, freestanding crypto, HTTPS, SSH,
an ACME HTTP-01 responder, and a fail2ban equivalent. Gates are
in `tests/qemu/phased.sh` (`dhcp|dns|ipv6|crypto|https|ssh|
fail2ban|acme`), driven by `tests/host/phased-drive.py` against QEMU
slirp (hostfwd) or the Python socket peer (`tests/host/hostpeer.py`).

Measured gate results (2026-12-11, this host, TCG):

| Sub-task | Gate | Result |
| --- | --- | --- |
| DHCP | `tests/qemu/phased.sh dhcp` | 14/14 |
| DNS | `tests/qemu/phased.sh dns` | 10/10 |
| IPv6 | `tests/qemu/phased.sh ipv6` | 11/11 |
| Crypto + FerFS big file | `tests/qemu/phased.sh crypto` | 13/13 |
| HTTPS | `tests/qemu/phased.sh https` | 12/12 |
| SSH | `tests/qemu/phased.sh ssh` | 9/9 |
| fail2ban | `tests/qemu/phased.sh fail2ban` | 12/12 |
| ACME responder | `tests/qemu/phased.sh acme` | 4/4 |

Boot to shell prompt is ~25–30 s wall-clock on this host with
all services enabled (httpsd/sshd generate keys on first boot);
a TLS handshake takes ~40–50 s and an SSH kex similar, because
the extracted Ferra crypto is unoptimised limb arithmetic under
TCG. These are environment numbers, not protocol limits.

## 1. Kernel foundation

New syscalls: 35 `bind` (bit0 flag = DHCP/broadcast socket),
36 `netcfg` (get/set IPv4 config, peer address, gratuitous
ARP, lease metadata, entropy source), 37 `getrandom`,
38 `ban` (kernel ban list, 8 entries with expiry ticks),
39 `connect6`. IPv4 config is dynamic state (default static
10.0.2.15/24, gateway 10.0.2.2, DNS 10.0.2.3) replaceable at
runtime by root via `netcfg`. Banned IPv4 sources are silently
dropped on inbound TCP SYN and UDP.

Entropy: `getrandom` uses RDRAND when CPUID exposes it
(QEMU `-cpu qemu64,+rdrand` in the gates; daemons log
`entropy=rdrand`), otherwise an xorshift64 fallback seeded
from RTC epoch, ticks, MAC and a counter, logged as
`entropy=fallback-xorshift WARNING weak entropy`. The fallback
is **not** suitable for production keys; it exists so the
daemons still run on CPU models without RDRAND.

TCP receive buffer cap was raised 2048 → 4096 bytes (the RX
buffer is a full page): an OpenSSH first flight (banner +
~1.5 KiB KEXINIT + ECDH_INIT) otherwise lost segments.

FerFS gained chained indirect blocks: files up to 265 blocks
keep the old layout exactly; beyond that, indirect[1] entry
127 links chain blocks of 127 data entries each. Image-builder
maximum is 1281 blocks = 655,872 bytes (was 136,192). Caveat:
a pre-Phase-D plain 266-block file whose indirect[1] entry 127
is data would now be read as a chain pointer; new images and
kernel-written files never produce that ambiguity. The crypto
gate writes and verifies a 200,000-byte file.

## 2. DHCP client — full, gated end-to-end

`/bin/dhcp` (59,832-byte ELF): DISCOVER/OFFER/REQUEST/ACK over
UDP broadcast 68→67, applies the lease via `netcfg`,
gratuitous ARP, writes `/etc/resolv.conf` and `/etc/net.conf`.
`dhcp status` prints the kernel config. Exit 0 = lease,
2 = fallback (static config kept), 1 = error. There is no
background renewal daemon; cron can re-run it before expiry.

Gate (14/14): socket-peer DHCP server offering
10.0.2.99/24 (lease applied, config source becomes `dhcp`,
resolv.conf/net.conf written); fallback boot with no server
(static 10.0.2.15 kept); and a slirp boot where QEMU's own
DHCP server leases 10.0.2.15, gateway 10.0.2.2, DNS 10.0.2.3,
lease 86400. So despite the F7 slirp guest-UDP drop,
**slirp DHCP broadcast works** in this environment.

## 3. DNS resolver — full via peer; slirp DNS blocked by environment

`/bin/resolve` (65,200-byte ELF): A and AAAA queries,
compression-pointer parsing, CNAME following (≤3 hops),
nameserver from `/etc/resolv.conf`, else kernel netcfg DNS,
else 10.0.2.3. TTL cache in `/tmp/dns-cache.txt`
(`name TYPE expiry_epoch value`), shared across invocations,
expired entries pruned, `resolve --flush`. Literal IPv4
returns itself; IPv6 answers print with `::` compression.

Gate (10/10): peer DNS server (nameserver learned from the
DHCP lease), A record, cached second lookup with the peer
query count unchanged, AAAA `2001:db8::1`, short-TTL (2 s)
expiry and re-query, cache flush. A manual slirp probe
(`resolve example.com` via 10.0.2.3) got no reply, consistent
with the F7 slirp guest-UDP drop: **the resolver is proven
end-to-end against the peer; slirp DNS does not work in this
environment** and is not claimed to.

## 4. IPv6 basics — link-local subset, gated

Scope: link-local `fe80::/64` (EUI-64 from MAC), `::1`
loopback, ICMPv6 echo, neighbour solicitation/advertisement,
UDP and TCP over IPv6. No global addresses, SLAAC/router
discovery, extension headers, or fragmentation. Loopback and
own-link-local traffic is delivered locally in the kernel and
exempt from the firewall default-deny.

Gate (11/11) with `/bin/v6test` and peer probes: link-local
`fe80::5054:ff:fe12:3456`, UDP/TCP/ICMPv6 `::1` loopback,
guest-initiated UDP + ICMPv6 echo to the host link-local
(ND resolution on the wire), and peer-initiated NS/NA, echo,
UDP echo (9111) and TCP echo (9110). Slirp IPv6 is not used
or claimed. Two bugs were found and fixed while gating:
segment scratch for TCP6/UDP6 was a 1.2 KiB stack array and
loopback delivery recurses (SYN → SYN+ACK → ACK), overflowing
the kernel stack; and the segment scratch initially aliased
the socket TX payload buffer, corrupting UDP payloads.

## 5. Freestanding crypto + HTTPS — full subset, gated with curl

Port check (measured): Ferra `packages/crypto` does not
compile freestanding as-is — `random_bytes` reads
`/dev/urandom` via `std::fs`; `packages/tls` additionally
needs `std::net`/`std::time`, and `packages/dns` needs
`std::fs`/`std::net`. With `random_bytes` stubbed the whole
crypto package compiles to a 444,456-byte ELF (no useful
dead-code elimination), far over the old FerFS file cap.
Phase D therefore extracts verbatim function subsets with
`tools/extract-crypto.py` (dependency closure over called
identifiers) and supplies `random_bytes` from `SYS_GETRANDOM`.
Crypto has SHA-256/512/384, HMAC/HKDF, ChaCha20-Poly1305,
AES-GCM, X25519, P-256 ECDSA/ECDH, RSA, SHA3, ML-KEM/ML-DSA;
**no Ed25519**, so SSH host keys are ECDSA P-256.

Allocator findings (the hard part): Ferra's freestanding
allocator is bump-only with a no-op `ferra_free`, and the
extracted field arithmetic allocates tens of MiB of
short-lived limb Vecs per P-256 operation. `tools/
patch-alloc.py` rewrites the generated assembly allocator
into size-class free lists behind a 262144-entry quarantine
ring. The quarantine is load-bearing: Ferra codegen drops
some moved Vecs at scope exit (a returned Vec is freed by its
producer), which the bump allocator hid by never reusing
memory; immediate reuse corrupts live results (measured:
SHA-256 test vector fails). Crypto programs request a 56 MiB
heap via a PT_NOTE the loader honours (default remains
1 MiB); the load region grew to 64 MiB, which reserves that
much physical RAM — a real tradeoff, documented here.
ECDSA signing uses a fixed-buffer mod-n implementation in
the daemon bodies (`sign_fixed`): the extracted
`ecdsa_p256_sign` double-and-add mod-n inverse allocates
enough to OOM even with the free-list allocator. Its output
was verified byte-identical to the extracted signer on host.

`/bin/cryptotest` gate (13/13): SHA-256("abc") and X25519
RFC 7748 vectors, ChaCha20-Poly1305 and AES-128-GCM
round-trips with tamper rejection, P-256 base point,
deterministic ECDSA sign, getrandom draws differ, and the
200,000-byte FerFS file above.

`/bin/httpsd` (supervised service, user `www`, port 443) is a
TLS 1.3 server subset: only `TLS_CHACHA20_POLY1305_SHA256`,
only X25519 key share, `ecdsa_secp256r1_sha256`
CertificateVerify. No client certs, ALPN, resumption/PSK,
0-RTT, or TLS 1.2. The self-signed P-256 certificate
(CN=`feros`, SAN `localhost` + `127.0.0.1`, validity
2026–2036) and key are generated on first boot into
`/etc/https/` (key 0600) and loaded on later boots. One
connection per process, then the supervisor restarts it —
heap accumulation across handshakes makes long-lived
processes unreliable with the current allocator.

Gate (12/12): `curl -k https://127.0.0.1:18444/` returns 200
`FerOS HTTPS OK` via slirp hostfwd; `openssl s_client`
reports `TLSv1.3, Cipher is TLS_CHACHA20_POLY1305_SHA256`
and subject CN=feros; second boot on the same disk loads the
stored cert and serves again.

## 6. SSH server — subset

`/bin/sshd` (supervised service, root, port 22): SSH-2,
kex `curve25519-sha256`, host key `ecdsa-sha2-nistp256`
(generated first boot, `/etc/ssh/hostkey.bin` 0600), cipher
`aes128-ctr` + `hmac-sha2-256` only, password auth against
`/etc/shadow` via `SYS_AUTH`, auth results appended to
`/var/log/auth.log` (`ok|fail <ip> <user> <epoch>`). One
session per process: after auth it drops to the user's
uid/gid and serves a built-in shell (`echo`, `id`, `whoami`,
`ls`, `cat`, `help`, `exit`); exec and shell channels without
a tty. No pty, publickey auth, port forwarding, sftp/scp.
Built-in shell instead of exec'ing `/bin/sh` because FerOS
has no pipes/ptys to connect a channel to a child process.

Gate (9/9) with the host OpenSSH client: `ssh alice@… 'echo
SSH-OK'` returns SSH-OK, `id` shows uid=1000, wrong password
rejected, and `/var/log/auth.log` contains both `ok` and
`fail` lines with source IP 10.0.2.2. Two interoperability
bugs were found while gating: ECDSA-SHA2 signs SHA256(H),
not H itself; and the original aes128-gcm@openssh.com packet
layer was rejected by OpenSSH on server-to-client packets
(MAC errors) while client-to-server decrypted fine, so the
cipher is aes128-ctr + hmac-sha2-256.

## 7. ACME — HTTP-01 responder (Phase D) + full client (Group 2)

Phase D shipped the responder: httpd serves
`/.well-known/acme-challenge/<token>` from the document root
(gate 4/4).

Group 2 (2026-12-14) added the full client, `/bin/acme`
(`user/acme`, Server edition), configured by
`/etc/acme/acme.conf` (`directory`, `domain`, `email`, `ca`,
`webroot`, `cert`, `cert_pem`, `key`, `account_key`):

- Outbound TLS 1.3 HTTPS client on the extracted crypto:
  TLS_CHACHA20_POLY1305_SHA256 + X25519 only, SNI for DNS
  names, minimal DNS A lookup (`/etc/resolv.conf`, else
  netcfg), HTTP/1.1 with Content-Length and chunked bodies.
  No ALPN, resumption, 0-RTT, HelloRetryRequest, or TLS 1.2.
- CA validation: the Certificate message chain (leaf +
  intermediates, max 4) is verified link by link to the
  pinned CA certificate (`ca=`, DER): ECDSA P-256/SHA-256
  and P-384/SHA-384 signatures (mixed links verify by
  issuer curve, so a P-256 leaf under a P-384 intermediate
  works), issuer/subject chaining, basicConstraints
  CA:TRUE on issuers, validity window against SYS_TIME
  (1h clock-skew tolerance: the guest clock is RTC-at-boot
  plus ticks and lags under QEMU TCG, measured when a
  just-issued leaf looked not-yet-valid), SAN dNSName
  (exact or one-label wildcard) or iPAddress match for the
  directory host, then CertificateVerify
  (`ecdsa_secp256r1_sha256` or `ecdsa_secp384r1_sha384`,
  matching the leaf key; both offered in
  `signature_algorithms` and `signature_algorithms_cert`)
  and Finished. A presented cert byte-identical to the
  pinned CA is the trust anchor and needs no signature
  check. SHA-384 is extracted from packages/crypto;
  P-384 verify is hand-written in the acme body
  (24x16-bit limbs mirroring the extracted P-256 pattern,
  on a fixed limb pool with binary-extended-GCD inverses:
  a Vec-per-field-op version and Fermat inverses each
  measured minutes per verify under QEMU TCG; upstream's
  `ecdsa_p384_verify` sits on a generic Montgomery layer
  behind a struct that the function-level extractor
  cannot lift).
- RFC 8555 flow: directory, newNonce, newAccount (ES256
  JWS with JWK; account key persisted raw 32-byte, 0600),
  newOrder, authorization, http-01 (key authorization
  written under `<webroot>/.well-known/acme-challenge/`,
  served by the Phase D responder), challenge trigger +
  polling, finalize with a fresh P-256 key and a CSR
  carrying a SAN extension, order polling, certificate
  download; installs PEM (`cert_pem`), first-cert DER
  (`cert`, for httpsd) and the raw key (`key`, 0600), then
  asks the supervisor to restart httpsd (best effort).
  badNonce is retried once with the fresh Replay-Nonce.
- Renewal: `acme renew [cfg]` re-issues only when the
  installed cert (`cert=`) is missing, unparsable, not
  yet valid (beyond the skew tolerance), expired,
  expiring within 30 days, or its SAN does not cover
  `domain=`; otherwise it reports the remaining days and
  exits 0 without network traffic. Both modes
  idempotently ensure a daily `/etc/crontab` entry
  (`17 3 * * * root acme renew`) exists, leaving an
  operator-edited schedule alone and refusing to rewrite
  a crontab too large to read whole.
- Process model: the parent respawns `/bin/acme` per ACME
  request (one TLS handshake + one JWS sign per child,
  state in `/etc/acme/state`), because the extracted
  crypto's allocation volume plus the allocator quarantine
  exhausts one process after ~1 handshake (httpsd is one
  connection per process for the same reason). A full run
  is ~9 child handshakes and takes minutes under QEMU TCG.

Gate (`tests/qemu/group2.sh acme`, 28/28): a local mock
ACME directory (`tests/host/acme-mock.py`) serving a
Let's-Encrypt-shaped chain (pinned P-384 root -> P-384
intermediate -> P-256 leaf SAN IP:10.0.2.2, SHA-384
signatures throughout) verifies JWS signatures and
single-use nonces host-side, fetches the http-01 key
authorization from the guest httpd via hostfwd and checks
the account thumbprint, verifies the CSR with openssl
and signs it SHA-384 with the intermediate. Runs: an
expired leaf is rejected on validity, a P-384 leaf
handshake (chain + `ecdsa_secp384r1_sha384`
CertificateVerify) is accepted against a directory-only
mock, pinning the wrong P-384 root (same subject name)
is rejected at signature validation, then `acme renew`
with a seeded 10-day installed cert re-issues and
installs the crontab entry, and a second `acme renew`
reports not-due on the fresh 90-day cert with the cron
entry idempotent. The issued leaf verifies host-side to
the P-384 root with SAN `example.test`. The gate takes
~40 minutes under QEMU TCG on a contended host (nine
child handshakes, each with two P-384 chain verifies,
X25519, and usually an ES256 JWS sign).

**Unverified vs real Let's Encrypt:** not tested against
LE or any public CA. The chain shape LE uses (P-384
intermediate/root, ECDSA-SHA384) is now verifiable and
offered, and renewal is wired to cron + httpsd restart,
but a real run still needs a public domain with DNS +
port 80 reachability for http-01 and the ISRG Root X2
DER pinned as `ca=`. RSA chains are unsupported, there
is no CA store (one pinned CA file), no
dns-01/tls-alpn-01, no account key rollover/revocation,
and no external account binding.

## 8. fail2ban equivalent — subset

`/bin/fail2ban` (supervised service, root): polls
`/var/log/auth.log` every 2 s, counts `fail <ip> …` lines per
source IP within `findtime`, and at `maxretry` adds a kernel
ban (`SYS_BAN`) for `bantime` seconds; config in
`/etc/fail2ban.conf` (defaults maxretry=3, findtime=600,
bantime=600). Bans are enforced in the kernel (silent drop
of inbound TCP SYN/UDP from the banned IPv4) and managed
with `fw bans|ban <ip> [secs]|unban <ip>`; expiry is
kernel-side and lazy. Adaptations/limits: console login
failures have no source IP, so this applies to network auth
(SSH) only; the watcher re-reads the first 7000 bytes of the
auth log (no rotation yet), so very long logs can hide recent
failures; the ban list holds 8 entries.

Gate (12/12): three real failed SSH logins from 10.0.2.2,
`FAIL2BAN ban 10.0.2.2 bantime=600`, `fw bans` lists it, a
correct-password SSH attempt is blocked while banned,
`fw unban 10.0.2.2`, and SSH works again (`AFTER-UNBAN`).
Bantime expiry is kernel-side; the gate uses manual unban
rather than waiting out 600 s.

## 9. Edition registration and regressions

New Server-edition packages: `dhcp`, `resolve`, `v6test`,
`httpsd`, `sshd`, `fail2ban`, `cryptotest` (registry in
`tools/edition.py`, declaration in `editions/server.toml`).
Firewall defaults gain `allow tcp 443` / `allow tcp 22` when
httpsd/sshd are present. Regression gates re-run 2026-12-11 after Phase D: scripts/check.sh
all structural checks passed, tests/qemu/boot.sh all gates passed,
tests/qemu/f8.sh all gates passed, Phase A conc 5 rounds × 4
concurrent (20/20 HTTP 200), Phase B all PASS, Phase C all
PASS (services 12/12, users 20/20, pkg 14/14, firewall
10/10, cron 7/7, A/B 19/19). Phase B/C gate drivers now boot
with 512 MiB guest RAM: the crypto daemons' eager 56 MiB
heaps do not fit the old 128 MiB gate configuration.
