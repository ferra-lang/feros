#!/bin/sh
# tests/qemu/group3-diskcrypt.sh — Group 3 disk-encryption gate.
# 1) Plain image + feros.encrypt=1: passphrase entered twice,
#    volume converted in place, boots to shell.
# 2) Reboot, correct passphrase: unlocked, boots to shell.
# 3) Reboot, wrong passphrase x3: unlock FAILED, mount refused
#    (kernel halts via test_exit; disk is not formatted).
# Also checks on-disk: sector 0 is ciphertext (no FERFS magic),
# sector 22 carries the FERENC01 header.
set -e
cd "$(dirname "$0")/../.."
QEMU="${QEMU:-qemu-system-x86_64}"
command -v "$QEMU" >/dev/null 2>&1 || { echo "SKIP: $QEMU not installed"; exit 2; }
python3 tools/mkferfs.py build/test-disk.img build/hello.elf build/args.elf >/dev/null
cp build/test-disk.img build/group3-enc.img
python3 - <<'PYEOF'
import os, select, subprocess, sys, time
IMG = "build/group3-enc.img"
PASS = b"correct horse battery"
def boot(append, sends, wait_pat, tmo=240):
    cmd = [os.environ.get("QEMU", "qemu-system-x86_64"), "-kernel",
           "build/feros.elf", "-serial", "stdio", "-display", "none",
           "-no-reboot", "-device",
           "isa-debug-exit,iobase=0xf4,iosize=0x04", "-m", "128M",
           "-drive", f"file={IMG},if=virtio,format=raw",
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
good = sec0[:5] != b"FERFS" and hdr[:8] == b"FERENC01"
print(f"group3-diskcrypt on-disk: {'PASS' if good else 'FAIL'} "
      f"sec0={sec0[:5]!r} hdr={hdr[:8]!r}")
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
sys.exit(0 if ok else 1)
PYEOF
