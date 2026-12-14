#!/bin/sh
# tests/qemu/group3-smp.sh — Group 3 SMP gate: boot -smp 2 and
# -smp 4, require all CPUs online, the 20000-unit kernel work
# queue drained by every CPU (active == cpus, per-cpu counts
# all > 0), checksum verified against serial recomputation,
# and boot continuing into F3 afterwards.
set -e
cd "$(dirname "$0")/../.."
QEMU="${QEMU:-qemu-system-x86_64}"
command -v "$QEMU" >/dev/null 2>&1 || { echo "SKIP: $QEMU not installed"; exit 2; }
python3 tools/mkferfs.py build/test-disk.img build/hello.elf build/args.elf >/dev/null
python3 - <<'PYEOF'
import os, re, select, subprocess, sys, time
def boot(smp):
    cmd = [os.environ.get("QEMU", "qemu-system-x86_64"), "-kernel",
           "build/feros.elf", "-serial", "stdio", "-display", "none",
           "-no-reboot", "-m", "128M", "-smp", str(smp),
           "-drive", "file=build/test-disk.img,if=virtio,format=raw",
           "-netdev", "user,id=n0", "-device",
           "virtio-net-pci,netdev=n0,mac=52:54:00:12:34:56"]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    buf = b""; t0 = time.time()
    while time.time() - t0 < 90:
        r, _, _ = select.select([p.stdout], [], [], 0.2)
        if r:
            c = os.read(p.stdout.fileno(), 65536)
            if not c:
                break
            buf += c
            if b"F3 self-test: 7/7" in buf:
                break
        if p.poll() is not None:
            break
    p.kill(); p.wait()
    return buf.decode(errors="replace")
ok = True
for smp in (2, 4):
    s = boot(smp)
    m = re.search(r"SMP: cpus=(\d+) ids=([\d,]+) work=(\d+)/(\d+) "
                  r"active=(\d+) per-cpu=([\d,]+) ticks=(\d+) "
                  r"checksum=(\w+)", s)
    good = bool(m) and int(m.group(1)) == smp \
        and m.group(3) == m.group(4) == "20000" \
        and int(m.group(5)) == smp \
        and all(int(x) > 0 for x in m.group(6).split(",")) \
        and m.group(8) == "OK" and "F3 self-test: 7/7" in s
    print(f"group3-smp{smp}: {'PASS' if good else 'FAIL'} "
          f"{m.group(0) if m else 'no SMP line'}")
    ok = ok and good
sys.exit(0 if ok else 1)
PYEOF
