#!/bin/sh
# tests/qemu/stage2-largefile.sh — Stage 2 FerFS large-file gate
# (compiler-on-FerOS, docs/SELFBUILD.md).
#
# Proves, on the minimal edition kernel:
#   boot 1 (53280-sector volume, 8 MiB file embedded by
#     mkferfs --sectors --extra): guest checks the embedded
#     file byte-for-byte, writes an 8 MiB file on FerOS, reads
#     it back and checks it (pattern + FNV-1a32 both times);
#   host: both files extracted from the image match the
#     pattern, superblock/bitmap geometry is exact, and the
#     bitmap used-set equals the reachable block set;
#   boot 2 (same image, reboot): both files still check —
#     persistence, and no "root disk formatted" line;
#   boot 3 (53280-sector volume, 16 MiB file embedded by
#     mkferfs): guest checks it; host extracts it;
#   boot 4 (fresh 53280-sector volume): guest writes a 16 MiB
#     file on FerOS and checks it; host extracts it.
# 16 MiB is the Stage 2 requirement (format max 33,427,968
# bytes, volume max 27,279,360 bytes); the old cap was
# 1,176,064 bytes on an 8 MiB volume.
#
# Needs qemu-system-x86_64 + python3 and the minimal edition
# built first (./scripts/build.sh minimal). Serial evidence
# lands in build/screenshots/stage2-*.log; artifacts in
# build/stage2/. Writing 16 MiB under QEMU TCG takes ~1-2 min.
set -e
cd "$(dirname "$0")/../.."

QEMU="${QEMU:-qemu-system-x86_64}"
FERRA="${FERRA:-$HOME/workspace/work/ferra-lang/release/ferra-4.5.0-linux-x86_64}"
for tool in "$QEMU" python3 as ld strip; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "SKIP: $tool not installed"
        exit 2
    fi
done
if [ ! -f build/minimal/feros-minimal.elf ]; then
    echo "SKIP: build/minimal/feros-minimal.elf missing — run ./scripts/build.sh minimal"
    exit 2
fi

OUT=build/stage2
SHOTS=build/screenshots
mkdir -p "$OUT" "$SHOTS"
PASS=0
ok() { PASS=$((PASS + 1)); echo "PASS $1"; }
fail() { echo "FAIL $1"; exit 1; }

echo "== stage2: build guest bigfile program =="
"$FERRA" build tests/bigfile/bigfile.fer \
    --target freestanding-x86_64 --emit-asm \
    --output "$OUT/bigfile" > "$OUT/bigfile-build.log" 2>&1 \
    || { cat "$OUT/bigfile-build.log"; fail "bigfile builds"; }
as "$OUT/bigfile.s" -o "$OUT/bigfile.o"
ld -T tests/bigfile/bigfile-gnu.ld "$OUT/bigfile.o" \
    -o "$OUT/bigfile.elf" 2>/dev/null
strip "$OUT/bigfile.elf"
ok "bigfile guest program builds"

echo "== stage2: host pattern files + images =="
python3 tests/host/ferfs-large.py gen "$OUT/big8.bin" 8388608
python3 tests/host/ferfs-large.py gen "$OUT/big16.bin" 16777216
FNV8=$(python3 tests/host/ferfs-large.py fnv 8388608)
FNV16=$(python3 tests/host/ferfs-large.py fnv 16777216)
echo "expected fnv8=$FNV8 fnv16=$FNV16"
python3 tools/mkferfs.py --sectors 53280 --packages hello,sh \
    --builddir build/minimal \
    --extra "/home/embedded.bin=$OUT/big8.bin" \
    --extra "/bin/bigfile=$OUT/bigfile.elf" \
    "$OUT/large8.img" build/minimal/hello.elf > "$OUT/mkferfs8.log"
cat "$OUT/mkferfs8.log"
python3 tests/host/ferfs-large.py check-image \
    "$OUT/large8.img" /home/embedded.bin 8388608
