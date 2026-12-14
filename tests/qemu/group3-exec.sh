#!/bin/sh
# tests/qemu/group3-exec.sh — Group 3 exec-entry fault gate.
# Boots the minimal test image and execs /bin/hello 40 times
# from the embedded shell (task-slot reuse many times over).
# Before the Group 3 fix this failed within the first few
# execs ("hello: cannot run" once the PMM next-fit hint
# entered the private user region, and intermittently the
# Phase E entry-fetch fault when a reused slot was published
# READY before its PML4 field was written). Pass = 40/40
# "HELLO FROM DISK", zero vec=14 user faults.
set -e
cd "$(dirname "$0")/../.."
QEMU="${QEMU:-qemu-system-x86_64}"
command -v "$QEMU" >/dev/null 2>&1 || { echo "SKIP: $QEMU not installed"; exit 2; }
python3 tools/mkferfs.py build/test-disk.img build/hello.elf build/args.elf >/dev/null
python3 - <<'PYEOF'
import os, select, subprocess, sys, time
N = 40
cmd = [os.environ.get("QEMU", "qemu-system-x86_64"), "-kernel",
       "build/feros.elf", "-serial", "stdio", "-display", "none",
       "-device", "isa-debug-exit,iobase=0xf4,iosize=0x04", "-m", "128M",
       "-drive", "file=build/test-disk.img,if=virtio,format=raw",
       "-netdev", "user,id=n0", "-device",
       "virtio-net-pci,netdev=n0,mac=52:54:00:12:34:56"]
p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                     stderr=subprocess.STDOUT)
buf = b""; t0 = time.time(); sent = 0; base = None
while time.time() - t0 < 420:
    r, _, _ = select.select([p.stdout], [], [], 0.2)
    if r:
        c = os.read(p.stdout.fileno(), 65536)
        if not c:
            break
        buf += c
        if base is None and b"feros$ " in buf:
            base = (buf.count(b"HELLO FROM DISK"),
                    buf.count(b"USER FAULT vec=14"),
                    buf.count(b"feros$ "))
        if base:
            pc = buf.count(b"feros$ ") - base[2]
            if sent < N and pc >= sent:
                p.stdin.write(b"hello\n"); p.stdin.flush(); sent += 1
            if sent >= N and pc >= N:
                break
    if p.poll() is not None:
        break
p.kill(); p.wait()
s = buf.decode(errors="replace"); b = base or (0, 0, 0)
ok = s.count("HELLO FROM DISK") - b[0]
faults = s.count("USER FAULT vec=14") - b[1]
print(f"group3-exec: {ok}/{N} hello, vec14 faults={faults}, "
      f"wall={time.time()-t0:.1f}s")
for line in s.splitlines():
    if "USER FAULT" in line or "cannot run" in line:
        print(line.strip())
sys.exit(0 if ok == N and faults == 0 else 1)
PYEOF
