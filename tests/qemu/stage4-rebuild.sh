#!/bin/sh
# tests/qemu/stage4-rebuild.sh — Stage 4 (stretch) of
# compiler-on-FerOS (docs/SELFBUILD.md): a real FerOS user
# package is rebuilt ON FerOS from its shipped source, the
# output replaces the installed /bin program, and mkimage
# (raised to the Stage 2 FerFS limits) assembles a large
# volume embedding a multi-MB package; that self-built
# image then boots with the on-device-rebuilt program in it.
#
# The package is /bin/top (user/top/top.fer, the generated
# single file = tools/prelude.fer + src/top.body.fer, exactly
# what scripts/build.sh compiles). Its prelude issues every
# syscall as asm!("int 128...") (SYS_STATS included — there is
# no stdlib equivalent), which the direct emitter rejected
# until `int imm8` joined the asm! whitelist in both
# compilers (Ferra docs/design/V3.1.md §5.5); the source is
# shipped and compiled unchanged. The prelude also defines
# `read_line`, which made the Ferra-written compiler inject
# the std::io buffered prelude (its trigger scanned interned
# strings; the Rust trigger is AST-based) — the trigger now
# mirrors Rust, so top.fer checks as 127 items in both
# compilers. Building it on-device then overflowed the
# 256 KiB FerOS program stack in codegen recursion,
# corrupting the allocator state below the stack and dying
# with a spurious "out of memory"; the FerOS stack
# reservation is now 2 MiB in both compilers.
#
# Host side: minimal edition; stage-1 of the Ferra-written
# compiler; /bin/ferra for feros-x86_64 (--feros-heap 48);
# host-built /bin/top and /bin/mkimage the shipped way
# (freestanding --emit-asm + as/ld + strip, pinned compiler
# when present). The 53,280-sector image also carries
# /home/top.fer and the compiler binary a second time as
# /bin/burn: no shipped package exceeds the old mkimage
# 1,176,064-byte cap, so the compiler (5.8 MB) under a
# registry name is the multi-MB package mkimage must embed.
#
# Guest side (minimal edition, recovery shell):
#   top --once                      (host-built baseline)
#   ferra build /home/top.fer --target feros-x86_64
#       --output /home/top-new       (timed, on-device)
#   /home/top-new --once             (same behaviour)
#   rm /bin/top; mv /home/top-new /bin/top; top --once
#       (/home, not /tmp: mv is rename-only and /tmp is a
#        separate 256 KiB ramdisk mount)
#   mkimage build /etc/edition.toml /home/self.img
#       --packages shell,hello,sh,top,mkimage,burn
#       --sectors 20000             (timed; > legacy volume,
#                                    bitmap extension, the
#                                    5.8 MB package inside;
#                                    /home, not /tmp — /tmp is
#                                    a 256 KiB ramdisk)
# Host then extracts /home/self.img, verifies its geometry,
# bitmap and embedded bytes, and boots it: hello +
# top --once (the on-device-rebuilt top) inside the
# self-built large image.
#
# Compiler binary selection as in stage3-compiler.sh.
# Needs qemu-system-x86_64 + python3 + as/ld/strip. Serial
# evidence: build/screenshots/stage4-serial.log and
# stage4-inner-serial.log.
set -e
cd "$(dirname "$0")/../.."

QEMU="${QEMU:-qemu-system-x86_64}"
for tool in "$QEMU" python3 as ld strip; do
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
# Shipped-package compiler (scripts/build.sh pin) when present.
PKG_FERRA="${PKG_FERRA:-$FERRA_REPO/release/ferra-4.5.0-linux-x86_64}"
if [ ! -x "$PKG_FERRA" ]; then
    PKG_FERRA="$FERRA_BIN"
fi
echo "package compiler: $PKG_FERRA ($("$PKG_FERRA" --version))"

OUT=build/stage4
mkdir -p "$OUT" build/screenshots
PASS=0
ok() { PASS=$((PASS + 1)); echo "PASS $1"; }
fail() { echo "FAIL $1"; exit 1; }

echo "== stage4: build minimal edition =="
./scripts/build.sh minimal > "$OUT/build-minimal.log" 2>&1 || {
    tail -20 "$OUT/build-minimal.log"; fail "minimal edition builds"; }
ok "minimal edition builds"

echo "== stage4: stage-1 (Ferra-written compiler, Linux) =="
"$FERRA_BIN" build "$FERRA_REPO/ferra-src-clean/main.fer" \
    --output "$OUT/stage1" > "$OUT/stage1-build.log" 2>&1 || {
    cat "$OUT/stage1-build.log"; fail "stage-1 builds"; }
ok "stage-1 builds ($(wc -c < "$OUT/stage1") bytes)"

