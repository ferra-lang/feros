#!/usr/bin/env python3
"""track4-drive.py — Track 4 real-hardware driver QEMU gates
(quality-desktop wave, Dat 2026-12-15). Subcommands:
  audio  virtio-sound playback captured through QEMU's wav
         audiodev (tone + wav file + volume), Intel HDA probe
  power  ACPI status, S3 suspend/resume via monitor wakeup,
         reboot + poweroff correctness
  wifi   802.11 MAC skeleton self-test (QEMU has no Wi-Fi
         device; design + skeleton only, stated plainly)
  bt     Bluetooth HCI skeleton self-test (QEMU 8.2 has no
         virtio-bluetooth / usb-bt device; design only)
Disks are seeded setup-done like group4-drive.py, so the
session leader is the embedded root shell. Desktop edition
artifacts (build/desktop/) carry the /bin tools.
"""
import math
import os
import select
import socket
import struct
import subprocess
import sys
import tempfile
import time
import tomllib
import wave

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
os.chdir(ROOT)
QEMU = os.environ.get("QEMU", "qemu-system-x86_64")
KERNEL = "build/desktop/feros-desktop.elf"


def make_disk(out, extras=()):
    with open("editions/desktop.toml", "rb") as f:
        pkgs = tomllib.load(f)["packages"]["include"]
    with tempfile.NamedTemporaryFile("w", delete=False) as tf:
        tf.write("done=1\nnetwork=static\n")
        setup_conf = tf.name
    cmd = ["python3", "tools/mkferfs.py",
           "--packages", ",".join(pkgs),
           "--builddir", "build/desktop",
           "--edition-manifest", "build/desktop/edition-manifest.txt",
           "--extra", f"/etc/setup.conf={setup_conf}"]
    for guest, host in extras:
        cmd += ["--extra", f"{guest}={host}"]
    cmd += [out,
            "build/desktop/hello.elf", "build/desktop/args.elf",
            "build/desktop/nettest.elf", "build/desktop/dnstest.elf",
            "build/desktop/netlisten.elf", "build/desktop/httpd.elf"]
    r = subprocess.run(cmd, capture_output=True, text=True)
    os.unlink(setup_conf)
    if r.returncode != 0:
        print(r.stdout[-2000:], r.stderr[-2000:])
        raise SystemExit("mkferfs failed for desktop")


class Guest:
    def __init__(self, args, label, monitor_sock=None):
        self.label = label
        self.buf = bytearray()
        self.t0 = time.time()
        cmd = [QEMU, "-display", "none", "-serial", "stdio",
               "-device", "isa-debug-exit,iobase=0xf4,iosize=0x04"]
        if monitor_sock:
            cmd += ["-monitor", f"unix:{monitor_sock},server,nowait"]
        else:
            cmd += ["-monitor", "none"]
        cmd += args
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT)
        self.monitor_sock = monitor_sock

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

    def cmd(self, line, expect="feros$ ", timeout=180):
        m = self.mark()
        self.send(line)
        ok = self.wait_for(expect, timeout, start=m)
        return ok, bytes(self.buf[m:])

    def boot_shell(self, timeout=300):
        return self.wait_for(b"feros$ ", timeout)

    def monitor(self, line):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.connect(self.monitor_sock)
        s.settimeout(5)
        try:
            s.recv(4096)
        except OSError:
            pass
        s.sendall(line.encode() + b"\n")
        time.sleep(0.3)
        try:
            s.recv(4096)
        except OSError:
            pass
        s.close()

    def halt(self, timeout=60):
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


def base_args(disk):
    return ["-machine", "q35", "-m", "512M", "-kernel", KERNEL,
            "-drive", f"file={disk},format=raw,if=virtio",
            "-netdev", "user,id=n0",
            "-device", "virtio-net-pci,netdev=n0,mac=52:54:00:12:34:56"]


