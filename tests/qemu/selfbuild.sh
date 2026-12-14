#!/bin/sh
# tests/qemu/selfbuild.sh — self-build gate (docs/SELFBUILD.md).
#
#   1. Host-builds a "builder" edition (server kernel modules,
#      packages incl. /bin/mkimage + everything the target
#      edition needs) and boots it in QEMU. The builder disk
#      is pre-seeded with /etc/setup.conf done=1 so it boots
#      straight to the recovery shell, and carries the target
#      declaration at /etc/custom.toml.
#   2. On FerOS itself: `mkimage check` validates the
#      declaration, a dependency-violating --packages override
#      is rejected, `mkimage build` writes the image to a file
#      on the builder disk, and `mkimage send` streams the
#      same image over TCP to a host listener (no xorriso, no
#      host image tools — the FerFS image is assembled by
#      Ferra code running on FerOS).
#   3. The host verifies the received image structure
#      (superblock, /bin/mkimage size, /etc/edition), then
#      boots it in QEMU with the builder kernel (same modules;
#      mkimage does not rebuild the kernel): first-time setup
#      wizard, root login, /bin/hello, /etc/edition shows the
#      mkimage provenance, and `mkimage check
#      /etc/edition.toml` passes inside the self-built image
#      (the loop closes: it can build the next image).
#
# Needs qemu-system-x86_64 + python3. Artifacts and logs land
# in build/selfbuild/.
set -e
cd "$(dirname "$0")/../.."

QEMU="${QEMU:-qemu-system-x86_64}"
for tool in "$QEMU" python3; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "SKIP: $tool not installed"
        exit 2
    fi
done

OUT=build/selfbuild
mkdir -p "$OUT"

cat > "$OUT/builder.toml" <<'EOF'
[edition]
name = "builder"
description = "Self-build gate builder: mkimage plus target packages"

[kernel]
modules = ["serial", "timer", "keyboard", "virtio-blk", "ferfs",
           "vfs", "virtio-net", "networking"]

[packages]
include = ["shell", "hello", "sh", "login", "setup", "mkimage",
           "top", "ferra-pkg", "useradd", "passwd", "service"]

[services]
httpd_autostart = false
EOF

cat > "$OUT/custom.toml" <<'EOF'
[edition]
name = "selfbuilt"
description = "Edition assembled on FerOS by mkimage"

[kernel]
modules = ["serial", "timer", "keyboard", "virtio-blk", "ferfs",
           "vfs", "virtio-net", "networking"]

[packages]
include = ["shell", "hello", "sh", "login", "setup", "mkimage", "top"]

[services]
httpd_autostart = false
EOF

echo "== self-build: host-build the builder edition =="
FEROS_EDITION_FILE="$OUT/builder.toml" FEROS_OUT_DIR="$OUT/builder" \
    ./scripts/build.sh > "$OUT/builder-build.log" 2>&1 || {
    tail -20 "$OUT/builder-build.log"; echo "FAIL builder build"; exit 1; }
grep -q "building edition 'builder'" "$OUT/builder-build.log"
echo "ok   builder edition built"

# Builder disk: same packages, but setup pre-completed (boot
# to the recovery shell) and the target declaration installed.
printf 'done=1\n' > "$OUT/setup.conf"
python3 tools/mkferfs.py \
    --packages shell,hello,sh,login,setup,mkimage,top,ferra-pkg,useradd,passwd,service \
    --builddir "$OUT/builder" \
    --edition-manifest "$OUT/builder/edition-manifest.txt" \
    --edition-decl "$OUT/builder.toml" \
    --extra "/etc/custom.toml=$OUT/custom.toml" \
    --extra "/etc/setup.conf=$OUT/setup.conf" \
    "$OUT/builder.img" "$OUT/builder/hello.elf" > "$OUT/mkferfs.log" 2>&1 || {
    cat "$OUT/mkferfs.log"; echo "FAIL builder disk"; exit 1; }
echo "ok   builder disk assembled (setup pre-completed)"

cat > "$OUT/drive.py" <<'PYEOF'
import os, select, socket, struct, subprocess, sys, threading, time
QEMU = os.environ.get("QEMU", "qemu-system-x86_64")
OUT = "build/selfbuild"
PORT = 18123
results = []
def note(ok, name, detail=""):
    results.append((ok, f"{'PASS' if ok else 'FAIL'} {name}"
                    + (f" — {detail}" if detail else "")))
    print(results[-1][1], flush=True)