ok "mkferfs embeds 8 MiB file in 53280-sector volume (host-verified)"
python3 tools/mkferfs.py --sectors 53280 --packages hello,sh \
    --builddir build/minimal \
    --extra "/home/embedded16.bin=$OUT/big16.bin" \
    --extra "/bin/bigfile=$OUT/bigfile.elf" \
    "$OUT/large16.img" build/minimal/hello.elf > "$OUT/mkferfs16.log"
cat "$OUT/mkferfs16.log"
python3 tests/host/ferfs-large.py check-image \
    "$OUT/large16.img" /home/embedded16.bin 16777216
ok "mkferfs embeds 16 MiB file in 53280-sector volume (host-verified)"
python3 tools/mkferfs.py --sectors 53280 --packages hello,sh \
    --builddir build/minimal \
    --extra "/bin/bigfile=$OUT/bigfile.elf" \
    "$OUT/fresh16.img" build/minimal/hello.elf > "$OUT/mkferfs-fresh.log"
cat "$OUT/mkferfs-fresh.log"
ok "fresh 53280-sector volume built"

# Expect-driver: boot <image>, run each command argument at the
# shell prompt, wait for the prompt after each, then halt.
# Transcript to build/screenshots/stage2-<name>.log. The shell
# prompt can reappear in the command echo, so each command is
# followed by waiting for its BIGFILE line first (the driver
# waits for the prompt only after a result line or 2 s idle).
cat > "$OUT/drive.py" <<'PYEOF'
import os, select, subprocess, sys, time
name, img, cmds = sys.argv[1], sys.argv[2], sys.argv[3:]
QEMU = os.environ.get("QEMU", "qemu-system-x86_64")
cmd = [QEMU, "-kernel", "build/minimal/feros-minimal.elf",
       "-serial", "stdio", "-display", "none", "-no-reboot",
       "-device", "isa-debug-exit,iobase=0xf4,iosize=0x04",
       "-m", "512M",
       # cache=unsafe: FerFS writes bitmap + container + data
       # sector per 512-byte block; with the default cache the
       # host fsyncs per sector write on the workspace
       # filesystem and an 8 MiB write takes >15 min (measured
       # 6.1 MiB in 900 s) instead of ~30 s. Unsafe only skips
       # host-crash durability, which this gate does not test;
       # guest persistence across reboot still goes through
       # the image file.
       "-drive", f"file={img},if=virtio,format=raw,cache=unsafe",
       "-netdev", "user,id=n0",
       "-device", "virtio-net-pci,netdev=n0,mac=52:54:00:12:34:56"]
p = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
buf = b""; pos = 0
def wait(needle, timeout=900):
    global buf, pos
    t0 = time.time()
    while time.time() - t0 < timeout:
        idx = buf.find(needle, pos)
        if idx >= 0:
            pos = idx + len(needle)
            print(f"  [{time.time()-t0:.1f}s] {needle.decode().strip()}",
                  flush=True)
            return True
        if p.poll() is not None:
            return False
        r, _, _ = select.select([p.stdout], [], [], 0.5)
        if r:
            chunk = os.read(p.stdout.fileno(), 65536)
            if not chunk:
                return False
            buf += chunk
    print(f"  TIMEOUT waiting for {needle!r}", flush=True)
    return False
ok = wait(b"feros$ ", 300)
for c in cmds:
    if not ok:
        break
    print(f"  send: {c}", flush=True)
    p.stdin.write(c.encode() + b"\n"); p.stdin.flush()
    ok = wait(b"BIGFILE", 900) and wait(b"feros$ ", 300)
if p.poll() is None:
    p.stdin.write(b"halt\n"); p.stdin.flush()
    wait(b"FerOS shell halted", 60)
    if p.poll() is None:
        p.kill()
p.wait()
with open(f"build/screenshots/stage2-{name}.log", "wb") as f:
    f.write(buf)
sys.exit(0 if ok else 1)
PYEOF

echo "== stage2 boot 1: check embedded 8 MiB, write + check 8 MiB =="
python3 "$OUT/drive.py" boot1 "$OUT/large8.img" \
    "bigfile check /home/embedded.bin 8388608" \
    "bigfile write /home/written.bin 8388608" \
    "bigfile check /home/written.bin 8388608" \
    || fail "boot1 driver"