def write_tone_wav(path, hz=660, ms=700, rate=48000, amp=20000):
    frames = rate * ms // 1000
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(rate)
        data = bytearray()
        for i in range(frames):
            fade = min(1.0, i / 240, (frames - i) / 240)
            v = int(amp * fade * math.sin(2 * math.pi * hz * i / rate))
            data += struct.pack("<hh", v, v)
        w.writeframes(bytes(data))


def goertzel(samples, rate, hz):
    n = len(samples)
    if n == 0:
        return 0.0
    k = 2 * math.pi * hz / rate
    coeff = 2 * math.cos(k)
    s0 = s1 = s2 = 0.0
    for x in samples:
        s0 = x + coeff * s1 - s2
        s2, s1 = s1, s0
    power = s1 * s1 + s2 * s2 - coeff * s1 * s2
    return math.sqrt(max(power, 0.0)) / n


def analyse_capture(path):
    """Return (rate, total_s, windows) where windows are 0.25 s
    slices with peak > 500: (start_s, peak, {hz: magnitude})."""
    with wave.open(path, "rb") as w:
        rate = w.getframerate()
        ch = w.getnchannels()
        raw = w.readframes(w.getnframes())
    vals = struct.unpack(f"<{len(raw) // 2}h", raw)
    mono = [vals[i] for i in range(0, len(vals), ch)]
    win = rate // 4
    windows = []
    for i in range(0, len(mono) - win, win):
        seg = mono[i:i + win]
        peak = max(abs(x) for x in seg)
        if peak > 500:
            mags = {hz: goertzel(seg, rate, hz)
                    for hz in (440, 660, 880)}
            windows.append((i / rate, peak, mags))
    return rate, len(mono) / rate, windows


def sc_audio(tmp):
    tone = os.path.join(tmp, "tone660.wav")
    write_tone_wav(tone)
    disk = os.path.join(tmp, "disk.img")
    make_disk(disk, extras=[("/tone660.wav", tone)])
    capture = os.path.join(tmp, "capture.wav")
    g = Guest(base_args(disk) + [
        "-audiodev", f"wav,id=snd0,path={capture}",
        "-audiodev", "none,id=none0",
        "-device", "virtio-sound-pci,audiodev=snd0",
        "-device", "intel-hda",
        "-device", "hda-output,audiodev=none0",
    ], "audio")
    if not g.boot_shell():
        return g.fail("no shell prompt")
    missing = check(g, ["audio: virtio-sound dev=",
                        "audio: intel-hda present codecs=0x"])
    if missing:
        return g.fail(f"missing {missing}")
    for line in g.text().splitlines():
        if line.startswith("audio:"):
            print(line.strip())
    ok, out = g.cmd("audio status")
    if not ok or b"virtio-sound ready" not in out:
        return g.fail("audio status not ready")
    print(out.decode(errors="replace").strip())
    # Tone at half volume, then wav at full volume: the capture
    # must contain both, 440 Hz peak about half of 660 Hz peak.
    for line, want in [("audio volume 50", b"volume=50"),
                       ("audio tone 440 1000", b"tone done"),
                       ("audio volume 100", b"volume=100"),
                       ("audio play /tone660.wav", b"playing wav"),
                       ("audio mute", b"muted"),
                       ("audio status", b"muted=1"),
                       ("audio unmute", b"unmuted"),
                       ("audio status", b"errors=0")]:
        ok, out = g.cmd(line, timeout=120)
        if not ok or want not in out:
            return g.fail(f"{line!r}: want {want!r}, got {out[-400:]!r}")
        print(f"guest: {line} -> ok")
    rc = g.halt()
    if rc != 33:
        return g.fail(f"halt exit {rc}, want 33")
    if not os.path.exists(capture):
        print("FAIL audio: QEMU wav capture missing")
        return 1
    rate, total_s, windows = analyse_capture(capture)
    print(f"capture: rate={rate} total={total_s:.2f}s "
          f"loud_windows={len(windows)}")
    for start, peak, mags in windows:
        print(f"  t={start:.2f}s peak={peak} "
              + " ".join(f"{hz}Hz={m:.0f}" for hz, m in mags.items()))
    w440 = [w for w in windows if w[2][440] > 1000
            and w[2][440] > w[2][660] * 2]
    w660 = [w for w in windows if w[2][660] > 1000
            and w[2][660] > w[2][440] * 2]
    if len(w440) < 3:
        print(f"FAIL audio: only {len(w440)} 440 Hz windows")
        return 1
    if len(w660) < 2:
        print(f"FAIL audio: only {len(w660)} 660 Hz windows")
        return 1
    peak440 = max(w[1] for w in w440)
    peak660 = max(w[1] for w in w660)
    ratio = peak440 / max(peak660, 1)
    print(f"peak440={peak440} peak660={peak660} ratio={ratio:.2f} "
          f"(want ~0.5: volume 50 vs 100)")
    if not (0.3 < ratio < 0.75):
        print("FAIL audio: volume gain not reflected in capture")
        return 1
    print(f"PASS audio: virtio-sound tone+wav captured, volume "
          f"gain verified, HDA probed ({int(time.time() - g.t0)}s)")
    return 0