echo "== stage4: /bin/ferra for feros-x86_64 (heap 48 MiB) =="
"$OUT/stage1" build "$FERRA_REPO/ferra-src-clean/main.fer" \
    --target feros-x86_64 --feros-heap 48 \
    --output "$OUT/ferra" > "$OUT/ferra-feros-build.log" 2>&1 || {
    cat "$OUT/ferra-feros-build.log"; fail "ferra for FerOS builds"; }
ok "ferra for FerOS builds ($(wc -c < "$OUT/ferra") bytes)"

echo "== stage4: host-built /bin/top + /bin/mkimage (shipped way) =="
for pkg in top mkimage; do
    "$PKG_FERRA" build "user/$pkg/$pkg.fer" \
        --target freestanding-x86_64 --emit-asm \
        --output "$OUT/$pkg-host" > "$OUT/$pkg-host-build.log" 2>&1 || {
        cat "$OUT/$pkg-host-build.log"; fail "host $pkg builds"; }
    as "$OUT/$pkg-host.s" -o "$OUT/$pkg-host.o"
    ld -T "user/$pkg/$pkg-gnu.ld" "$OUT/$pkg-host.o" \
        -o "$OUT/$pkg.elf" 2>/dev/null
    strip "$OUT/$pkg.elf"
    ok "host $pkg.elf builds ($(wc -c < "$OUT/$pkg.elf") bytes)"
done

python3 tools/mkferfs.py --sectors 53280 \
    --packages shell,hello,sh \
    --builddir build/minimal \
    --edition-manifest build/minimal/edition-manifest.txt \
    --edition-decl editions/minimal.toml \
    --extra "/bin/ferra=$OUT/ferra:0:0:755" \
    --extra "/bin/top=$OUT/top.elf:0:0:755" \
    --extra "/bin/mkimage=$OUT/mkimage.elf:0:0:755" \
    --extra "/bin/burn=$OUT/ferra:0:0:755" \
    --extra "/home/top.fer=user/top/top.fer:0:0:644" \
    "$OUT/feros-stage4.img" build/minimal/hello.elf \
    > "$OUT/mkferfs.log" 2>&1 || { cat "$OUT/mkferfs.log"; fail "stage4 image assembled"; }
ok "stage4 image assembled (53280 sectors, top.fer $(wc -c < user/top/top.fer) bytes)"

cat > "$OUT/drive.py" <<'PYEOF'
import os, select, subprocess, sys, time
QEMU = os.environ.get("QEMU", "qemu-system-x86_64")
def boot(img, logname, steps):
    cmd = [QEMU, "-kernel", "build/minimal/feros-minimal.elf",
           "-serial", "stdio", "-display", "none", "-no-reboot",
           "-device", "isa-debug-exit,iobase=0xf4,iosize=0x04",
           "-m", "512M",
           # cache=unsafe: see stage3-compiler.sh.
           "-drive", f"file={img},if=virtio,format=raw,cache=unsafe"]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    buf = b""; pos = 0; results = []
    def note(ok, name):
        results.append(ok)
        print(("PASS " if ok else "FAIL ") + name, flush=True)
    def wait(needle, timeout=900):
        nonlocal buf, pos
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
        for step in steps:
            kind = step[0]
            if kind == "wait":
                note(wait(step[1], step[3]) >= 0, step[2])
            elif kind == "send":
                send(step[1])
            elif kind == "timed":
                # (timed, command, needle, name, timeout)
                t0 = time.time()
                send(step[1])
                dt = wait(step[2], step[4])
                print(f"{step[3]} time: {time.time()-t0:.1f}s", flush=True)
                note(dt >= 0, step[3])
    finally:
        if p.poll() is None:
            p.kill()
        with open(logname, "wb") as f:
            f.write(buf)
    print(f"{logname}: {sum(results)}/{len(results)} passed")
    return all(results)

