#!/usr/bin/env python3
"""group4-drive.py — Group 4 real-hardware QEMU gate driver.

Boots FerOS on QEMU-emulated real-hardware devices (OVMF/UEFI,
ACPI, AHCI/NVMe, e1000, xHCI, GOP) and drives the serial
console. Disks are seeded with /etc/setup.conf done=1 and no
ordinary user, so the session leader is the embedded root
shell (the documented hand-configured-disk path) — the gates
test hardware, not the setup wizard (tests/qemu/setup.sh).
"""
import os
import select
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import tomllib

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
os.chdir(ROOT)
QEMU = os.environ.get("QEMU", "qemu-system-x86_64")


def make_disk(edition, out, seed_setup=True):
    """Fresh FerFS disk for an edition, setup marked done."""
    with open(f"editions/{edition}.toml", "rb") as f:
        pkgs = tomllib.load(f)["packages"]["include"]
    builddir = "build" if edition == "server" else f"build/{edition}"
    with tempfile.NamedTemporaryFile("w", delete=False) as tf:
        tf.write("done=1\nnetwork=static\n" if seed_setup else "")
        setup_conf = tf.name
    cmd = ["python3", "tools/mkferfs.py",
           "--packages", ",".join(pkgs),
           "--builddir", builddir,
           "--edition-manifest", f"{builddir}/edition-manifest.txt",
           ] + (["--extra", f"/etc/setup.conf={setup_conf}"]
                if seed_setup else []) + [
           out,
           f"{builddir}/hello.elf", f"{builddir}/args.elf",
           f"{builddir}/nettest.elf", f"{builddir}/dnstest.elf",
           f"{builddir}/netlisten.elf", f"{builddir}/httpd.elf"]
    r = subprocess.run(cmd, capture_output=True, text=True)
    os.unlink(setup_conf)
    if r.returncode != 0:
        print(r.stdout[-2000:], r.stderr[-2000:])
        raise SystemExit(f"mkferfs failed for {edition}")


class Guest:
    def __init__(self, args, label):
        self.label = label
        self.buf = bytearray()
        self.t0 = time.time()
        cmd = [QEMU, "-display", "none", "-serial", "stdio",
               "-device", "isa-debug-exit,iobase=0xf4,iosize=0x04"] + args
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT)

    def pump(self, timeout=0.5):
        r, _, _ = select.select([self.p.stdout], [], [], timeout)
        if r:
            chunk = os.read(self.p.stdout.fileno(), 65536)
            if chunk:
                self.buf.extend(chunk)
                return True
        return False

    def wait_for(self, needle, timeout=180, start=0):
        if isinstance(needle, str):
            needle = needle.encode()
        deadline = time.time() + timeout
        while time.time() < deadline:
            if needle in self.buf[start:]:
                return True
            if self.p.poll() is not None:
                self.pump(0.2)
                return needle in self.buf[start:]
            self.pump(0.5)
        return needle in self.buf[start:]

    def mark(self):
        return len(self.buf)

    def send(self, line):
        self.p.stdin.write(line.encode() + b"\n")
        self.p.stdin.flush()

    def cmd(self, line, expect="feros$ ", timeout=120):
        m = self.mark()
        self.send(line)
        ok = self.wait_for(expect, timeout, start=m)
        return ok, bytes(self.buf[m:])

    def boot_shell(self, timeout=240):
        return self.wait_for(b"feros$ ", timeout)

    def halt(self, timeout=60):
        """SYS_HALT via /bin/sh (the embedded shell's halt only
        exits the session leader) -> page-fault test -> exit 33."""
        self.send("sh")
        self.wait_for(b"feros# ", 60)
        self.send("halt")
        try:
            return self.p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.kill()
            return None

    def kill(self):
        if self.p.poll() is None:
            self.p.kill()
            self.p.wait()

    def text(self):
        return self.buf.decode(errors="replace")

    def fail(self, msg):
        print(f"FAIL {self.label}: {msg}")
        print(self.text()[-3000:])
        self.kill()
        return 1


