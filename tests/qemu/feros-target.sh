#!/bin/sh
# tests/qemu/feros-target.sh — Stage 1 of compiler-on-FerOS
# (docs/SELFBUILD.md): hosted Ferra programs compiled on the
# Linux host with `ferra build --target feros-x86_64` run as
# FerOS user programs.
#
# Gate programs (tests/feros-target/): hello (println!), fib
# (fib(10) = 55), cat (args[1] + std::fs::read_to_string,
# prints the file, writes a copy with std::fs::write). They
# are installed into a minimal-edition image with
# mkferfs --extra and run from the recovery shell under QEMU.
# Serial evidence lands in build/screenshots/stage1-serial.log.
#
# The compiler binary is $FERRA_BIN, else the Ferra repo's
# release build, else its debug build
# (~/workspace/work/ferra-lang/target/{release,debug}/ferra).
# Needs qemu-system-x86_64 + python3.
set -e
cd "$(dirname "$0")/../.."

QEMU="${QEMU:-qemu-system-x86_64}"
for tool in "$QEMU" python3; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "SKIP: $tool not installed"
        exit 2
    fi
done

FERRA_BIN="${FERRA_BIN:-}"
if [ -z "$FERRA_BIN" ]; then
    # First candidate that actually knows the target (a stale
    # release binary from before Stage 1 must not win).
    for cand in "$HOME/workspace/work/ferra-lang/target/release/ferra" \
                "$HOME/workspace/work/ferra-lang/target/debug/ferra"; do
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
echo "compiler: $FERRA_BIN ($("$FERRA_BIN" --version))"

OUT=build/stage1
mkdir -p "$OUT" build/screenshots

echo "== stage1: build minimal edition =="
./scripts/build.sh minimal > "$OUT/build-minimal.log" 2>&1 || {
    tail -20 "$OUT/build-minimal.log"; echo "FAIL minimal edition builds"; exit 1; }
echo "PASS minimal edition builds"

echo "== stage1: compile gate programs for feros-x86_64 =="
for p in hello fib cat; do
    "$FERRA_BIN" build "tests/feros-target/$p.fer" \
        --target feros-x86_64 --output "$OUT/stage1-$p"
    echo "PASS stage1-$p compiles ($(wc -c < "$OUT/stage1-$p") bytes)"
done
printf 'stage1 file contents\nsecond line 12345\n' > "$OUT/stage1.txt"

python3 tools/mkferfs.py --packages shell,hello,sh \
    --builddir build/minimal \
    --edition-manifest build/minimal/edition-manifest.txt \
    --edition-decl editions/minimal.toml \
    --extra "/bin/stage1-hello=$OUT/stage1-hello:0:0:755" \
    --extra "/bin/stage1-fib=$OUT/stage1-fib:0:0:755" \
    --extra "/bin/stage1-cat=$OUT/stage1-cat:0:0:755" \
    --extra "/home/stage1.txt=$OUT/stage1.txt:0:0:644" \
    "$OUT/feros-stage1.img" build/minimal/hello.elf
echo "PASS stage1 image assembled"

cat > "$OUT/drive.py" <<'PYEOF'
import os, select, subprocess, sys, time
QEMU = os.environ.get("QEMU", "qemu-system-x86_64")
cmd = [QEMU, "-kernel", "build/minimal/feros-minimal.elf",
       "-serial", "stdio", "-display", "none", "-no-reboot",
       "-device", "isa-debug-exit,iobase=0xf4,iosize=0x04",
       "-m", "512M",
       "-drive", "file=build/stage1/feros-stage1.img,if=virtio,format=raw"]
p = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
buf = b""; pos = 0; results = []
def note(ok, name):
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name, flush=True)
def wait(needle, timeout=180):
    global buf, pos
    t0 = time.time()
    while time.time() - t0 < timeout:
        idx = buf.find(needle, pos)
        if idx >= 0:
            pos = idx + len(needle)
            return True
        if p.poll() is not None:
            return False
        r, _, _ = select.select([p.stdout], [], [], 0.5)
        if r:
            chunk = os.read(p.stdout.fileno(), 65536)
            if not chunk:
                return False
            buf += chunk
    return False
def send(line):
    p.stdin.write(line + b"\n"); p.stdin.flush(); time.sleep(0.3)
try:
    note(wait(b"feros$ "), "minimal boots to recovery shell")
    send(b"stage1-hello")
    note(wait(b"hello, ferra", 60), "stage1-hello prints hello, ferra")
    send(b"stage1-fib")
    note(wait(b"\n55", 60), "stage1-fib prints 55")
    send(b"stage1-cat /home/stage1.txt")
    note(wait(b"stage1 file contents", 60), "stage1-cat prints file line 1")
    note(wait(b"second line 12345", 60), "stage1-cat prints file line 2")
    note(wait(b"stage1-cat: wrote /tmp/stage1-out.txt", 60),
         "stage1-cat writes copy via std::fs::write")
    send(b"cat /tmp/stage1-out.txt")
    note(wait(b"stage1 file contents", 60), "shell cat reads the written copy")
    send(b"halt")
    note(wait(b"FerOS shell halted", 60), "shell halt")
finally:
    if p.poll() is None:
        p.kill()
    with open("build/screenshots/stage1-serial.log", "wb") as f:
        f.write(buf)
print(f"feros-target boot: {sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
PYEOF
python3 "$OUT/drive.py"
echo "feros-target gate: passed (evidence build/screenshots/stage1-serial.log)"