top_checks = lambda tag: [
    ("wait", b"FerOS top - uptime", f"{tag}: top header", 120),
    ("wait", b"COMMAND", f"{tag}: top column header", 60),
    ("wait", b"kernel", f"{tag}: top kernel row", 60),
    ("wait", b"feros$ ", f"{tag}: shell prompt after top", 60),
]
ok1 = boot("build/stage4/feros-stage4.img",
           "build/screenshots/stage4-serial.log", [
    ("wait", b"feros$ ", "minimal boots to recovery shell", 300),
    ("send", b"top --once"),
    *top_checks("host-built /bin/top"),
    ("send", b"ferra --version"),
    ("wait", b"ferra 4.7.0", "ferra --version on FerOS", 300),
    ("wait", b"feros$ ", "shell prompt after --version", 60),
    ("timed", b"ferra build /home/top.fer --target feros-x86_64 --output /home/top-new",
     b"built /home/top-new", "ferra rebuilds top.fer on FerOS", 900),
    ("wait", b"feros$ ", "shell prompt after rebuild", 60),
    ("send", b"/home/top-new --once"),
    *top_checks("on-device-rebuilt top"),
    # Install via /bin/sh: the recovery shell has no rm/mv
    # builtins ("rm: not found"); /bin/sh does.
    ("send", b"sh"),
    ("wait", b"feros# ", "/bin/sh prompt for install", 60),
    ("send", b"rm /bin/top"),
    ("wait", b"feros# ", "sh prompt after rm /bin/top", 60),
    ("send", b"mv /home/top-new /bin/top"),
    ("wait", b"feros# ", "sh prompt after install mv", 60),
    ("send", b"exit"),
    ("wait", b"feros$ ", "recovery shell prompt after sh exit", 60),
    ("send", b"top --once"),
    *top_checks("installed /bin/top (rebuilt)"),
    ("timed", b"mkimage build /etc/edition.toml /home/self.img --packages shell,hello,sh,top,mkimage,burn --sectors 20000",
     b"MKIMAGE OK", "mkimage builds 20000-sector image with 5.8 MB package", 900),
    ("wait", b"sectors=20000", "mkimage reports 20000 sectors", 60),
    ("wait", b"feros$ ", "shell prompt after mkimage", 60),
    ("send", b"halt"),
    ("wait", b"FerOS shell halted", "shell halt", 60),
])
sys.exit(0 if ok1 else 1)
PYEOF
python3 "$OUT/drive.py" || fail "stage4 QEMU driver (boot 1)"
ok "stage4 QEMU boot 1 (evidence build/screenshots/stage4-serial.log)"

echo "== stage4: host verifies self-built inner image =="
python3 - "$OUT" <<'PYEOF' || fail "inner image host verification"
import importlib.util, sys
out = sys.argv[1]
spec = importlib.util.spec_from_file_location(
    "ferfs_large", "tests/host/ferfs-large.py")
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
outer = mod.Image(f"{out}/feros-stage4.img")
inner_bytes = outer.extract(outer.lookup("/home/self.img"))
assert len(inner_bytes) == 20000 * 512, len(inner_bytes)
open(f"{out}/self.img", "wb").write(inner_bytes)
inner = mod.Image(f"{out}/self.img")  # geometry asserts inside
assert inner.total == 20000, inner.total
assert inner.bitmap_sectors == 5, inner.bitmap_sectors
used = inner.check_bitmap()
ferra = open(f"{out}/ferra", "rb").read()
burn = inner.extract(inner.lookup("/bin/burn"))
assert burn == ferra, "embedded 5.8 MB package bytes differ"
rebuilt_top = outer.extract(outer.lookup("/bin/top"))
inner_top = inner.extract(inner.lookup("/bin/top"))
assert inner_top == rebuilt_top, "inner /bin/top is not the rebuilt top"
host_top = open(f"{out}/top.elf", "rb").read()
assert rebuilt_top != host_top, "rebuilt top equals host top (suspicious)"
print(f"inner image: total={inner.total} bitmap_sectors="
      f"{inner.bitmap_sectors} used_blocks={used} "
      f"burn={len(burn)} bytes rebuilt_top={len(rebuilt_top)} bytes "
      f"host_top={len(host_top)} bytes")
PYEOF
ok "inner image geometry/bitmap/embedded bytes verified on host"

cat > "$OUT/drive-inner.py" <<'PYEOF'
import os, select, subprocess, sys, time
QEMU = os.environ.get("QEMU", "qemu-system-x86_64")
cmd = [QEMU, "-kernel", "build/minimal/feros-minimal.elf",
       "-serial", "stdio", "-display", "none", "-no-reboot",
       "-device", "isa-debug-exit,iobase=0xf4,iosize=0x04",
       "-m", "512M",
       "-drive", "file=build/stage4/self.img,if=virtio,format=raw,cache=unsafe"]
p = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
buf = b""; pos = 0; results = []
def note(ok, name):
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name, flush=True)
def wait(needle, timeout=300):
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
    note(wait(b"feros$ "), "self-built 20000-sector image boots to shell")
    send(b"hello")
    note(wait(b"HELLO FROM DISK", 120), "hello runs in self-built image")
    note(wait(b"feros$ ", 60), "shell prompt after hello")
    send(b"top --once")
    note(wait(b"FerOS top - uptime", 120),
         "on-device-rebuilt top runs in self-built image")
    note(wait(b"COMMAND", 60), "rebuilt top column header in inner image")
    note(wait(b"feros$ ", 60), "shell prompt after inner top")
    send(b"halt")
    note(wait(b"FerOS shell halted", 60), "shell halt (inner)")
finally:
    if p.poll() is None:
        p.kill()
    with open("build/screenshots/stage4-inner-serial.log", "wb") as f:
        f.write(buf)
print(f"stage4 inner boot: {sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
PYEOF
python3 "$OUT/drive-inner.py" || fail "stage4 QEMU driver (inner boot)"
ok "stage4 QEMU inner boot (evidence build/screenshots/stage4-inner-serial.log)"
echo "stage4-rebuild gate: $PASS host checks passed (guest checks above)"