def check(g, lines):
    text = g.text()
    return [c for c in lines if c not in text]


def sc_uefi(tmp):
    esp = os.path.join(tmp, "esp.img")
    r = subprocess.run(["./scripts/build-efi.sh", "build/feros.elf", esp],
                       capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stdout[-1000:], r.stderr[-1000:])
        return 1
    disk = os.path.join(tmp, "disk.img")
    make_disk("server", disk)
    code = next((c for c in ("/usr/share/OVMF/OVMF_CODE_4M.fd",
                             "/usr/share/qemu/OVMF.fd")
                 if os.path.exists(c)), None)
    if not code:
        print("SKIP uefi: OVMF not installed")
        return 2
    vars_fd = os.path.join(tmp, "vars.fd")
    if os.path.exists("/usr/share/OVMF/OVMF_VARS_4M.fd"):
        shutil.copy("/usr/share/OVMF/OVMF_VARS_4M.fd", vars_fd)
    else:
        with open(vars_fd, "wb") as f:
            f.write(b"\0" * 4 * 1024 * 1024)
    g = Guest(["-machine", "q35", "-m", "512M", "-monitor", "none",
               "-drive", f"if=pflash,format=raw,readonly=on,file={code}",
               "-drive", f"if=pflash,format=raw,file={vars_fd}",
               "-drive", f"file={esp},format=raw,if=ide,index=0",
               "-drive", f"file={disk},format=raw,if=virtio",
               "-netdev", "user,id=n0",
               "-device", "virtio-net-pci,netdev=n0,mac=52:54:00:12:34:56"],
              "uefi")
    if not g.boot_shell():
        return g.fail("no shell prompt under OVMF")
    missing = check(g, ["FerOS EFI loader: kernel loaded",
                        "FerOS EFI loader: GOP ",
                        "boot: UEFI loader", "gop fb=0x",
                        "blk roundtrip OK", "net ping gw OK",
                        "shell started"])
    if missing:
        return g.fail(f"missing {missing}")
    ok, out = g.cmd("echo uefi-shell-ok")
    if not ok or b"uefi-shell-ok" not in out:
        return g.fail("shell echo failed")
    code_exit = g.halt()
    if code_exit != 33:
        return g.fail(f"halt exit {code_exit}, want 33")
    for line in g.text().splitlines():
        if "EFI loader" in line or line.startswith(("boot:", "gop ")):
            print(line.strip())
    print(f"PASS uefi: OVMF -> EFI loader -> shell, halt exit 33 "
          f"({int(time.time() - g.t0)}s)")
    return 0



def sc_acpi(tmp):
    disk = os.path.join(tmp, "disk.img")
    make_disk("server", disk)
    g = Guest(["-machine", "q35", "-m", "512M", "-smp", "2",
               "-monitor", "none", "-kernel", "build/feros.elf",
               "-drive", f"file={disk},format=raw,if=virtio",
               "-netdev", "user,id=n0",
               "-device", "virtio-net-pci,netdev=n0,mac=52:54:00:12:34:56"],
              "acpi")
    if not g.boot_shell():
        return g.fail("no shell prompt")
    missing = check(g, ["acpi: rsdp=0x", "cpus=2 ids=0,1",
                        "ioapic=0x", "pm1a_cnt=0x", "slp_typ=",
                        "SMP: cpus=2"])
    if missing:
        return g.fail(f"missing {missing}")
    for line in g.text().splitlines():
        if line.startswith(("acpi:", "SMP:")):
            print(line.strip())
    # Reboot via ACPI reset register: Hello must appear twice.
    g.send("sh")
    if not g.wait_for(b"feros# ", 60):
        return g.fail("no sh prompt")
    m = g.mark()
    g.send("reboot")
    if not g.wait_for(b"acpi: reboot", 60, start=m):
        return g.fail("no acpi reboot line")
    if not g.wait_for(b"Hello, FerOS", 180, start=m):
        return g.fail("kernel did not come back after reboot")
    if not g.wait_for(b"feros$ ", 240, start=m):
        return g.fail("no shell after reboot")
    print("acpi reboot: kernel restarted, shell back")
    # Poweroff via PM1/SLP_TYPa: QEMU exits 0 (not 33).
    g.send("sh")
    if not g.wait_for(b"feros# ", 60):
        return g.fail("no sh prompt (2nd)")
    g.send("poweroff")
    try:
        rc = g.p.wait(timeout=60)
        while g.pump(0.2):
            pass
    except Exception:
        return g.fail("poweroff did not exit QEMU")
    if b"acpi: poweroff" not in g.buf:
        return g.fail("no acpi poweroff line")
    if rc != 0:
        return g.fail(f"poweroff exit {rc}, want 0")
    print(f"PASS acpi: MADT cpus=2 + SMP, reboot, poweroff exit 0 "
          f"({int(time.time() - g.t0)}s)")
    return 0


