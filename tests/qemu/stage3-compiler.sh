#!/bin/sh
# tests/qemu/stage3-compiler.sh — Stage 3 of
# compiler-on-FerOS (docs/SELFBUILD.md): the Ferra-written
# compiler runs ON FerOS and compiles a real Ferra program
# on-device; the output runs on FerOS.
#
# Host side: the Rust compiler builds stage-1 of the
# Ferra-written compiler from ferra-src-clean/main.fer;
# stage-1 then builds /bin/ferra for --target feros-x86_64
# with --feros-heap 48 (the compiler needs more than the
# 16 MiB default heap; the FerOS loader caps the PT_NOTE
# request at 56 MiB). The compiler (5.8 MB) plus the gate
# program source go into a 53,280-sector FerFS volume
# (Stage 2) via mkferfs --extra.
#
# Guest side (minimal edition, recovery shell):
#   ferra --version
#   ferra build /home/stage3.fer --target feros-x86_64
#       --output /tmp/stage3-out     (timed)
#   /tmp/stage3-out                  (fib=55, file IO,
#       cwd=/, read_dir entries)
#   cat /tmp/stage3-out.txt
#   ferra build /home/wordfreq.fer --target feros-x86_64
#       --output /tmp/wordfreq-out   (stretch, timed)
#   /tmp/wordfreq-out /home/words.txt
#
# The compiler binary is $FERRA_BIN (Rust compiler), else
# the Ferra repo's release build, else its debug build —
# the first that knows the feros-x86_64 target, as in
# feros-target.sh. $FERRA_REPO overrides the repo path.
# Needs qemu-system-x86_64 + python3. Serial evidence
# lands in build/screenshots/stage3-serial.log.
set -e
cd "$(dirname "$0")/../.."

QEMU="${QEMU:-qemu-system-x86_64}"
for tool in "$QEMU" python3; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "SKIP: $tool not installed"
        exit 2
    fi
done

FERRA_REPO="${FERRA_REPO:-$HOME/workspace/work/ferra-lang}"
FERRA_BIN="${FERRA_BIN:-}"
if [ -z "$FERRA_BIN" ]; then
    for cand in "$FERRA_REPO/target/release/ferra" \
                "$FERRA_REPO/target/debug/ferra"; do
        if [ -x "$cand" ] && "$cand" --help 2>/dev/null | grep -q "feros-x86_64"; then
            FERRA_BIN="$cand"
            break
        fi
    done
fi
if [ -z "$FERRA_BIN" ] || [ ! -x "$FERRA_BIN" ]; then
    echo "SKIP: no Ferra compiler binary (set FERRA_BIN; build with cargo build in ferra-lang)"
    exit 2
fi
echo "rust compiler: $FERRA_BIN ($("$FERRA_BIN" --version))"

OUT=build/stage3
mkdir -p "$OUT" build/screenshots
PASS=0
ok() { PASS=$((PASS + 1)); echo "PASS $1"; }
fail() { echo "FAIL $1"; exit 1; }

echo "== stage3: build minimal edition =="
./scripts/build.sh minimal > "$OUT/build-minimal.log" 2>&1 || {
    tail -20 "$OUT/build-minimal.log"; fail "minimal edition builds"; }
ok "minimal edition builds"

echo "== stage3: stage-1 (Ferra-written compiler, Linux) =="
"$FERRA_BIN" build "$FERRA_REPO/ferra-src-clean/main.fer" \
    --output "$OUT/stage1" > "$OUT/stage1-build.log" 2>&1 || {
    cat "$OUT/stage1-build.log"; fail "stage-1 builds"; }
ok "stage-1 builds ($(wc -c < "$OUT/stage1") bytes)"

echo "== stage3: /bin/ferra for feros-x86_64 (heap 48 MiB) =="
"$OUT/stage1" build "$FERRA_REPO/ferra-src-clean/main.fer" \
    --target feros-x86_64 --feros-heap 48 \
    --output "$OUT/ferra" > "$OUT/ferra-feros-build.log" 2>&1 || {
    cat "$OUT/ferra-feros-build.log"; fail "ferra for FerOS builds"; }
ok "ferra for FerOS builds ($(wc -c < "$OUT/ferra") bytes)"

printf 'stage3 file contents\nsecond line 12345\n' > "$OUT/stage3.txt"
printf 'the quick brown fox\nthe lazy dog\nthe fox runs\n' > "$OUT/words.txt"
python3 tools/mkferfs.py --sectors 53280 \
    --packages shell,hello,sh \
    --builddir build/minimal \
    --edition-manifest build/minimal/edition-manifest.txt \
    --edition-decl editions/minimal.toml \
    --extra "/bin/ferra=$OUT/ferra:0:0:755" \
    --extra "/home/stage3.fer=tests/feros-target/stage3.fer:0:0:644" \
    --extra "/home/stage3.txt=$OUT/stage3.txt:0:0:644" \
    --extra "/home/wordfreq.fer=$FERRA_REPO/examples/wordfreq.fer:0:0:644" \
    --extra "/home/words.txt=$OUT/words.txt:0:0:644" \
    "$OUT/feros-stage3.img" build/minimal/hello.elf \
    > "$OUT/mkferfs.log" 2>&1 || { cat "$OUT/mkferfs.log"; fail "stage3 image assembled"; }
