#!/bin/sh
# tests/qemu/stage5-big-heap.sh — Stage 5 of compiler-on-FerOS
# (docs/SELFBUILD.md): the demand-paged big heap. A PT_NOTE
# heap request above 56 MiB places the heap at 64 GiB and the
# kernel demand-maps it in 4 MiB chunks on page faults
# (deferred to main, like exec), so a program can use up to
# 1536 MiB of heap instead of the 56 MiB contiguous cap.
#
# Host side: minimal edition; the Rust compiler builds
# /bin/ferra for feros-x86_64 with --feros-heap 1536 and the
# big-heap probe with --feros-heap 1024; the Ferra-written
# compiler sources (ferra-src-clean/*.fer, test drivers
# excluded) go into a 53,280-sector FerFS volume as
# /home/src/*.fer via mkferfs --extra.
#
# Guest side (minimal edition, recovery shell, 3 GiB RAM):
#   probe                          (320 MiB dense heap touch)
#   ferra --version
#   ferra check /home/src/main.fer (compiler self-check:
#       parsing/typechecking/borrowchecking its own sources
#       needs ~0.8 GiB heap, ~14x the old cap; timed)
#
# The compiler binary is $FERRA_BIN, else the Ferra repo's
# debug build, else its release build — it must know
# --feros-heap values above 56 (Stage 5), or the /bin/ferra
# build below fails with the old 1..56 error. $FERRA_REPO
# overrides the repo path. Needs qemu-system-x86_64 +
# python3. Serial evidence lands in
# build/screenshots/stage5-serial.log. The self-check under
# QEMU TCG is slow (tens of minutes on a loaded host); the
# driver timeout is 2100 s for that step.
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
    for cand in "$FERRA_REPO/target/debug/ferra" \
                "$FERRA_REPO/target/release/ferra"; do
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

OUT=build/stage5
mkdir -p "$OUT" build/screenshots
PASS=0
ok() { PASS=$((PASS + 1)); echo "PASS $1"; }
fail() { echo "FAIL $1"; exit 1; }

echo "== stage5: build minimal edition =="
./scripts/build.sh minimal > "$OUT/build-minimal.log" 2>&1 || {
    tail -20 "$OUT/build-minimal.log"; fail "minimal edition builds"; }
ok "minimal edition builds"

echo "== stage5: /bin/ferra for feros-x86_64 (big heap 1536 MiB) =="
"$FERRA_BIN" build "$FERRA_REPO/ferra-src-clean/main.fer" \
    --target feros-x86_64 --feros-heap 1536 \
    --output "$OUT/ferra" > "$OUT/ferra-feros-build.log" 2>&1 || {
    cat "$OUT/ferra-feros-build.log"
    fail "ferra for FerOS builds (needs Stage 5 --feros-heap > 56)"; }
ok "ferra for FerOS builds ($(wc -c < "$OUT/ferra") bytes)"

echo "== stage5: big-heap probe (heap 1024 MiB) =="
"$FERRA_BIN" build tests/feros-target/big-heap-probe.fer \
    --target feros-x86_64 --feros-heap 1024 \
    --output "$OUT/probe" > "$OUT/probe-build.log" 2>&1 || {
    cat "$OUT/probe-build.log"; fail "probe builds"; }
ok "probe builds ($(wc -c < "$OUT/probe") bytes)"

python3 - "$FERRA_REPO" "$OUT" <<'PYEOF' || fail "stage5 image assembled"
import glob, os, subprocess, sys
repo, out = sys.argv[1], sys.argv[2]
extras = []
for f in sorted(glob.glob(os.path.join(repo, "ferra-src-clean", "*.fer"))):
    if os.path.basename(f).startswith("test_"):
        continue
    extras += ["--extra", "/home/src/%s=%s:0:0:644" % (os.path.basename(f), f)]
cmd = ["python3", "tools/mkferfs.py", "--sectors", "53280",
       "--packages", "shell,hello,sh",
       "--builddir", "build/minimal",
       "--edition-manifest", "build/minimal/edition-manifest.txt",
       "--edition-decl", "editions/minimal.toml",
       "--extra", "/bin/ferra=%s/ferra:0:0:755" % out,
       "--extra", "/bin/probe=%s/probe:0:0:755" % out] + extras + \
      ["%s/feros-stage5.img" % out, "build/minimal/hello.elf"]
r = subprocess.run(cmd, capture_output=True, text=True)
print(r.stdout, r.stderr)
print("compiler source files:", len(extras) // 2)
sys.exit(r.returncode)
PYEOF
ok "stage5 image assembled (53280 sectors)"

cat > "$OUT/drive.py" <<'PYEOF'
import os, select, subprocess, sys, time
QEMU = os.environ.get("QEMU", "qemu-system-x86_64")
cmd = [QEMU, "-kernel", "build/minimal/feros-minimal.elf",
       "-serial", "stdio", "-display", "none", "-no-reboot",
       "-device", "isa-debug-exit,iobase=0xf4,iosize=0x04",
       "-m", "3072M",
       "-drive", "file=build/stage5/feros-stage5.img,if=virtio,format=raw,cache=unsafe"]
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
    note(wait(b"feros$ ", 600) >= 0, "minimal boots to recovery shell")
    t0 = time.time()
    send(b"probe")
    note(wait(b"probe len=41943040 pagesum=573440", 900) >= 0,
         "probe touches 320 MiB big heap")
    print(f"probe time: {time.time()-t0:.1f}s", flush=True)
    note(wait(b"feros$ ", 120) >= 0, "shell prompt after probe")
    send(b"ferra --version")
    note(wait(b"ferra 4.", 300) >= 0, "ferra --version on FerOS")
    note(wait(b"feros$ ", 120) >= 0, "shell prompt after --version")
    t0 = time.time()
    send(b"ferra check /home/src/main.fer")
    dt = wait(b"typechecked ok, borrowchecked ok", 2100)
    print(f"compiler self-check time: {time.time()-t0:.1f}s", flush=True)
    note(dt >= 0, "ferra checks its own sources on FerOS (big heap)")
    note(wait(b"feros$ ", 300) >= 0, "shell prompt after self-check")
    send(b"halt")
    note(wait(b"FerOS shell halted", 120) >= 0, "shell halt")
finally:
    if p.poll() is None:
        p.kill()
    with open("build/screenshots/stage5-serial.log", "wb") as f:
        f.write(buf)
print(f"stage5 boot: {sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
PYEOF
python3 "$OUT/drive.py" || fail "stage5 QEMU driver"
ok "stage5 QEMU gate (evidence build/screenshots/stage5-serial.log)"
echo "stage5-big-heap gate: $PASS passed"
