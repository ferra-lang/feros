# Security tests (Group 5)

- `fuzz.py` — bounded fuzz gate for attacker-facing parsers. It
  assembles a host Ferra harness from the verbatim parser sources
  (PNG/inflate, TLS ClientHello, SSH string framing, DHCP options,
  DNS name decode, `.svc` config, Inter atlas/UTF-8, the
  Ethernet/ARP/IPv4/IPv6/TCP/UDP/ICMP receive path, and FerFS on a
  mutated ramdisk image), mutates the seeds in `corpus/` with a
  fixed-seed PRNG, and checks canaries around raw buffers.
  Default run: 127,000 iterations, ~15 s. `--scale N` multiplies
  iteration counts for a longer local run; `--gen-corpus`
  regenerates the seed corpus. A crash prints the target and the
  fixed seed reproduces it.
- `negative.py` — auth/permission negative tests (see
  docs/SECURITY.md).
- `unsafe-audit.py` — unsafe-block inventory check for
  kernel/drivers (every block needs a `// SAFETY:` justification).

Gate: `tests/security/run.sh` runs all three.