def sc_power(tmp):
    disk = os.path.join(tmp, "disk.img")
    make_disk(disk)
    mon = os.path.join(tmp, "monitor.sock")
    # Boot from the GRUB ISO, not -kernel: QEMU reloads the
    # -kernel ELF (zeroing BSS, including the main stack) on
    # the S3 wake reset, which no real boot path does.
    iso = KERNEL[:-4] + ".iso" if KERNEL.endswith(".elf") else KERNEL
    if not os.path.exists(iso):
        print(f"FAIL power: {iso} missing (build.sh makes it)")
        return 2
    args = ["-machine", "q35", "-m", "512M",
            "-cdrom", iso, "-boot", "order=d",
            "-drive", f"file={disk},format=raw,if=virtio",
            "-netdev", "user,id=n0",
            "-device", "virtio-net-pci,netdev=n0,mac=52:54:00:12:34:56"]
    g = Guest(args + [
        "-smp", "2",
        "-audiodev", "none,id=none0",
        "-device", "virtio-sound-pci,audiodev=none0",
    ], "power", monitor_sock=mon)
    if not g.boot_shell():
        return g.fail("no shell prompt")
    missing = check(g, ["power: pm1a_evt=0x", "slp3=", "battery=0",
                        "ac=0", "audio: virtio-sound dev="])
    if missing:
        return g.fail(f"missing {missing}")
    for line in g.text().splitlines():
        if line.startswith(("power:", "acpi:")):
            print(line.strip())
    ok, out = g.cmd("power status")
    if not ok or b"s3=yes" not in out or b"battery=no" not in out:
        return g.fail(f"power status unexpected: {out[-400:]!r}")
    print(out.decode(errors="replace").strip())
    # S3 suspend; wake through the QEMU monitor.
    m = g.mark()
    g.send("power suspend")
    if not g.wait_for(b"power: entering S3 suspend", 120, start=m):
        return g.fail("no S3 entry line")
    print("guest: entering S3")
    time.sleep(3)
    if g.p.poll() is not None:
        return g.fail(f"QEMU exited during suspend rc={g.p.poll()}")
    g.monitor("system_wakeup")
    if not g.wait_for(b"power: resumed from S3, resumes=1", 120, start=m):
        return g.fail("no resume line after system_wakeup")
    if not g.wait_for(b"feros$ ", 120, start=m):
        return g.fail("no shell prompt after resume")
    for line in g.text()[m:].splitlines():
        if "power:" in line:
            print(line.strip())
    # Session + devices still work after resume: exec from disk
    # (blk reinit), audio status (virtio-sound reinit), echo.
    for line, want in [("power status", b"resumes=1"),
                       ("audio status", b"virtio-sound ready"),
                       ("echo after-resume-ok", b"after-resume-ok")]:
        ok, out = g.cmd(line, timeout=120)
        if not ok or want not in out:
            return g.fail(f"post-resume {line!r}: {out[-400:]!r}")
        print(f"guest post-resume: {line} -> ok")
    # Reboot correctness, then poweroff exit 0.
    m = g.mark()
    g.send("power reboot")
    if not g.wait_for(b"acpi: reboot", 60, start=m):
        return g.fail("no acpi reboot line")
    if not g.wait_for(b"feros$ ", 300, start=m):
        return g.fail("no shell after reboot")
    print("guest: reboot ok, shell back")
    g.send("power poweroff")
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
    print(f"PASS power: ACPI status, S3 suspend/resume via "
          f"monitor wakeup, reboot, poweroff exit 0 "
          f"({int(time.time() - g.t0)}s)")
    return 0