def storage_one(tmp, kind):
    disk = os.path.join(tmp, f"{kind}.img")
    make_disk("server", disk)
    if kind == "ahci":
        dev_args = ["-drive", f"file={disk},format=raw,if=none,id=disk",
                    "-device", "ahci,id=ahci0",
                    "-device", "ide-hd,drive=disk,bus=ahci0.0"]
        banner = "ahci: dev="
    else:
        dev_args = ["-drive", f"file={disk},format=raw,if=none,id=disk",
                    "-device", "nvme,drive=disk,serial=feros-nvme1"]
        banner = "nvme: dev="
    for boot in (1, 2):
        g = Guest(["-m", "512M", "-monitor", "none",
                   "-kernel", "build/feros.elf"] + dev_args +
                  ["-netdev", "user,id=n0",
                   "-device", "virtio-net-pci,netdev=n0,mac=52:54:00:12:34:56"],
                  f"storage-{kind}-{boot}")
        if not g.boot_shell():
            return g.fail("no shell prompt")
        missing = check(g, [banner, "blk roundtrip OK",
                            "blk capacity=16384 sectors"])
        if missing:
            return g.fail(f"missing {missing}")
        for line in g.text().splitlines():
            if line.startswith((kind + ":", "blk capacity")):
                print(line.strip())
        g.send("sh")
        if not g.wait_for(b"feros# ", 60):
            return g.fail("no sh prompt")
        if boot == 1:
            ok, out = g.cmd(f"echo {kind}-persist-ok > /home/hwtest.txt",
                            expect="feros# ")
            if not ok:
                return g.fail("write file failed")
        else:
            ok, out = g.cmd("cat /home/hwtest.txt", expect="feros# ")
            if not ok or f"{kind}-persist-ok".encode() not in out:
                return g.fail("persisted file not read back")
            print(f"{kind}: file persisted across reboot")
        g.send("halt")
        try:
            rc = g.p.wait(timeout=60)
            while g.pump(0.2):
                pass
        except Exception:
            return g.fail("halt did not exit")
        if rc != 33:
            return g.fail(f"halt exit {rc}, want 33")
    print(f"PASS storage {kind}: probe, roundtrip, FerFS persist")
    return 0


def sc_storage(tmp):
    for kind in ("ahci", "nvme"):
        rc = storage_one(tmp, kind)
        if rc != 0:
            return rc
    print("PASS storage: AHCI + NVMe read/write/persist")
    return 0


