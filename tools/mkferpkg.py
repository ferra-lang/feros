#!/usr/bin/env python3
"""mkferpkg.py — build a .ferpkg bundle for ferra-pkg.

Usage: mkferpkg.py <name> <version> <out.ferpkg> <guest-path>=<host-file>[:mode:uid:gid]...
       mkferpkg.py --sign <privkey-hex-file> <name> <version> <out> <spec>...
       mkferpkg.py --keygen <prefix>   (writes <prefix>.key/.pub)
       mkferpkg.py --hash <file>       (chained bundle hash, registry index)

Format (see PHASE-C.md):
  FERPKG1\nname=<name>\nversion=<version>\n
  file=<path> <mode-octal> <uid> <gid> <size> <sha256hex>\n ...
  data\n<raw bytes concatenated in manifest order>
Checksum: SHA-256 chained over 1024-byte chunks
(h = SHA256(chunk0); h = SHA256(h || chunk_i)).

Signed bundles (Group 2) use FERPKG2 and a sig= line before
data: ECDSA P-256 (RFC 6979) over SHA-256 of every header
byte before the sig line. The guest verifies against
/etc/ferra-pkg/trusted.pub (130 hex chars, uncompressed
point). Pure-Python P-256 here: no cryptography module.
"""
import hashlib
import hmac as hmac_mod
import os
import sys

# --- Pure-Python P-256 (signing only) ---
_P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
_A = _P - 3
_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
_GX = 0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296
_GY = 0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5


def _inv(x, m):
    return pow(x, -1, m)


def _add(p1, p2):
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    x1, y1 = p1
    x2, y2 = p2
    if x1 == x2 and (y1 + y2) % _P == 0:
        return None
    if p1 == p2:
        lam = (3 * x1 * x1 + _A) * _inv(2 * y1, _P) % _P
    else:
        lam = (y2 - y1) * _inv(x2 - x1, _P) % _P
    x3 = (lam * lam - x1 - x2) % _P
    return x3, (lam * (x1 - x3) - y1) % _P


def _mul(k, point=(_GX, _GY)):
    r = None
    while k:
        if k & 1:
            r = _add(r, point)
        point = _add(point, point)
        k >>= 1
    return r


def _rfc6979(priv, digest):
    bx = priv.to_bytes(32, "big") + (int.from_bytes(digest, "big") % _N).to_bytes(32, "big")
    v = b"\x01" * 32
    k = b"\x00" * 32
    k = hmac_mod.new(k, v + b"\x00" + bx, hashlib.sha256).digest()
    v = hmac_mod.new(k, v, hashlib.sha256).digest()
    k = hmac_mod.new(k, v + b"\x01" + bx, hashlib.sha256).digest()
    v = hmac_mod.new(k, v, hashlib.sha256).digest()
    while True:
        v = hmac_mod.new(k, v, hashlib.sha256).digest()
        cand = int.from_bytes(v, "big")
        if 1 <= cand < _N:
            return cand
        k = hmac_mod.new(k, v + b"\x00", hashlib.sha256).digest()
        v = hmac_mod.new(k, v, hashlib.sha256).digest()


def ecdsa_sign(priv, digest):
    z = int.from_bytes(digest, "big")
    k = _rfc6979(priv, digest)
    r = _mul(k)[0] % _N
    s = _inv(k, _N) * (z + r * priv) % _N
    return r.to_bytes(32, "big") + s.to_bytes(32, "big")


def pubkey_hex(priv):
    x, y = _mul(priv)
    return (b"\x04" + x.to_bytes(32, "big") + y.to_bytes(32, "big")).hex()


def pkg_hash(data):
    if not data:
        return hashlib.sha256(b"").hexdigest()
    h = None
    for off in range(0, len(data), 1024):
        chunk = data[off:off + 1024]
        h = hashlib.sha256(chunk if h is None else h + chunk).digest()
    return h.hex()


def main():
    if len(sys.argv) >= 3 and sys.argv[1] == "--keygen":
        priv = int.from_bytes(os.urandom(32), "big") % (_N - 1) + 1
        with open(sys.argv[2] + ".key", "w") as f:
            f.write(f"{priv:064x}\n")
        with open(sys.argv[2] + ".pub", "w") as f:
            f.write(pubkey_hex(priv) + "\n")
        print(f"mkferpkg: wrote {sys.argv[2]}.key/.pub")
        return 0
    if len(sys.argv) >= 3 and sys.argv[1] == "--hash":
        with open(sys.argv[2], "rb") as f:
            print(pkg_hash(f.read()))
        return 0
    priv = None
    args = sys.argv[1:]
    if len(args) >= 2 and args[0] == "--sign":
        with open(args[1]) as f:
            priv = int(f.read().strip(), 16)
        args = args[2:]
    if len(args) < 4:
        print(__doc__)
        return 2
    name, version, out = args[0], args[1], args[2]
    lines = ["FERPKG2" if priv else "FERPKG1",
             f"name={name}", f"version={version}"]
    payload = b""
    for spec in args[3:]:
        guest, rest = spec.split("=", 1)
        parts = rest.rsplit(":", 3)
        mode, uid, gid, host = "644", "0", "0", rest
        if len(parts) == 4 and all(p.isdigit() for p in parts[1:]):
            host, mode, uid, gid = parts
        with open(host, "rb") as f:
            data = f.read()
        lines.append(f"file={guest} {mode} {uid} {gid} {len(data)} "
                     f"{pkg_hash(data)}")
        payload += data
    header = ("\n".join(lines) + "\n").encode()
    if priv:
        sig = ecdsa_sign(priv, hashlib.sha256(header).digest())
        header += f"sig={sig.hex()}\n".encode()
    header += b"data\n"
    with open(out, "wb") as f:
        f.write(header)
        f.write(payload)
    print(f"mkferpkg: wrote {out} ({name} {version}, "
          f"{len(args) - 3} files, {len(payload)} payload bytes"
          f"{', signed' if priv else ''})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