def sc_wifi(tmp):
    # QEMU has no 802.11 device: gate the MAC skeleton
    # self-test and the honest ENODEV scan path.
    disk = os.path.join(tmp, "disk.img")
    make_disk(disk)
    g = Guest(base_args(disk), "wifi")
    if not g.boot_shell():
        return g.fail("no shell prompt")
    missing = check(g, ["wifi: no device",
                        "mac-selftest=8/8"])
    if missing:
        return g.fail(f"missing {missing}")
    for line in g.text().splitlines():
        if line.startswith("wifi:"):
            print(line.strip())
    for line, want in [("wifi status", b"no device"),
                       ("wifi status", b"mac-selftest=8/8"),
                       ("wifi selftest", b"mac-selftest=8/8"),
                       ("wifi scan", b"scan unavailable: no Wi-Fi device")]:
        ok, out = g.cmd(line, timeout=120)
        if not ok or want not in out:
            return g.fail(f"{line!r}: want {want!r}, got {out[-400:]!r}")
        print(f"guest: {line} -> ok")
    rc = g.halt()
    if rc != 33:
        return g.fail(f"halt exit {rc}, want 33")
    print(f"PASS wifi: no QEMU 802.11 device (stated plainly), "
          f"MAC skeleton self-test 8/8, scan ENODEV "
          f"({int(time.time() - g.t0)}s)")
    return 0


def sc_bt(tmp):
    # QEMU 8.2 has no Bluetooth device: gate the HCI skeleton
    # self-test and the honest ENODEV scan path.
    disk = os.path.join(tmp, "disk.img")
    make_disk(disk)
    g = Guest(base_args(disk), "bt")
    if not g.boot_shell():
        return g.fail("no shell prompt")
    missing = check(g, ["bluetooth: no device",
                        "hci-selftest=9/9"])
    if missing:
        return g.fail(f"missing {missing}")
    for line in g.text().splitlines():
        if line.startswith("bluetooth:"):
            print(line.strip())
    for line, want in [("bt status", b"no device"),
                       ("bt status", b"hci-selftest=9/9"),
                       ("bt selftest", b"hci-selftest=9/9"),
                       ("bt scan", b"scan unavailable: no Bluetooth device")]:
        ok, out = g.cmd(line, timeout=120)
        if not ok or want not in out:
            return g.fail(f"{line!r}: want {want!r}, got {out[-400:]!r}")
        print(f"guest: {line} -> ok")
    rc = g.halt()
    if rc != 33:
        return g.fail(f"halt exit {rc}, want 33")
    print(f"PASS bt: no QEMU Bluetooth device (stated plainly), "
          f"HCI skeleton self-test 9/9, scan ENODEV "
          f"({int(time.time() - g.t0)}s)")
    return 0


SCENARIOS = {"audio": sc_audio, "power": sc_power,
             "wifi": sc_wifi, "bt": sc_bt}


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in SCENARIOS:
        print(f"usage: track4-drive.py {'|'.join(SCENARIOS)}")
        return 2
    if not os.path.exists(KERNEL):
        print(f"FAIL: {KERNEL} missing (run ./scripts/build.sh desktop)")
        return 2
    with tempfile.TemporaryDirectory() as tmp:
        return SCENARIOS[sys.argv[1]](tmp)


if __name__ == "__main__":
    sys.exit(main())
