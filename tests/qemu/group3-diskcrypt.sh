#!/bin/sh
# tests/qemu/group3-diskcrypt.sh — Group 3 disk-encryption gate.
# 1) Plain image + feros.encrypt=1: passphrase entered twice,
#    volume converted in place, boots to shell.
# 2) Reboot, correct passphrase: unlocked, boots to shell.
# 3) Reboot, wrong passphrase x3: unlock FAILED, mount refused
#    (kernel halts via test_exit; disk is not formatted).
# Also checks on-disk: sector 0 is ciphertext (no FERFS magic),
# sector 22 carries the FERENC01 header at version 2 (standard
# RFC 9106 Argon2id KDF).
# 4) Legacy header-v1 volume (key derived with the pre-fix
#    non-standard Argon2id, seeded host-side): unlocks with the
#    legacy algorithm and logs the migration hint; reboot with
#    feros.encrypt=migrate re-encrypts it to header v2; a final
#    plain reboot unlocks as v2. Seeding needs libcrypto
#    (AES-256-XTS via ctypes); without it this part is skipped
#    with a note.
set -e
cd "$(dirname "$0")/../.."
QEMU="${QEMU:-qemu-system-x86_64}"
command -v "$QEMU" >/dev/null 2>&1 || { echo "SKIP: $QEMU not installed"; exit 2; }
python3 tools/mkferfs.py build/test-disk.img build/hello.elf build/args.elf >/dev/null
cp build/test-disk.img build/group3-enc.img
cp build/test-disk.img build/group3-legacy.img
python3 - <<'PYEOF'
import os, select, subprocess, sys, time
IMG = "build/group3-enc.img"
PASS = b"correct horse battery"
def boot(append, sends, wait_pat, tmo=240, img=None):
    cmd = [os.environ.get("QEMU", "qemu-system-x86_64"), "-kernel",
           "build/feros.elf", "-serial", "stdio", "-display", "none",
           "-no-reboot", "-device",
           "isa-debug-exit,iobase=0xf4,iosize=0x04", "-m", "128M",
           "-drive", f"file={img or IMG},if=virtio,format=raw",
           "-netdev", "user,id=n0", "-device",
           "virtio-net-pci,netdev=n0,mac=52:54:00:12:34:56"]
    if append:
        cmd += ["-append", append]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    buf = b""; t0 = time.time(); sent = 0
    while time.time() - t0 < tmo:
        r, _, _ = select.select([p.stdout], [], [], 0.2)
        if r:
            c = os.read(p.stdout.fileno(), 65536)
            if not c:
                break
            buf += c
            while sent < len(sends) and \
                    buf.count(b"disk passphrase: ") > sent:
                p.stdin.write(sends[sent] + b"\n"); p.stdin.flush()
                sent += 1
            if wait_pat in buf:
                break
        if p.poll() is not None:
            break
    rc = p.poll()
    if rc is None:
        p.kill()
    p.wait()
    return buf.decode(errors="replace"), rc, time.time() - t0
ok = True
s, rc, dt = boot("feros.encrypt=1", [PASS, PASS], b"feros$ ")
good = "diskcrypt xts selftest PASS" in s and \
    "disk encryption: converted" in s and \
    "disk encryption: enabled (AES-256-XTS)" in s and "feros$ " in s
print(f"group3-diskcrypt convert: {'PASS' if good else 'FAIL'} {dt:.1f}s")
ok = ok and good
with open(IMG, "rb") as f:
    sec0 = f.read(512); f.seek(22 * 512); hdr = f.read(512)
version = int.from_bytes(hdr[80:88], "little")
good = sec0[:5] != b"FERFS" and hdr[:8] == b"FERENC01" and version == 2
print(f"group3-diskcrypt on-disk: {'PASS' if good else 'FAIL'} "
      f"sec0={sec0[:5]!r} hdr={hdr[:8]!r} version={version}")
ok = ok and good
s, rc, dt = boot("", [PASS], b"feros$ ")
good = "disk encryption: unlocked (AES-256-XTS)" in s and "feros$ " in s
print(f"group3-diskcrypt unlock-correct: {'PASS' if good else 'FAIL'} {dt:.1f}s")
ok = ok and good
s, rc, dt = boot("", [b"wrong1", b"wrong2", b"wrong3"],
                  b"refusing to mount")
good = "disk encryption: unlock FAILED, refusing to mount" in s \
    and "feros$ " not in s
print(f"group3-diskcrypt unlock-wrong: {'PASS' if good else 'FAIL'} "
      f"{dt:.1f}s exit={rc}")