def sc_net(tmp):
    disk = os.path.join(tmp, "disk.img")
    make_disk("server", disk)
    # Free host port for the httpd hostfwd.
    s = socket.socket(); s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]; s.close()
    g = Guest(["-m", "512M", "-monitor", "none",
               "-kernel", "build/feros.elf",
               "-drive", f"file={disk},format=raw,if=virtio",
               "-netdev", f"user,id=n0,hostfwd=tcp:127.0.0.1:{port}-10.0.2.15:80",
               "-device", "e1000,netdev=n0,mac=52:54:00:12:34:56"],
              "net-e1000")
    if not g.boot_shell():
        return g.fail("no shell prompt")
    missing = check(g, ["e1000: dev=", "link=1", "net ping gw OK",
                        "net gw mac=0x", "HTTPD listening"])
    if missing:
        return g.fail(f"missing {missing}")
    for line in g.text().splitlines():
        if line.startswith(("e1000:", "net mac", "net ping")):
            print(line.strip())
    # HTTP through the e1000 from the host (slirp hostfwd).
    body = b""
    for _ in range(30):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=5) as c:
                c.sendall(b"GET / HTTP/1.0\r\nHost: feros\r\n\r\n")
                while True:
                    chunk = c.recv(4096)
                    if not chunk:
                        break
                    body += chunk
            if b"Hello, FerOS" in body:
                break
        except OSError:
            body = b""
        g.pump(1.0)
    if b"Hello, FerOS" not in body:
        return g.fail(f"HTTP over e1000 failed, got {body[:200]!r}")
    print(f"e1000 HTTP: {len(body)} bytes, Hello, FerOS page served")
    rc = g.halt()
    if rc != 33:
        return g.fail(f"halt exit {rc}, want 33")
    print(f"PASS net: e1000 ARP/ping/HTTP ({int(time.time() - g.t0)}s)")
    return 0


def sc_usb(tmp):
    disk = os.path.join(tmp, "disk.img")
    make_disk("server", disk)
    mon_path = os.path.join(tmp, "monitor.sock")
    g = Guest(["-m", "512M",
               "-monitor", f"unix:{mon_path},server,nowait",
               "-kernel", "build/feros.elf",
               "-drive", f"file={disk},format=raw,if=virtio",
               "-netdev", "user,id=n0",
               "-device", "virtio-net-pci,netdev=n0,mac=52:54:00:12:34:56",
               "-device", "qemu-xhci,id=xhci",
               "-device", "usb-kbd,bus=xhci.0",
               "-device", "usb-mouse,bus=xhci.0"],
              "usb")
    if not g.boot_shell():
        return g.fail("no shell prompt")
    missing = check(g, ["usb xhci: dev=", "usb hid keyboard",
                        "usb hid mouse", "usb hid devices=2"])
    if missing:
        return g.fail(f"missing {missing}")
    for line in g.text().splitlines():
        if line.startswith("usb "):
            print(line.strip())
    mon = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    mon.connect(mon_path)
    mon.settimeout(5)
    def mon_cmd(cmd):
        mon.sendall(cmd.encode() + b"\n")
        time.sleep(0.3)
        out = b""
        try:
            while True:
                chunk = mon.recv(4096)
                if not chunk:
                    break
                out += chunk
                if b"(qemu)" in chunk:
                    break
        except OSError:
            pass
        return out.decode(errors="replace")
    m = g.mark()
    mon_cmd("sendkey a")
    if not g.wait_for(b"usb hid kbd key=a", 30, start=m):
        return g.fail("USB keyboard report not seen after sendkey a")
    print("usb keyboard: sendkey a -> HID report -> kbd ring")
    mon_cmd("sendkey ret")
    g.pump(1.0)
    # Route monitor mouse input to the USB mouse, not PS/2:
    # try each mouse index until a HID report arrives.
    moved = False
    for idx in (1, 2, 0):
        mon_cmd(f"mouse_set {idx}")
        m = g.mark()
        mon_cmd("mouse_button 1")
        mon_cmd("mouse_move 200 100")
        mon_cmd("mouse_button 0")
        if g.wait_for(b"usb hid mouse", 10, start=m):
            print(f"usb mouse: monitor mouse index {idx}")
            moved = True
            break
    if not moved:
        return g.fail("USB mouse report not seen after mouse_move")
    m = g.mark()
    mon_cmd("mouse_button 1")
    if not g.wait_for(b"buttons=1", 30, start=m):
        return g.fail("USB mouse button report not seen")
    mon_cmd("mouse_button 0")
    print("usb mouse: move + button reports seen")
    mon.close()
    rc = g.halt()
    if rc != 33:
        return g.fail(f"halt exit {rc}, want 33")
    print(f"PASS usb: xHCI HID keyboard+mouse ({int(time.time() - g.t0)}s)")
    return 0