ok "stage3 image assembled (53280 sectors)"

cat > "$OUT/drive.py" <<'PYEOF'
import os, select, subprocess, sys, time
QEMU = os.environ.get("QEMU", "qemu-system-x86_64")
cmd = [QEMU, "-kernel", "build/minimal/feros-minimal.elf",
       "-serial", "stdio", "-display", "none", "-no-reboot",
       "-device", "isa-debug-exit,iobase=0xf4,iosize=0x04",
       "-m", "512M",
       # cache=unsafe: see stage2-largefile.sh — FerFS
       # sector writes fsync per sector with the default
       # cache on the workspace filesystem.
       "-drive", "file=build/stage3/feros-stage3.img,if=virtio,format=raw,cache=unsafe"]
p = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
buf = b""; pos = 0; results = []
def note(ok, name):
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name, flush=True)
def wait(needle, timeout=600):
    global buf, pos
    t0 = time.time()
    while time.time() - t0 < timeout:
        idx = buf.find(needle, pos)
        if idx >= 0:
            pos = idx + len(needle)
            return time.time() - t0
        if p.poll() is not None:
            return -1
        r, _, _ = select.select([p.stdout], [], [], 0.5)
        if r:
            chunk = os.read(p.stdout.fileno(), 65536)
            if not chunk:
                return -1
            buf += chunk
    return -1
def send(line):
    p.stdin.write(line + b"\n"); p.stdin.flush(); time.sleep(0.3)
try:
    note(wait(b"feros$ ", 300) >= 0, "minimal boots to recovery shell")
    send(b"ferra --version")
    note(wait(b"ferra 4.7.0", 300) >= 0, "ferra --version on FerOS")
    note(wait(b"feros$ ", 60) >= 0, "shell prompt after --version")
    t0 = time.time()
    send(b"ferra build /home/stage3.fer --target feros-x86_64 --output /tmp/stage3-out")
    dt = wait(b"built /tmp/stage3-out", 900)
    print(f"stage3 compile time: {time.time()-t0:.1f}s", flush=True)
    note(dt >= 0, "ferra compiles stage3.fer on FerOS")
    note(wait(b"feros$ ", 60) >= 0, "shell prompt after compile")
    send(b"/tmp/stage3-out")
    note(wait(b"fib=55", 120) >= 0, "stage3-out prints fib=55")
    note(wait(b"stage3 file contents", 60) >= 0, "stage3-out reads file line 1")
    note(wait(b"second line 12345", 60) >= 0, "stage3-out reads file line 2")
    note(wait(b"stage3: wrote /tmp/stage3-out.txt", 60) >= 0,
         "stage3-out writes copy via std::fs::write")
    note(wait(b"cwd=/", 60) >= 0, "current_dir is / on FerOS")
    note(wait(b"entry:stage3.fer", 60) >= 0, "read_dir lists stage3.fer")
    note(wait(b"feros$ ", 60) >= 0, "shell prompt after stage3-out")
    send(b"cat /tmp/stage3-out.txt")
    note(wait(b"stage3 file contents", 60) >= 0, "shell cat reads the written copy")
    note(wait(b"feros$ ", 60) >= 0, "shell prompt after cat")
    t0 = time.time()
    send(b"ferra build /home/wordfreq.fer --target feros-x86_64 --output /tmp/wordfreq-out")
    dt = wait(b"built /tmp/wordfreq-out", 900)
    print(f"wordfreq compile time: {time.time()-t0:.1f}s", flush=True)
    note(dt >= 0, "ferra compiles wordfreq.fer on FerOS (stretch)")
    note(wait(b"feros$ ", 60) >= 0, "shell prompt after wordfreq compile")
    send(b"/tmp/wordfreq-out /home/words.txt")
    note(wait(b"3 the", 120) >= 0, "wordfreq-out prints 3 the on FerOS")
    note(wait(b"feros$ ", 60) >= 0, "shell prompt after wordfreq-out")
    send(b"halt")
    note(wait(b"FerOS shell halted", 60) >= 0, "shell halt")
finally:
    if p.poll() is None:
        p.kill()
    with open("build/screenshots/stage3-serial.log", "wb") as f:
        f.write(buf)
print(f"stage3 boot: {sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
PYEOF
python3 "$OUT/drive.py" || fail "stage3 QEMU driver"
ok "stage3 QEMU gate (evidence build/screenshots/stage3-serial.log)"
echo "stage3-compiler gate: $PASS passed"