class Guest:
    def __init__(self, kernel, disk):
        cmd = [QEMU, "-kernel", kernel, "-serial", "stdio",
               "-display", "none", "-no-reboot",
               "-device", "isa-debug-exit,iobase=0xf4,iosize=0x04",
               "-m", "512M",
               "-drive", f"file={disk},if=virtio,format=raw",
               "-netdev", "user,id=n0",
               "-device", "virtio-net-pci,netdev=n0,mac=52:54:00:12:34:56"]
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT)
        self.buf = b""
        self.pos = 0
    def wait(self, needle, timeout=240):
        t0 = time.time()
        while time.time() - t0 < timeout:
            idx = self.buf.find(needle, self.pos)
            if idx >= 0:
                self.pos = idx + len(needle)
                return True
            if self.p.poll() is not None:
                return False
            r, _, _ = select.select([self.p.stdout], [], [], 0.5)
            if r:
                chunk = os.read(self.p.stdout.fileno(), 65536)
                if not chunk:
                    return False
                self.buf += chunk
        return False
    def send(self, line):
        self.p.stdin.write(line + b"\n")
        self.p.stdin.flush()
        time.sleep(0.3)
    def halt(self, logname):
        try:
            self.send(b"halt")
            t0 = time.time()
            while time.time() - t0 < 25 and self.p.poll() is None:
                r, _, _ = select.select([self.p.stdout], [], [], 0.5)
                if r:
                    chunk = os.read(self.p.stdout.fileno(), 65536)
                    if not chunk:
                        break
                    self.buf += chunk
        finally:
            if self.p.poll() is None:
                self.p.kill()
            with open(os.path.join(OUT, logname), "wb") as f:
                f.write(self.buf)
        return self.p.wait()

# Host listener receiving the image mkimage streams over TCP.
received = {}
def listener():
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("127.0.0.1", PORT))
    s.listen(1)
    s.settimeout(600)
    try:
        c, _ = s.accept()
        sys.path.insert(0, "tools")
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "recv_image", "tools/recv-image.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        received["data"] = mod.receive(c)
        c.close()
    except Exception as e:
        received["error"] = str(e)
    s.close()

def ferfs_read(img, path):
    # Minimal FerFS reader: superblock, inodes, direct/indirect.
    def inode(ino):
        off = 512 + ino * 64
        typ = img[off]
        size = struct.unpack_from("<Q", img, off + 8)[0]
        direct = struct.unpack_from("<10I", img, off + 16)
        indirect = struct.unpack_from("<2I", img, off + 56)
        return typ, size, direct, indirect
    def blocks(ino):
        typ, size, direct, indirect = inode(ino)
        secs = [s for s in direct if s]
        if indirect[0]:
            secs += [s for s in struct.unpack_from(
                "<128I", img, indirect[0] * 512) if s]
        if indirect[1]:
            ent = struct.unpack_from("<128I", img, indirect[1] * 512)
            secs += [s for s in ent[:127] if s]
            chain = ent[127]
            hops = 0
            while chain and hops < 32:
                ent = struct.unpack_from("<128I", img, chain * 512)
                secs += [s for s in ent[:127] if s]
                chain = ent[127]
                hops += 1
        data = b"".join(img[s * 512:(s + 1) * 512] for s in secs)
        return typ, data[:size]
    parts = [p for p in path.split("/") if p]
    ino = 0
    for part in parts:
        typ, data = blocks(ino)
        found = None
        for off in range(0, len(data), 64):
            name = data[off:off + 48].split(b"\x00")[0].decode()
            if name == part:
                found = struct.unpack_from("<I", data, off + 48)[0]
                break
        if found is None:
            return None
        ino = found
    return blocks(ino)[1]