def sc_gop(tmp):
    esp = os.path.join(tmp, "esp.img")
    r = subprocess.run(["./scripts/build-efi.sh",
                        "build/desktop/feros-desktop.elf", esp],
                       capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stdout[-1000:], r.stderr[-1000:])
        return 1
    disk = os.path.join(tmp, "disk.img")
    make_disk("desktop", disk, seed_setup=False)
    code = next((c for c in ("/usr/share/OVMF/OVMF_CODE_4M.fd",
                             "/usr/share/qemu/OVMF.fd")
                 if os.path.exists(c)), None)
    if not code:
        print("SKIP gop: OVMF not installed")
        return 2
    vars_fd = os.path.join(tmp, "vars.fd")
    if os.path.exists("/usr/share/OVMF/OVMF_VARS_4M.fd"):
        shutil.copy("/usr/share/OVMF/OVMF_VARS_4M.fd", vars_fd)
    else:
        with open(vars_fd, "wb") as f:
            f.write(b"\0" * 4 * 1024 * 1024)
    mon_path = os.path.join(tmp, "monitor.sock")
    g = Guest(["-machine", "q35", "-m", "512M",
               "-monitor", f"unix:{mon_path},server,nowait",
               "-drive", f"if=pflash,format=raw,readonly=on,file={code}",
               "-drive", f"if=pflash,format=raw,file={vars_fd}",
               "-drive", f"file={esp},format=raw,if=ide,index=0",
               "-drive", f"file={disk},format=raw,if=virtio",
               "-netdev", "user,id=n0",
               "-device", "e1000,netdev=n0,mac=52:54:00:12:34:56",
               "-device", "qemu-xhci,id=xhci",
               "-device", "usb-kbd,bus=xhci.0",
               "-device", "usb-mouse,bus=xhci.0"],
              "gop")
    if not g.wait_for(b"desktop: setup screen up", 420):
        return g.fail("desktop setup screen did not come up on GOP")
    missing = check(g, ["boot: UEFI loader", "gop fb=0x",
                        "gop: 1280x800", "framebuffer live",
                        "gpu GOP framebuffer (UEFI)",
                        "e1000: dev=", "usb hid devices=2"])
    if missing:
        return g.fail(f"missing {missing}")
    for line in g.text().splitlines():
        if line.startswith(("boot:", "gop", "gpu ", "desktop:")):
            print(line.strip())
    # Screendump via monitor, save PNG under build/screenshots.
    os.makedirs("build/screenshots", exist_ok=True)
    ppm = os.path.join(tmp, "gop.ppm")
    mon = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    mon.connect(mon_path)
    mon.settimeout(10)
    mon.sendall(f"screendump {ppm}\n".encode())
    time.sleep(2)
    try:
        mon.recv(4096)
    except OSError:
        pass
    mon.close()
    from PIL import Image
    img = Image.open(ppm).convert("RGB")
    out_png = "build/screenshots/group4-gop-desktop.png"
    img.save(out_png)
    colors = img.getcolors(maxcolors=1000000)
    distinct = len(colors) if colors else 1000000
    print(f"screenshot {out_png}: {img.size[0]}x{img.size[1]} "
          f"distinct_colors={distinct}")
    if img.size != (1280, 800) or distinct < 20:
        return g.fail("screenshot does not look like the desktop")
    g.kill()
    print(f"PASS gop: UEFI GOP desktop setup screen "
          f"({int(time.time() - g.t0)}s)")
    return 0


SCENARIOS = {"uefi": sc_uefi, "acpi": sc_acpi, "storage": sc_storage, "net": sc_net, "usb": sc_usb, "gop": sc_gop}

if __name__ == "__main__":
    name = sys.argv[1] if len(sys.argv) > 1 else ""
    if name not in SCENARIOS:
        print(f"usage: {sys.argv[0]} {'|'.join(SCENARIOS)}")
        sys.exit(2)
    with tempfile.TemporaryDirectory() as tmp:
        sys.exit(SCENARIOS[name](tmp))
