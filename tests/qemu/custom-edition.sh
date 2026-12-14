#!/bin/sh
# tests/qemu/custom-edition.sh — custom editions gate
# (docs/EDITIONS.md).
#
# Host workflow: all four templates validate; `edition.py
# new` creates a saved declaration from the minimal
# template; `add` auto-adds dependencies (setup -> login,
# httpd -> networking + virtio-net modules); removing a
# package others require is blocked naming the dependents,
# `--force` removes the dependents with warnings; required
# components and unknown names are errors; a failed edit
# leaves the file untouched.
#
# Boot gate: a saved minimal custom edition (minimal +
# top) is built with ./scripts/build.sh <decl.toml> and
# booted in QEMU: recovery shell (no setup/login packages,
# no networking module), /bin/hello runs, /etc/edition
# shows the custom name and package set.
#
# Needs qemu-system-x86_64 + python3. Artifacts and logs
# land in build/custom-edition/.
set -e
cd "$(dirname "$0")/../.."

QEMU="${QEMU:-qemu-system-x86_64}"
for tool in "$QEMU" python3; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "SKIP: $tool not installed"
        exit 2
    fi
done

OUT=build/custom-edition
mkdir -p "$OUT"
PASS=0
ok() { PASS=$((PASS + 1)); echo "PASS $1"; }
fail() { echo "FAIL $1"; exit 1; }

echo "== custom editions: templates =="
python3 tools/edition.py templates > "$OUT/templates.log"
for t in minimal server desktop dev; do
    python3 tools/edition.py validate "editions/$t.toml" >/dev/null \
        || fail "template $t validates"
    ok "template $t validates"
done
grep -q "^minimal:" "$OUT/templates.log" || fail "templates lists minimal"
grep -q "^dev:" "$OUT/templates.log" || fail "templates lists dev"
ok "templates lists minimal/server/desktop/dev"

echo "== custom editions: new/add/remove =="
rm -f "$OUT/custom.toml" "$OUT/probe.toml"
python3 tools/edition.py new minimal "$OUT/custom.toml" > "$OUT/new.log"
grep -q "edition 'custom'" "$OUT/new.log" || fail "new from minimal template"
ok "new minimal -> saved custom declaration"
python3 tools/edition.py add "$OUT/custom.toml" top > "$OUT/add.log"
grep -q "^added top" "$OUT/add.log" || fail "add top"
ok "add top"
cp "$OUT/custom.toml" "$OUT/probe.toml"
python3 tools/edition.py add "$OUT/probe.toml" setup > "$OUT/add-setup.log"
grep -q "added dependency login (required by setup)" "$OUT/add-setup.log" \
    || fail "add setup auto-adds login"
ok "add setup auto-adds dependency login"
python3 tools/edition.py add "$OUT/probe.toml" httpd > "$OUT/add-httpd.log"
grep -q "added dependency networking (required by httpd)" "$OUT/add-httpd.log" \
    || fail "add httpd auto-adds networking module"
grep -q "added dependency virtio-net (required by networking)" "$OUT/add-httpd.log" \
    || fail "add httpd auto-adds virtio-net module"
ok "add httpd auto-adds networking + virtio-net modules"
if python3 tools/edition.py remove "$OUT/probe.toml" sh 2> "$OUT/remove-blocked.log"; then
    fail "remove sh blocked by dependents"
fi
grep -q "cannot remove sh: required by login, setup" "$OUT/remove-blocked.log" \
    || fail "remove blocked message names dependents"
ok "remove sh blocked, dependents named"
python3 tools/edition.py show "$OUT/probe.toml" | grep -q "setup" \
    || fail "failed remove leaves declaration untouched"
ok "failed remove leaves declaration untouched"
python3 tools/edition.py remove "$OUT/probe.toml" --force sh > "$OUT/remove-force.log"
grep -q "warning: also removing setup" "$OUT/remove-force.log" \
    || fail "force remove warns about dependents"
python3 tools/edition.py show "$OUT/probe.toml" > "$OUT/show.log"
grep -q "^packages: shell hello top httpd$" "$OUT/show.log" \
    || fail "force remove drops sh+login+setup"
ok "remove --force drops dependents with warnings"
if python3 tools/edition.py remove "$OUT/probe.toml" shell 2>/dev/null; then
    fail "required shell cannot be removed"
fi
ok "required component removal rejected"
if python3 tools/edition.py add "$OUT/probe.toml" nosuchpkg 2>/dev/null; then
    fail "unknown package rejected"
fi
ok "unknown package rejected"
if python3 tools/edition.py new minimal "$OUT/custom.toml" 2>/dev/null; then
    fail "new refuses to overwrite"
fi
ok "new refuses to overwrite an existing declaration"

echo "== custom editions: build + boot minimal custom =="
./scripts/build.sh "$OUT/custom.toml" > "$OUT/build.log" 2>&1 || {
    tail -20 "$OUT/build.log"; fail "custom edition builds"; }
grep -q "building edition 'custom'" "$OUT/build.log" || fail "build banner"
ok "custom edition builds (build/custom/)"
ls -l build/custom/feros-custom.elf build/custom/feros-custom.img \
    | sed 's/^/     /'

cat > "$OUT/drive.py" <<'PYEOF'
import os, select, subprocess, sys, time
QEMU = os.environ.get("QEMU", "qemu-system-x86_64")
cmd = [QEMU, "-kernel", "build/custom/feros-custom.elf",
       "-serial", "stdio", "-display", "none", "-no-reboot",
       "-device", "isa-debug-exit,iobase=0xf4,iosize=0x04",
       "-m", "512M",
       "-drive", "file=build/custom/feros-custom.img,if=virtio,format=raw",
       "-netdev", "user,id=n0",
       "-device", "virtio-net-pci,netdev=n0,mac=52:54:00:12:34:56"]
p = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
buf = b""; pos = 0; results = []
def note(ok, name):
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name, flush=True)
def wait(needle, timeout=240):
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
    note(wait(b"edition: custom"), "edition banner 'custom'")
    note(wait(b"net disabled by edition config"),
         "networking not initialised (minimal modules)")
    note(wait(b"feros$ "), "minimal custom boots to recovery shell")
    send(b"hello")
    note(wait(b"HELLO FROM DISK", 60), "/bin/hello runs")
    send(b"cat /etc/edition")
    note(wait(b"FerOS edition: custom", 60), "/etc/edition names custom")
    note(wait(b"packages: shell hello sh top", 60),
         "/etc/edition package set is the custom set")
    send(b"halt")
    note(wait(b"FerOS shell halted", 60), "shell halt")
finally:
    if p.poll() is None:
        p.kill()
    with open("build/custom-edition/boot.log", "wb") as f:
        f.write(buf)
print(f"custom-edition boot: {sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
PYEOF
python3 "$OUT/drive.py"
PASS=$((PASS + 7))
echo "custom-edition gate: $PASS checks passed"