grep -q "BIGFILE CHECK OK bytes=8388608 fnv=$FNV8" \
    "$SHOTS/stage2-boot1.log" || fail "embedded 8 MiB check fnv"
ok "guest checks mkferfs-embedded 8 MiB file (fnv=$FNV8)"
grep -q "BIGFILE WRITE OK bytes=8388608 fnv=$FNV8" \
    "$SHOTS/stage2-boot1.log" || fail "written 8 MiB write fnv"
grep -q "BIGFILE CHECK OK bytes=8388608 fnv=$FNV8" \
    "$SHOTS/stage2-boot1.log" || fail "written 8 MiB check fnv"
ok "guest writes + reads back 8 MiB file (fnv=$FNV8)"
grep -q "blk capacity=53280 sectors" "$SHOTS/stage2-boot1.log" \
    || fail "volume capacity 53280"
grep -q "F5 self-test: 12/12 passed" "$SHOTS/stage2-boot1.log" \
    || fail "F5 self-test on large volume"
ok "large volume mounts, F5 self-test 12/12"
python3 tests/host/ferfs-large.py check-image \
    "$OUT/large8.img" /home/written.bin 8388608
python3 tests/host/ferfs-large.py check-image \
    "$OUT/large8.img" /home/embedded.bin 8388608
ok "host extracts guest-written 8 MiB file, bitmap exact"

echo "== stage2 boot 2: persistence across reboot =="
python3 "$OUT/drive.py" boot2 "$OUT/large8.img" \
    "bigfile check /home/embedded.bin 8388608" \
    "bigfile check /home/written.bin 8388608" \
    || fail "boot2 driver"
if grep -q "root disk formatted" "$SHOTS/stage2-boot2.log"; then
    fail "large volume was reformatted on reboot"
fi
grep -q "PERSIST OK" "$SHOTS/stage2-boot2.log" \
    || fail "persist marker on reboot"
n=$(grep -c "BIGFILE CHECK OK bytes=8388608 fnv=$FNV8" \
    "$SHOTS/stage2-boot2.log")
[ "$n" -eq 2 ] || fail "both 8 MiB files check after reboot (n=$n)"
ok "8 MiB files persist across reboot (fnv=$FNV8)"

echo "== stage2 boot 3: check embedded 16 MiB =="
python3 "$OUT/drive.py" boot3 "$OUT/large16.img" \
    "bigfile check /home/embedded16.bin 16777216" \
    || fail "boot3 driver"
grep -q "BIGFILE CHECK OK bytes=16777216 fnv=$FNV16" \
    "$SHOTS/stage2-boot3.log" || fail "embedded 16 MiB check fnv"
ok "guest checks mkferfs-embedded 16 MiB file (fnv=$FNV16)"
python3 tests/host/ferfs-large.py check-image \
    "$OUT/large16.img" /home/embedded16.bin 16777216
ok "host extracts embedded 16 MiB file, bitmap exact"

echo "== stage2 boot 4: write + check 16 MiB on FerOS =="
python3 "$OUT/drive.py" boot4 "$OUT/fresh16.img" \
    "bigfile write /home/written16.bin 16777216" \
    "bigfile check /home/written16.bin 16777216" \
    || fail "boot4 driver"
grep -q "BIGFILE WRITE OK bytes=16777216 fnv=$FNV16" \
    "$SHOTS/stage2-boot4.log" || fail "written 16 MiB write fnv"
grep -q "BIGFILE CHECK OK bytes=16777216 fnv=$FNV16" \
    "$SHOTS/stage2-boot4.log" || fail "written 16 MiB check fnv"
ok "guest writes + reads back 16 MiB file (fnv=$FNV16)"
python3 tests/host/ferfs-large.py check-image \
    "$OUT/fresh16.img" /home/written16.bin 16777216
ok "host extracts guest-written 16 MiB file, bitmap exact"

echo "stage2-largefile gate: $PASS checks passed"
