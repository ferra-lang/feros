#!/bin/sh
# Group 3 Secure Boot groundwork gate: signed kernel boots
# with "signature OK", a one-byte tamper in .text halts with
# "signature FAIL", unsigned dev build boots with a warning.
set -eu
cd "$(dirname "$0")/../.."
./scripts/build.sh >/dev/null 2>&1
python3 tools/mkferfs.py build/test-disk.img build/hello.elf build/args.elf >/dev/null
cp build/feros.elf build/feros-signed.elf
python3 tools/sign-kernel.py build/feros-signed.elf build/group3-signkey.pem >/dev/null
cp build/feros-signed.elf build/feros-tampered.elf
python3 - <<'PY'
d = bytearray(open("build/feros-tampered.elf", "rb").read())
d[0x20000] ^= 0xFF  # inside .text (file offset, PT_LOAD @0x1000)
open("build/feros-tampered.elf", "wb").write(d)
PY
boot() {
    python3 - "$1" "$2" <<'PYEOF'
import os, select, subprocess, sys, time
elf, log = sys.argv[1], sys.argv[2]
p = subprocess.Popen(["qemu-system-x86_64", "-kernel", elf, "-serial", "stdio",
    "-display", "none", "-no-reboot",
    "-device", "isa-debug-exit,iobase=0xf4,iosize=0x04", "-m", "128M",
    "-drive", "file=build/test-disk.img,if=virtio,format=raw",
    "-netdev", "user,id=n0",
    "-device", "virtio-net-pci,netdev=n0,mac=52:54:00:12:34:56"],
    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
buf = b""; t0 = time.time()
while time.time() - t0 < 90:
    r, _, _ = select.select([p.stdout], [], [], 0.2)
    if r:
        c = os.read(p.stdout.fileno(), 65536)
        if not c:
            break
        buf += c
        if b"F1 self-test: 14/14" in buf or b"signature FAIL" in buf:
            break
    if p.poll() is not None:
        break
p.kill()
open(log, "wb").write(buf)
PYEOF
}
boot build/feros-signed.elf /tmp/group3-sb-signed.log
grep -q "secureboot: signature OK" /tmp/group3-sb-signed.log
grep -q "F1 self-test: 14/14" /tmp/group3-sb-signed.log
echo "group3-secureboot signed: PASS"
boot build/feros-tampered.elf /tmp/group3-sb-tampered.log
grep -q "secureboot: signature FAIL" /tmp/group3-sb-tampered.log
if grep -q "F1 self-test" /tmp/group3-sb-tampered.log; then
    echo "group3-secureboot tampered: FAIL (boot continued)"; exit 1
fi
echo "group3-secureboot tampered: PASS"
boot build/feros.elf /tmp/group3-sb-unsigned.log
grep -q "secureboot: unsigned dev build" /tmp/group3-sb-unsigned.log
grep -q "F1 self-test: 14/14" /tmp/group3-sb-unsigned.log
echo "group3-secureboot unsigned: PASS"