ok = ok and good
with open(IMG, "rb") as f:
    f.seek(22 * 512); hdr = f.read(8)
good = hdr == b"FERENC01"
print(f"group3-diskcrypt not-formatted: {'PASS' if good else 'FAIL'}")
ok = ok and good

# --- Legacy header-v1 volume: seed host-side, unlock, migrate.
LEG = "build/group3-legacy.img"
try:
    import ctypes, ctypes.util, hashlib, struct
    sys.path.insert(0, "tests/host")
    from legacy_argon2 import argon2id
    lib = ctypes.CDLL(ctypes.util.find_library("crypto"))
    lib.EVP_CIPHER_CTX_new.restype = ctypes.c_void_p
    lib.EVP_aes_256_xts.restype = ctypes.c_void_p
    def xts(key, sector, data):
        ctx = lib.EVP_CIPHER_CTX_new()
        out = ctypes.create_string_buffer(len(data) + 32)
        outlen = ctypes.c_int(0); finlen = ctypes.c_int(0)
        assert lib.EVP_EncryptInit_ex(
            ctypes.c_void_p(ctx),
            ctypes.c_void_p(lib.EVP_aes_256_xts()), None, key,
            sector.to_bytes(16, "little")) == 1
        lib.EVP_CIPHER_CTX_set_padding(ctypes.c_void_p(ctx), 0)
        assert lib.EVP_EncryptUpdate(
            ctypes.c_void_p(ctx), out, ctypes.byref(outlen),
            data, len(data)) == 1
        assert lib.EVP_EncryptFinal_ex(
            ctypes.c_void_p(ctx), ctypes.byref(out, outlen.value),
            ctypes.byref(finlen)) == 1
        lib.EVP_CIPHER_CTX_free(ctypes.c_void_p(ctx))
        return out.raw[:outlen.value + finlen.value]
    salt = bytes(range(16))
    key = argon2id(PASS, salt, 8192, 2, 1, outlen=64, legacy=True)
    with open(LEG, "r+b") as f:
        img = bytearray(f.read())
        total = len(img) // 512
        for sector in range(total):
            if sector == 22:
                continue
            img[sector*512:(sector+1)*512] = xts(
                key, sector, bytes(img[sector*512:(sector+1)*512]))
        hdr = bytearray(512)
        hdr[0:8] = b"FERENC01"; hdr[8:24] = salt
        struct.pack_into("<QQQ", hdr, 24, 2, 8192, 1)
        hdr[48:80] = hashlib.sha256(
            key + b"FerOS disk unlock v1").digest()
        struct.pack_into("<QQ", hdr, 80, 1, total)
        img[22*512:23*512] = hdr
        f.seek(0); f.write(img)
    s, rc, dt = boot("", [PASS], b"feros$ ", img=LEG)
    good = "diskcrypt argon2id legacy" in s and \
        "legacy Argon2id KDF (header v1)" in s and \
        "disk encryption: unlocked (AES-256-XTS)" in s and "feros$ " in s
    print(f"group3-diskcrypt legacy-unlock: "
          f"{'PASS' if good else 'FAIL'} {dt:.1f}s")
    ok = ok and good
    s, rc, dt = boot("feros.encrypt=migrate", [PASS], b"feros$ ", img=LEG)
    good = "migrating legacy volume" in s and \
        "migrated to header v2" in s and "feros$ " in s
    print(f"group3-diskcrypt legacy-migrate: "
          f"{'PASS' if good else 'FAIL'} {dt:.1f}s")
    ok = ok and good
    with open(LEG, "rb") as f:
        f.seek(22 * 512); hdr = f.read(512)
    version = int.from_bytes(hdr[80:88], "little")
    good = hdr[:8] == b"FERENC01" and version == 2
    print(f"group3-diskcrypt legacy-on-disk-v2: "
          f"{'PASS' if good else 'FAIL'} version={version}")
    ok = ok and good
    s, rc, dt = boot("", [PASS], b"feros$ ", img=LEG)
    good = "legacy Argon2id KDF" not in s and \
        "disk encryption: unlocked (AES-256-XTS)" in s and "feros$ " in s
    print(f"group3-diskcrypt migrated-unlock: "
          f"{'PASS' if good else 'FAIL'} {dt:.1f}s")
    ok = ok and good
except Exception as e:
    print(f"group3-diskcrypt legacy: SKIP ({e})")
sys.exit(0 if ok else 1)
PYEOF