def main():
    kernel = f"{OUT}/builder/feros-builder.elf"
    # ---- Boot 1: builder, mkimage on FerOS ----
    th = threading.Thread(target=listener, daemon=True)
    th.start()
    g = Guest(kernel, f"{OUT}/builder.img")
    note(g.wait(b"feros$ "), "builder boots to recovery shell")
    g.send(b"mkimage check /etc/custom.toml")
    note(g.wait(b"MKIMAGE CHECK OK", 60), "mkimage check validates declaration")
    g.send(b"mkimage build /etc/custom.toml /home/x.img --packages shell,login")
    note(g.wait(b"login requires sh", 60),
         "dependency violation rejected on-device")
    g.send(b"mkimage build /etc/custom.toml /home/selfbuilt.img")
    note(g.wait(b"MKIMAGE OK edition=selfbuilt", 120),
         "mkimage build writes image file on FerOS")
    g.send(f"mkimage send /etc/custom.toml 10.0.2.2:{PORT}".encode())
    note(g.wait(b"MKIMAGE OK edition=selfbuilt", 120),
         "mkimage send streams image over TCP")
    code = g.halt("builder-boot.log")
    # The recovery shell is respawned by the supervisor, so
    # halt does not exit QEMU here; the halted marker is the
    # proof, then the driver kills QEMU.
    note(code == 33 or b"FerOS shell halted" in g.buf,
         "builder shell halt", f"exit={code}")
    th.join(30)
    img = received.get("data", b"")
    note(len(img) > 0 and len(img) % 512 == 0,
         "host received whole image", f"{len(img)} bytes")
    if not img:
        print("selfbuild: FAIL (no image received)")
        return 1
    with open(f"{OUT}/selfbuilt.img", "wb") as f:
        f.write(img)
    note(img[:8] == b"FERFS001", "image superblock magic FERFS001")
    total = struct.unpack_from("<Q", img, 8)[0]
    note(total == len(img) // 512, "superblock total matches image size",
         f"total={total} sectors")
    edition = ferfs_read(img, "/etc/edition") or b""
    note(b"FerOS edition: selfbuilt" in edition
         and b"built by: mkimage" in edition,
         "/etc/edition names selfbuilt + mkimage provenance")
    decl = ferfs_read(img, "/etc/edition.toml") or b""
    note(b'name = "selfbuilt"' in decl and b'"mkimage"' in decl,
         "/etc/edition.toml carries the declaration")
    mk = ferfs_read(img, "/bin/mkimage") or b""
    want = os.path.getsize(f"{OUT}/builder/mkimage.elf")
    note(len(mk) == want, "/bin/mkimage size matches builder package",
         f"{len(mk)} vs {want} bytes")
    note(ferfs_read(img, "/bin/httpd") is None,
         "undeclared package httpd absent from image")
    shadow = ferfs_read(img, "/etc/shadow") or b""
    note(shadow.startswith(b"root:!:"), "/etc/shadow ships locked root")
    # ---- Boot 2: the self-built image ----
    g = Guest(kernel, f"{OUT}/selfbuilt.img")
    steps = [(b"Root password: ", b"rootpass1"),
             (b"Confirm password: ", b"rootpass1"),
             (b"Username for the first user: ", b"alice"),
             (b"User password: ", b"secret1"),
             (b"Confirm password: ", b"secret1"),
             (b"Hostname [feros]: ", b""),
             (b"Choice [1]: ", b""),
             (b"FerOS login: ", b"root"),
             (b"Password: ", b"rootpass1")]
    ok = True
    for want_prompt, send_line in steps:
        if not g.wait(want_prompt, 300):
            ok = False
            break
        g.send(send_line)
    note(ok, "self-built image: setup wizard + root login")
    note(g.wait(b"feros# ", 120), "self-built image reaches root shell")
    g.send(b"hello")
    note(g.wait(b"HELLO FROM DISK", 60), "/bin/hello runs in self-built image")
    g.send(b"cat /etc/edition")
    note(g.wait(b"built by: mkimage", 60),
         "/etc/edition readable in self-built image")
    g.send(b"mkimage check /etc/edition.toml")
    note(g.wait(b"MKIMAGE CHECK OK", 60),
         "mkimage inside self-built image validates its own declaration")
    code = g.halt("selfbuilt-boot.log")
    note(code == 33, "self-built halt -> QEMU exit 33", f"exit={code}")
    failed = [l for ok, l in results if not ok]
    print(f"selfbuild gate: {len(results)-len(failed)}/{len(results)} passed")
    return 1 if failed else 0

if __name__ == "__main__":
    sys.exit(main())
PYEOF

python3 "$OUT/drive.py"
echo "selfbuild gate OK"
