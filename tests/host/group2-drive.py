#!/usr/bin/env python3
"""group2-drive.py — QEMU gates for Group 2 (Server) backlog.

Usage: group2-drive.py <scenario> --kernel K --disk D [--port N]
Scenarios: argon, service, dhcp, slaac, pkg, ssh, acme, ab.
Prints PASS/FAIL lines and a summary; exit 0 iff all passed.
Serial logs land in build/group2-<scenario>.log; console
screenshots (PPM + PNG) in build/screenshots/group2-*.png.
"""
import argparse, os, select, socket, subprocess, sys, threading, time
import urllib.request, urllib.error

QEMU = os.environ.get("QEMU", "qemu-system-x86_64")
OUT = "build/group2"


class Results:
    def __init__(self):
        self.items = []

    def note(self, ok, name, detail=""):
        self.items.append(bool(ok))
        print(f"{'PASS' if ok else 'FAIL'} {name}"
              + (f" — {detail}" if detail else ""), flush=True)

    def summary(self, label):
        n = sum(1 for x in self.items if x)
        print(f"group2-drive {label}: {n}/{len(self.items)} passed")
        return 0 if n == len(self.items) and self.items else 1


class Guest:
    """QEMU guest, serial on stdio. net='slirp' (hostfwd list of
    (hostport, guestport)), net='peer' (socket netdev to
    hostpeer.py on 127.0.0.1:12345), or net='none'."""

    def __init__(self, kernel, disk, net="slirp", fwd=(), peer_args=(),
                 peer_log=None, iso=None, extra=()):
        os.makedirs(OUT, exist_ok=True)
        self.mon_path = os.path.abspath(f"{OUT}/mon-{os.getpid()}.sock")
        cmd = [QEMU, "-serial", "stdio", "-display", "none",
               "-no-reboot",
               "-device", "isa-debug-exit,iobase=0xf4,iosize=0x04",
               "-m", "512M",
               "-monitor", f"unix:{self.mon_path},server,nowait"]
        if iso:
            cmd += ["-cdrom", iso, "-boot", "d"]
        else:
            cmd += ["-kernel", kernel]
        if disk:
            cmd += ["-drive", f"file={disk},if=virtio,format=raw"]
        self.peer = None
        self.peer_buf = b""
        if net == "peer":
            plog = peer_log or f"{OUT}/peer.log"
            self.peer = subprocess.Popen(
                [sys.executable, "tests/host/hostpeer.py",
                 "--log", plog] + list(peer_args),
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            threading.Thread(target=self._peer_reader, daemon=True).start()
            time.sleep(1.0)
            cmd += ["-netdev", "socket,id=n0,connect=127.0.0.1:12345"]
        elif net == "slirp":
            spec = "user,id=n0"
            for hp, gp in fwd:
                spec += f",hostfwd=tcp::{hp}-10.0.2.15:{gp}"
            cmd += ["-netdev", spec]
        if net != "none":
            cmd += ["-device",
                    "virtio-net-pci,netdev=n0,mac=52:54:00:12:34:56"]
        cmd += list(extra)
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT)
        self.buf = b""
        self.t0 = time.time()

    def _peer_reader(self):
        while True:
            chunk = self.peer.stdout.read1(65536) \
                if hasattr(self.peer.stdout, "read1") else \
                self.peer.stdout.read(65536)
            if not chunk:
                return
            self.peer_buf += chunk

    def pump(self, timeout):
        end = time.time() + timeout
        while time.time() < end:
            r, _, _ = select.select([self.p.stdout], [], [], 0.25)
            if r:
                chunk = os.read(self.p.stdout.fileno(), 65536)
                if not chunk:
                    return False
                self.buf += chunk
                return True
            if self.p.poll() is not None:
                return False
        return True

    def wait_for(self, needle, timeout=90, whole=False, start=None):
        if isinstance(needle, str):
            needle = needle.encode()
        if start is None:
            start = 0 if whole else len(self.buf)
        end = time.time() + timeout
        while time.time() < end:
            if needle in self.buf[start:]:
                return True
            if not self.pump(0.5):
                break
        return needle in self.buf[start:]

    def wait_count(self, needle, count, timeout=60):
        if isinstance(needle, str):
            needle = needle.encode()
        end = time.time() + timeout
        while time.time() < end:
            if self.buf.count(needle) >= count:
                return True
            if not self.pump(0.5):
                break
        return self.buf.count(needle) >= count

    def wait_peer(self, needle, timeout=30):
        if isinstance(needle, str):
            needle = needle.encode()
        end = time.time() + timeout
        while time.time() < end:
            if needle in self.peer_buf:
                return True
            time.sleep(0.25)
        return needle in self.peer_buf

    def mark(self):
        return len(self.buf)

    def since(self, mark):
        return self.buf[mark:]

    def send(self, line):
        self.p.stdin.write(line.encode() + b"\n")
        self.p.stdin.flush()

    def send_raw(self, data):
        self.p.stdin.write(data)
        self.p.stdin.flush()

    def cmd(self, line, expect="feros$ ", timeout=60):
        m = self.mark()
        self.send(line)
        ok = self.wait_for(expect, timeout, start=m) if expect else True
        if not expect:
            time.sleep(0.5)
            self.pump(0.5)
        return ok, self.since(m)

    def monitor(self, command):
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(10)
        s.connect(self.mon_path)
        s.recv(4096)
        s.sendall((command + "\n").encode())
        time.sleep(0.5)
        try:
            s.recv(4096)
        except socket.timeout:
            pass
        s.close()

    def screenshot(self, name):
        """VGA console screendump -> build/screenshots/<name>.{ppm,png}"""
        os.makedirs("build/screenshots", exist_ok=True)
        ppm = os.path.abspath(f"build/screenshots/{name}.ppm")
        try:
            self.monitor(f"screendump {ppm}")
            time.sleep(0.5)
            if os.path.exists(ppm) and os.path.getsize(ppm) > 1000:
                try:
                    from PIL import Image
                    Image.open(ppm).save(
                        f"build/screenshots/{name}.png")
                except Exception:
                    pass
                return True
        except Exception as e:
            print(f"screenshot {name} failed: {e}")
        return False

    def halt(self):
        # The embedded F6 shell's `halt` only exits the session
        # leader (respawned as /bin/login); a real halt is
        # SYS_HALT from /bin/sh as root. Run sh first, then halt.
        try:
            self.send("sh")
            self.wait_for(b"feros# ", 60)
            self.send("halt")
        except BrokenPipeError:
            pass
        end = time.time() + 180
        while time.time() < end:
            if self.p.poll() is not None:
                break
            self.pump(0.5)
        if self.p.poll() is None:
            self.p.kill()
        rc = self.p.wait()
        self.close_peer()
        return rc

    def kill(self):
        if self.p.poll() is None:
            self.p.kill()
        self.p.wait()
        self.close_peer()

    def close_peer(self):
        if self.peer and self.peer.poll() is None:
            self.peer.kill()
            self.peer.wait()


def save_log(g, name):
    os.makedirs(OUT, exist_ok=True)
    with open(f"{OUT}/{name}.log", "wb") as f:
        f.write(g.buf)


def boot_shell(g, r, label="shell prompt"):
    ok = g.wait_for(b"feros$ ", 180, whole=True)
    r.note(ok, label, f"boot_ms={int((time.time()-g.t0)*1000)}")
    return ok


def sc_argon(a):
    r = Results()
    g = Guest(a.kernel, a.disk, fwd=[(a.port, 80)])
    boot_shell(g, r)
    ok, out = g.cmd("cat /etc/argon2.conf")
    r.note(ok and b"m_kib=12288" in out and b"t=3" in out,
           "seeded /etc/argon2.conf m=12288 t=3")
    ok, out = g.cmd("useradd alice secret1", timeout=180)
    r.note(ok and b"useradd: created alice uid=1000" in out,
           "useradd alice with raised Argon2id params")
    ok, out = g.cmd("cat /etc/shadow")
    r.note(ok and b"alice:$argon2id$v=19$m=12288,t=3,p=1,std=1$" in out,
           "shadow PHC stores configured m=12288,t=3,p=1",
           out.decode(errors="replace").strip().splitlines()[-2]
           if out.strip() else "")
    r.note(b"argon2id m=12288 t=3 p=1" in g.buf,
           "kernel logged configured params at hash time")
    # Out-of-bounds config must not weaken or break hashing:
    # m=4 (below floor) ignored, t=99 ignored -> defaults for
    # those fields, p=1 kept.
    # Embedded shell has no redirection; /bin/sh does.
    g.cmd("sh", "feros# ")
    g.cmd("echo m_kib=4 > /etc/argon2.conf", "feros# ")
    g.cmd("echo t=99 >> /etc/argon2.conf", "feros# ")
    ok, out = g.cmd("cat /etc/argon2.conf", "feros# ")
    r.note(ok and b"m_kib=4" in out and b"t=99" in out,
           "out-of-bounds config written via /bin/sh")
    g.cmd("exit")
    ok, out = g.cmd("useradd bob secret1", timeout=180)
    r.note(ok and b"useradd: created bob" in out,
           "useradd bob with out-of-bounds config")
    ok, out = g.cmd("cat /etc/shadow")
    r.note(ok and b"bob:$argon2id$v=19$m=8192,t=2,p=1,std=1$" in out,
           "out-of-bounds values ignored, defaults m=8192,t=2 kept")
    g.screenshot("group2-argon")
    # halt with users present respawns login (documented);
    # just kill QEMU, disk state is already persisted.
    g.kill()
    save_log(g, "argon-boot1")
    # Boot 2: alice (m=16384 entry) still logs in.
    g = Guest(a.kernel, a.disk, fwd=[(a.port, 80)])
    ok = g.wait_for(b"FerOS login: ", 180, whole=True)
    r.note(ok, "boot2 login prompt")
    g.send("alice")
    g.wait_for(b"Password: ", 30)
    g.send("secret1")
    ok = g.wait_for(b"Welcome, alice (uid=1000)", 180)
    r.note(ok, "alice logs in (stored m=12288 params verify)")
    g.wait_for(b"feros$ ", 30)
    g.kill()
    save_log(g, "argon-boot2")
    return r.summary("argon")



def curl_code(port, path="/", timeout=8):
    try:
        with urllib.request.urlopen(
                f"http://127.0.0.1:{port}{path}", timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception as e:
        return None, str(e).encode()


def sc_service(a):
    r = Results()
    g = Guest(a.kernel, a.disk, fwd=[(a.port, 80)])
    boot_shell(g, r)
    g.wait_for(b"HTTPD listening", 60, whole=True)
    g.wait_for(b"SSHD listening on 22", 120, whole=True)
    ok, out = g.cmd("service list")
    r.note(ok and b"httpd running" in out and b"cron running" in out
           and b"sshd running" in out,
           "service list shows httpd/cron/sshd running",
           out.decode(errors="replace").replace("\r", "")[:300])
    ok, out = g.cmd("service status httpd")
    r.note(ok and b"httpd running enabled=true" in out
           and b"uid=80" in out and b"command=/bin/httpd" in out,
           "service status httpd running uid=80")
    code, _ = curl_code(a.port)
    r.note(code == 200, "curl httpd before stop", f"code={code}")
    # stop: httpd must stay down despite restart=always.
    ok, out = g.cmd("service stop httpd", timeout=60)
    r.note(ok and b"httpd stopped" in out, "service stop httpd")
    time.sleep(3)
    g.pump(1)
    ok, out = g.cmd("service status httpd")
    r.note(ok and b"httpd stopped" in out,
           "httpd stays stopped (restart=always overridden)")
    code, _ = curl_code(a.port, timeout=4)
    r.note(code != 200, "curl fails while httpd stopped",
           f"code={code}")
    # start again.
    ok, out = g.cmd("service start httpd", timeout=60)
    r.note(ok and b"httpd running" in out, "service start httpd")
    g.wait_for(b"HTTPD listening", 60)
    code, _ = curl_code(a.port)
    r.note(code == 200, "curl httpd after start", f"code={code}")
    # restart: new task id.
    ok, out1 = g.cmd("service status httpd")
    import re as _re
    m1 = _re.search(rb"httpd running[^\n]*restarts=(\d+)", out1)
    ok, out = g.cmd("service restart httpd", timeout=60)
    m2 = _re.search(rb"httpd running[^\n]*restarts=(\d+)", out)
    r.note(ok and b"httpd running" in out and m1 and m2
           and int(m2.group(1)) > int(m1.group(1)),
           "service restart httpd (restarts up)",
           f"restarts {m1.group(1) if m1 else b'?'} -> "
           f"{m2.group(1) if m2 else b'?'}")
    g.wait_for(b"HTTPD listening", 60)
    code, _ = curl_code(a.port)
    r.note(code == 200, "curl httpd after restart", f"code={code}")
    # disable/enable persist to the .svc file, no start/stop.
    ok, out = g.cmd("service disable httpd", timeout=60)
    r.note(ok and b"enabled=false" in out and b"running" in out,
           "service disable httpd (still running)")
    ok, out = g.cmd("cat /etc/services/httpd.svc")
    r.note(ok and b"enabled=false" in out and b"name=httpd" in out,
           "enabled=false persisted to httpd.svc")
    ok, out = g.cmd("service enable httpd", timeout=60)
    r.note(ok and b"enabled=true" in out, "service enable httpd")
    ok, out = g.cmd("cat /etc/services/httpd.svc")
    r.note(ok and b"enabled=true" in out,
           "enabled=true persisted to httpd.svc")
    # stop/start a second real service (cron).
    ok, out = g.cmd("service stop cron", timeout=60)
    r.note(ok and b"cron stopped" in out, "service stop cron")
    ok, out = g.cmd("service start cron", timeout=60)
    r.note(ok and b"cron running" in out, "service start cron")
    ok, out = g.cmd("service status nosuchsvc")
    r.note(ok and b"unknown service" in out,
           "service status unknown service errors")
    g.screenshot("group2-service")
    # Non-root cannot control services.
    ok, out = g.cmd("useradd alice secret1",
                    expect="created alice", timeout=180)
    r.note(ok, "useradd alice")
    g.wait_for(b"feros$ ", 60)
    g.cmd("exit", expect="FerOS login: ", timeout=60)
    g.send("alice")
    g.wait_for(b"Password: ", 30)
    g.send("secret1")
    ok = g.wait_for(b"Welcome, alice", 180)
    r.note(ok, "alice login")
    g.wait_for(b"feros$ ", 30)
    ok, out = g.cmd("service stop httpd")
    r.note(ok and b"root only" in out,
           "non-root service stop denied")
    g.wait_for(b"SSHD listening on 22", 120, whole=True)
    ok, out = g.cmd("service list")
    r.note(ok and b"httpd running" in out,
           "non-root service list allowed, httpd untouched")
    g.kill()
    save_log(g, "service")
    return r.summary("service")



def sc_dhcp(a):
    r = Results()
    g = Guest(a.kernel, a.disk, net="peer",
              peer_args=["--dhcp", "--lease", "20"],
              peer_log=f"{OUT}/dhcp-peer.log")
    boot_shell(g, r)
    ok, out = g.cmd("service list")
    r.note(ok and b"dhcp idle enabled=false" in out,
           "dhcp service present, disabled by default")
    ok, out = g.cmd("service start dhcp", timeout=60)
    r.note(ok and b"dhcp running" in out, "service start dhcp")
    ok = g.wait_for(b"DHCP ACK ip=10.0.2.99", 90)
    r.note(ok, "daemon acquired lease 10.0.2.99")
    ok = g.wait_for(b"lease=20", 30, whole=True)
    r.note(ok, "short lease=20 granted")
    ok, out = g.cmd("dhcp status")
    r.note(ok and b"ip=10.0.2.99" in out and b"source=dhcp" in out,
           "dhcp status shows DHCP config")
    # T1 = 10 guest-seconds: unicast renewal must happen and
    # be ACKed by the peer (ciaddr form), twice.
    ok = g.wait_for(b"DHCP RENEW sent", 180)
    r.note(ok, "renewal REQUEST sent at T1")
    ok = g.wait_for(b"DHCP lease renewed", 120)
    r.note(ok, "lease renewed (unicast ACK applied)")
    ok = g.wait_peer(b"DHCP RENEW ACK sent n=1", 30)
    r.note(ok, "peer ACKed renewal unicast to ciaddr")
    ok = g.wait_count(b"DHCP lease renewed", 2, 240)
    r.note(ok, "second renewal cycle completed")
    ok = g.wait_peer(b"DHCP RENEW ACK sent n=2", 30)
    r.note(ok, "peer ACKed second renewal")
    ok, out = g.cmd("dhcp status")
    r.note(ok and b"ip=10.0.2.99" in out,
           "address kept across renewals")
    g.screenshot("group2-dhcp")
    ok, out = g.cmd("service stop dhcp", timeout=60)
    r.note(ok and b"dhcp stopped" in out, "service stop dhcp")
    g.kill()
    save_log(g, "dhcp")
    return r.summary("dhcp")


def sc_slaac(a):
    r = Results()
    g = Guest(a.kernel, a.disk, net="peer",
              peer_args=["--ra", "--ipv6-global-probe",
                         "--delay", "45"],
              peer_log=f"{OUT}/slaac-peer.log")
    boot_shell(g, r)
    ok, out = g.cmd("dhcp status")
    r.note(ok and b"global=none" in out,
           "no global address before RA")
    ok, out = g.cmd("dhcp rs", timeout=60)
    r.note(ok and b"router solicitation sent" in out,
           "router solicitation sent")
    ok = g.wait_for(b"SLAAC global address configured", 60,
                    whole=True)
    r.note(ok, "kernel configured SLAAC global from RA")
    ok = g.wait_peer(b"IPV6 RS RECEIVED", 30)
    r.note(ok, "peer received RS")
    ok = g.wait_peer(b"IPV6 RA sent", 30)
    r.note(ok, "peer sent RA 2001:db8:1::/64")
    ok, out = g.cmd("dhcp status")
    r.note(ok and b"global=2001:db8:1:0:5054:ff:fe12:3456" in out,
           "dhcp status shows global 2001:db8:1::5054:ff:fe12:3456",
           out.decode(errors="replace").replace("\r", "")[:200])
    r.note(b"gw=fe80:0:0:0:5054:ff:fe12:3457" in out,
           "default router is RA source link-local")
    # v6test: guest-initiated global UDP/ICMP, then serve
    # peer probes to the global address (NA/echo/UDP/TCP).
    g.cmd("fw allow udp 9111", expect="rules loaded", timeout=60)
    g.cmd("fw allow tcp 9110", expect="rules loaded", timeout=60)
    g.send("v6test global 90")
    ok = g.wait_for(b"V6 global 2001:db8:1", 120)
    r.note(ok, "v6test sees global address")
    ok = g.wait_for(b"V6 UDP global OK", 120)
    r.note(ok, "guest UDP to host global 2001:db8:1::1")
    ok = g.wait_for(b"V6 ICMP6 global OK", 120)
    r.note(ok, "guest ICMPv6 echo to host global")
    ok = g.wait_for(b"V6 serving", 60)
    r.note(ok, "v6test serving probes")
    ok = g.wait_peer(b"IPV6-GLOBAL-PROBE: done", 180)
    r.note(ok, "global probe finished")
    r.note(b"na=True" in g.peer_buf, "NA for global address")
    r.note(b"echo=True" in g.peer_buf,
           "echo reply from global address")
    r.note(b"udp=True" in g.peer_buf,
           "UDP echo over global address")
    r.note(b"tcp_echo=True" in g.peer_buf,
           "TCP echo over global address")
    g.screenshot("group2-slaac")
    g.kill()
    save_log(g, "slaac")
    return r.summary("slaac")


def sc_pkg(a):
    r = Results()
    g = Guest(a.kernel, a.disk, net="none")
    boot_shell(g, r)
    ok, out = g.cmd("ferra-pkg install /root/bigpkg.ferpkg",
                    timeout=120)
    r.note(ok and b"signature OK" in out
           and b"installed bigpkg 1.0" in out,
           "signed >24KiB bundle installs, signature verified")
    ok, out = g.cmd("cat /usr/share/bigpkg/data.txt")
    r.note(ok and b"BIGPKG-DATA" in out, "big payload file present")
    ok, out = g.cmd("ferra-pkg list")
    r.note(ok and b"bigpkg" in out, "ferra-pkg list shows bigpkg")
    ok, out = g.cmd("ferra-pkg install /root/badpkg.ferpkg",
                    timeout=120)
    r.note(ok and b"signature verification failed" in out,
           "bad signature rejected")
    ok, out = g.cmd("cat /usr/share/badpkg/data.txt")
    r.note(ok and b"BADPKG-DATA" not in out,
           "bad-signature payload not installed")
    ok, out = g.cmd("ferra-pkg install /root/plainpkg.ferpkg",
                    timeout=120)
    r.note(ok and b"unsigned bundle" in out
           and b"installed plainpkg" in out,
           "unsigned bundle installs with warning (default)")
    g.cmd("sh", "feros# ")
    g.cmd("echo 1 > /etc/ferra-pkg/require-signature", "feros# ")
    g.cmd("exit")
    ok, out = g.cmd("ferra-pkg install /root/plainpkg.ferpkg",
                    timeout=120)
    r.note(ok and b"unsigned bundle rejected" in out,
           "unsigned rejected under require-signature")
    ok, out = g.cmd("ferra-pkg install /root/bigpkg.ferpkg",
                    timeout=120)
    r.note(ok and b"signature OK" in out,
           "signed still installs under require-signature")
    ok, out = g.cmd("ferra-pkg update")
    r.note(ok and b"registry index: 1 packages" in out
           and b"regpkg" in out, "ferra-pkg update lists index")
    ok, out = g.cmd("ferra-pkg search reg")
    r.note(ok and b"regpkg 2.0" in out, "ferra-pkg search finds regpkg")
    ok, out = g.cmd("ferra-pkg search nosuch")
    r.note(ok and b"no matches" in out, "search no matches")
    ok, out = g.cmd("ferra-pkg install regpkg", timeout=120)
    r.note(ok and b"registry bundle hash OK" in out
           and b"signature OK" in out
           and b"installed regpkg 2.0" in out,
           "install by name via registry (hash+signature)")
    ok, out = g.cmd("cat /usr/share/regpkg/data.txt")
    r.note(ok and b"REGPKG-DATA" in out, "registry payload present")
    ok, out = g.cmd("ferra-pkg install nosuchpkg")
    r.note(ok and b"not in registry" in out,
           "install unknown name errors")
    g.screenshot("group2-pkg")
    g.kill()
    save_log(g, "pkg")
    return r.summary("pkg")



def sc_ssh(a):
    """SSH PTY + publickey + SFTP with real OpenSSH (Group 2).
    Keys are generated by gate_ssh in build/group2/ssh/."""
    import hashlib, pty as pty_mod, fcntl, termios, struct
    r = Results()
    sshdir = f"{OUT}/ssh"
    key = f"{sshdir}/id_ecdsa"
    badkey = f"{sshdir}/bad_ecdsa"
    publine = open(key + ".pub").read().strip()
    known = f"{sshdir}/known_hosts"
    if os.path.exists(known):
        os.unlink(known)
    g = Guest(a.kernel, a.disk, fwd=[(a.port, 22)],
              extra=["-cpu", "qemu64,+rdrand"])
    boot_shell(g, r)
    listening = [0]

    def wait_sshd():
        listening[0] += 1
        return g.wait_count(b"SSHD listening on 22",
                            listening[0], 240)

    r.note(wait_sshd(), "sshd listening on 22")
    ok, out = g.cmd("useradd alice secret1",
                    expect="created alice", timeout=180)
    r.note(ok, "useradd alice")
    g.wait_for(b"feros$ ", 60)
    ok, out = g.cmd("cat /home/alice/.ssh/authorized_keys")
    r.note(b"ecdsa-sha2-nistp256" in out,
           "authorized_keys seeded for alice")

    base = ["-o", "StrictHostKeyChecking=no",
            "-o", f"UserKnownHostsFile={known}",
            "-o", "ConnectTimeout=120", "-p", str(a.port)]
    # sftp/scp take -P for the port
    base_p = base[:-2] + ["-P", str(a.port)]
    keyopts = ["-i", key, "-o", "IdentitiesOnly=yes",
               "-o", "BatchMode=yes",
               "-o", "PreferredAuthentications=publickey"]

    def run_host(cmd, timeout=600, env=None):
        e = dict(os.environ)
        if env:
            e.update(env)
        try:
            p = subprocess.run(cmd, capture_output=True,
                               timeout=timeout, env=e)
            return p.returncode, p.stdout + p.stderr
        except subprocess.TimeoutExpired as ex:
            return -99, (ex.stdout or b"") + b" TIMEOUT"

    def ssh_key(remote, k=None):
        rc, out = run_host(["ssh"] + base + (k or keyopts)
                           + ["alice@127.0.0.1", remote])
        wait_sshd()
        return rc, out

    # publickey exec on the real /bin/sh, clean output
    rc, out = ssh_key("echo SSH-KEY-OK")
    r.note(rc == 0 and b"SSH-KEY-OK" in out
           and b"FerOS shell" not in out,
           "pubkey exec echo (no shell banner)",
           out[:160].decode(errors="replace"))
    rc, out = ssh_key("id")
    r.note(rc == 0 and b"uid=1000" in out,
           "pubkey exec id shows uid=1000",
           out[:160].decode(errors="replace"))
    rc, out = ssh_key("nosuchcmd-xyz")
    r.note(rc == 127, "exec unknown command exit-status 127",
           f"rc={rc}")
    rc, out = ssh_key("echo SHOULD-NOT", k=[
        "-i", badkey, "-o", "IdentitiesOnly=yes",
        "-o", "BatchMode=yes",
        "-o", "PreferredAuthentications=publickey"])
    r.note(rc != 0 and b"SHOULD-NOT" not in out,
           "unauthorized key rejected", f"rc={rc}")
    # password auth still works
    askpass = f"{sshdir}/askpass.sh"
    with open(askpass, "w") as f:
        f.write("#!/bin/sh\necho secret1\n")
    os.chmod(askpass, 0o700)
    rc, out = run_host(
        ["ssh"] + base + ["-o", "PreferredAuthentications=password",
                          "-o", "PubkeyAuthentication=no",
                          "-o", "NumberOfPasswordPrompts=1",
                          "alice@127.0.0.1", "echo SSH-PW-OK"],
        env={"SSH_ASKPASS": askpass,
             "SSH_ASKPASS_REQUIRE": "force", "DISPLAY": ":0"})
    wait_sshd()
    r.note(rc == 0 and b"SSH-PW-OK" in out,
           "password exec still works",
           out[:160].decode(errors="replace"))

    # PTY session: prompt, echo, stty size, window-change,
    # Ctrl-C interrupts a foreground job, clean exit.
    master, slave = pty_mod.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ,
                struct.pack("HHHH", 24, 80, 0, 0))
    proc = subprocess.Popen(
        ["ssh", "-tt"] + base + keyopts + ["alice@127.0.0.1"],
        stdin=slave, stdout=slave, stderr=slave,
        close_fds=True)
    os.close(slave)
    buf = b""

    def pty_read_until(needle, timeout=360):
        nonlocal buf
        end = time.time() + timeout
        while needle not in buf and time.time() < end:
            rl, _, _ = select.select([master], [], [], 0.5)
            if rl:
                try:
                    chunk = os.read(master, 65536)
                except OSError:
                    break
                if not chunk:
                    break
                buf += chunk
        return needle in buf

    ok = pty_read_until(b"feros$ ")
    r.note(ok, "pty shell prompt", buf[-160:].decode(errors="replace"))
    os.write(master, b"echo PTY-OK\r")
    ok = pty_read_until(b"PTY-OK\r\nferos$ ")
    r.note(ok and buf.count(b"echo PTY-OK") >= 1,
           "pty echo + command output")
    os.write(master, b"stty size\r")
    ok = pty_read_until(b"24 80")
    r.note(ok, "pty winsize 24 80 from pty-req")
    fcntl.ioctl(master, termios.TIOCSWINSZ,
                struct.pack("HHHH", 40, 100, 0, 0))
    # ssh has no controlling tty here, so no SIGWINCH is
    # delivered automatically; send it explicitly.
    import signal as _signal
    os.kill(proc.pid, _signal.SIGWINCH)
    time.sleep(1)
    mark = len(buf)
    os.write(master, b"stty size\r")
    ok = pty_read_until(b"40 100")
    r.note(ok, "window-change updates winsize to 40 100",
           buf[mark:][-160:].decode(errors="replace"))
    os.write(master, b"burn cpu 60\r")
    time.sleep(3)
    os.write(master, b"\x03")
    ok = pty_read_until(b"^C", 60)
    r.note(ok, "pty Ctrl-C echoes ^C")
    os.write(master, b"echo AFTER-INT\r")
    ok = pty_read_until(b"AFTER-INT\r\nferos$ ", 120)
    r.note(ok, "shell responsive after Ctrl-C")
    os.write(master, b"exit\r")
    try:
        rc = proc.wait(timeout=120)
    except subprocess.TimeoutExpired:
        proc.kill()
        rc = -99
    os.close(master)
    wait_sshd()
    r.note(rc == 0, "pty session exits 0", f"rc={rc}")

    # SFTP: put/get 32 KiB (window + seek offsets), ls,
    # mkdir/rename/chmod/rm/rmdir, missing file errors.
    payload = bytes((i * 7 + 13) % 256 for i in range(32 * 1024))
    up = f"{sshdir}/up.bin"
    down = f"{sshdir}/down.bin"
    open(up, "wb").write(payload)
    batch = (f"put {up} big.bin\n"
             f"get big.bin {down}\n"
             "ls\n"
             "mkdir sub\n"
             "rename big.bin sub/moved.bin\n"
             "ls sub\n"
             "chmod 600 sub/moved.bin\n"
             "rm sub/moved.bin\n"
             "rmdir sub\n")
    p = subprocess.run(
        ["sftp"] + base_p + keyopts + ["-b", "-", "alice@127.0.0.1"],
        input=batch.encode(), capture_output=True, timeout=1800)
    wait_sshd()
    out = p.stdout + p.stderr
    same = (os.path.exists(down)
            and hashlib.sha256(open(down, "rb").read()).hexdigest()
            == hashlib.sha256(payload).hexdigest())
    r.note(p.returncode == 0 and same,
           "sftp put/get 32 KiB byte-identical",
           f"rc={p.returncode} " + out[-200:].decode(errors="replace"))
    r.note(b"big.bin" in out and b"moved.bin" in out,
           "sftp ls + rename visible")
    p = subprocess.run(
        ["sftp"] + base_p + keyopts + ["-b", "-", "alice@127.0.0.1"],
        input=b"get nosuch.bin /tmp/x\n",
        capture_output=True, timeout=600)
    wait_sshd()
    r.note(p.returncode != 0, "sftp get missing file fails",
           f"rc={p.returncode}")
    # scp (SFTP protocol) round-trip
    small = f"{sshdir}/small.txt"
    open(small, "w").write("SCP-OK\n")
    rc, out = run_host(
        ["scp"] + base_p + keyopts
        + [small, "alice@127.0.0.1:small.txt"], timeout=600)
    wait_sshd()
    back = f"{sshdir}/small-back.txt"
    rc2, out2 = run_host(
        ["scp"] + base_p + keyopts
        + ["alice@127.0.0.1:small.txt", back], timeout=600)
    wait_sshd()
    r.note(rc == 0 and rc2 == 0 and os.path.exists(back)
           and open(back).read() == "SCP-OK\n",
           "scp put/get round-trip", f"rc={rc}/{rc2}")
    print("SERIAL TAIL:", g.buf.decode(errors="replace")
          .splitlines()[-15:], flush=True)
    ok, out = g.cmd("cat /var/log/auth.log", timeout=60)
    r.note(b"ok 10.0.2.2 alice" in out,
           "auth.log records successful logins")
    # halt with users present respawns login (documented, see
    # sc_argon); just kill QEMU like the other scenarios.
    g.kill()
    save_log(g, "ssh")
    return r.summary("ssh")


def sc_ab(a):
    """A/B bootloader gate: GRUB (ISO) selects the kernel slot
    from a boot.conf mirror on the boot filesystem and passes
    feros.slot= on the Multiboot2 cmdline. The host only syncs
    the mirror from FerFS /boot/boot.conf between boots (FerOS
    cannot write ISO9660 yet); it never chooses the slot.
    Flow: install+activate B, GRUB boots B, arm fail-next, GRUB
    boots B and it fails (tries=1), GRUB rolls back to A and the
    kernel confirms fallback (active=a)."""
    import struct, subprocess as sp
    r = Results()
    ksize = os.path.getsize(a.kernel)
    nchunks = (ksize + 130047) // 130048
    chunks = " ".join(f"/home/kb{i}" for i in range(nchunks))

    def boot_conf_bytes():
        img = open(a.disk, "rb").read()
        def inode(n):
            off = 512 + n * 64
            return (img[off], struct.unpack_from("<Q", img, off + 8)[0],
                    struct.unpack_from("<10I", img, off + 16))
        def lookup(dir_ino, name):
            _t, size, direct = inode(dir_ino)
            for b in range(size // 512):
                sec = direct[b]
                for e in range(8):
                    off = sec * 512 + e * 64
                    nm = bytes(img[off:off+48]).split(b"\0")[0]
                    ino = struct.unpack_from("<I", img, off + 48)[0]
                    if ino and nm == name:
                        return ino
            return None
        conf = lookup(lookup(0, b"boot"), b"boot.conf")
        _t, _s, direct = inode(conf)
        i = direct[0] * 512
        return bytes(img[i:i+128])

    def make_iso():
        conf = boot_conf_bytes()
        open(f"{OUT}/boot.conf", "wb").write(conf)
        img = open(a.disk, "rb").read()
        for slot, base in (("a", 16384), ("b", 18432)):
            open(f"{OUT}/feros-{slot}.elf", "wb").write(
                img[base*512:base*512+ksize])
        sp.run(["./scripts/make-iso.sh", a.kernel, f"{OUT}/ab.iso",
                f"{OUT}/feros-a.elf", f"{OUT}/feros-b.elf",
                f"{OUT}/boot.conf"], check=True,
               stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        return conf[:25]

    # Boot 1 (QEMU -kernel): install both slots, activate B.
    g = Guest(a.kernel, a.disk)
    boot_shell(g, r)
    ok, out = g.cmd(f"ferra-pkg kernel-install a {chunks}",
                    "feros$ ", 120)
    r.note(ok and b"slot a" in out, "kernel-install slot a")
    ok, out = g.cmd(f"ferra-pkg kernel-install b {chunks}",
                    "feros$ ", 120)
    r.note(ok and b"slot b" in out, "kernel-install slot b")
    ok, out = g.cmd("ferra-pkg kernel-activate b", "feros$ ", 30)
    r.note(ok and b"active slot set" in out, "kernel-activate b")
    rc = g.halt()
    r.note(rc == 33, "boot1 halt -> exit 33", f"exit={rc}")
    conf = make_iso()
    import hashlib
    kh = hashlib.sha256(open(a.kernel, "rb").read()).hexdigest()
    for slot in ("a", "b"):
        sh = hashlib.sha256(
            open(f"{OUT}/feros-{slot}.elf", "rb").read()).hexdigest()
        r.note(sh == kh, f"slot {slot} ELF byte-identical to kernel")
    r.note(conf.startswith(b"active=b"),
           "boot.conf mirror active=b", conf.decode(errors="replace").strip())

    # Boot 2 (GRUB ISO): GRUB must select B from boot.conf.
    g = Guest(None, a.disk, iso=f"{OUT}/ab.iso")
    ok = g.wait_for(b"A/B: booted slot b (active=b)", 120, whole=True)
    r.note(ok, "GRUB selected slot b (cmdline feros.slot=b)")
    if not ok:
        g.kill(); save_log(g, "ab"); return r.summary("ab")
    boot_shell(g, r, "shell prompt on slot b")
    ok, out = g.cmd("ferra-pkg kernel-fail-next", "feros$ ", 30)
    r.note(ok and b"next boot will fail" in out, "kernel-fail-next armed")
    rc = g.halt()
    r.note(rc == 33, "boot2 halt -> exit 33", f"exit={rc}")
    make_iso()

    # Boot 3 (GRUB ISO): B again, simulated failure, tries=1.
    g = Guest(None, a.disk, iso=f"{OUT}/ab.iso")
    ok = g.wait_for(b"A/B: simulated boot failure on slot b (tries=1)",
                    120, whole=True)
    r.note(ok, "failed boot on b increments tries")
    end = time.time() + 60
    while time.time() < end and g.p.poll() is None:
        g.pump(0.5)
    r.note(g.p.poll() is not None, "failed boot exits QEMU",
           f"exit={g.p.poll()}")
    if g.p.poll() is None:
        g.kill()
    conf = make_iso()
    r.note(conf.startswith(b"active=b") and b"tries=1" in conf,
           "boot.conf shows active=b tries=1",
           conf.decode(errors="replace").strip())

    # Boot 4 (GRUB ISO): tries>=1 -> GRUB rolls back to A;
    # kernel confirms fallback and resets active=a.
    g = Guest(None, a.disk, iso=f"{OUT}/ab.iso")
    ok = g.wait_for(
        b"A/B fallback: slot b failed, falling back to slot a",
        120, whole=True)
    r.note(ok, "GRUB rolled back to slot a, kernel confirms fallback")
    if not ok:
        g.kill(); save_log(g, "ab"); return r.summary("ab")
    boot_shell(g, r, "shell prompt after rollback")
    ok, out = g.cmd("ferra-pkg kernel-status", "feros$ ", 30)
    r.note(ok and b"active=a" in out, "kernel-status active=a after rollback")
    rc = g.halt()
    r.note(rc == 33, "boot4 halt -> exit 33", f"exit={rc}")
    conf = boot_conf_bytes()[:25]
    r.note(conf.startswith(b"active=a") and b"tries=0" in conf,
           "boot.conf reset active=a tries=0",
           conf.decode(errors="replace").strip())
    save_log(g, "ab")
    return r.summary("ab")


def sc_acme(a):
    """ACME gate: /bin/acme against a local mock ACME directory
    (tests/host/acme-mock.py) serving a Let's-Encrypt-shaped
    P-384 chain (P-384 root pinned, P-384 intermediate,
    SHA-384 signatures; JWS/nonce/http-01/CSR verified
    host-side). Runs: expired leaf rejected, P-384 leaf
    handshake (CertificateVerify ecdsa_secp384r1_sha384)
    accepted, wrong pinned root rejected, then
    `acme renew` with a 10-day installed cert re-issues
    (P-256 leaf), installs the daily crontab entry, and a
    second `acme renew` reports not-due. Real Let's Encrypt
    remains unverified (needs a public domain; PHASE-D.md)."""
    import subprocess as sp, threading
    r = Results()
    work = f"{OUT}/acme"

    def start_mock(port, cert, key, extra=()):
        mock = sp.Popen(
            [sys.executable, "tests/host/acme-mock.py",
             "--port", str(port), "--http-port", str(a.port),
             "--cert", f"{work}/{cert}",
             "--key", f"{work}/{key}",
             "--ca-pem", f"{work}/intermediate.pem",
             "--ca-key", f"{work}/intermediate.key",
             "--chain-pem", f"{work}/ca.pem",
             "--workdir", work] + list(extra),
            stdout=sp.PIPE, stderr=sp.STDOUT)
        log = []
        def reader():
            for line in mock.stdout:
                log.append(line.decode(errors="replace").strip())
        threading.Thread(target=reader, daemon=True).start()
        time.sleep(1.5)
        return mock, log

    def stop_mock(mock):
        mock.terminate()
        try:
            mock.wait(timeout=5)
        except Exception:
            mock.kill()

    g = Guest(a.kernel, a.disk, fwd=[(a.port, 80)])
    boot_shell(g, r)
    # Expired leaf: chain is otherwise valid P-384.
    mock, _log = start_mock(18444, "expired-chain.pem",
                            "expired.key")
    try:
        ok, out = g.cmd("acme /etc/acme/acme-expired.conf",
                        "feros$ ", 300)
        r.note(ok and b"ACME FAIL" in out
               and b"outside validity window" in out,
               "expired P-384-chain leaf rejected",
               out[-160:].decode(errors="replace").strip())
    finally:
        stop_mock(mock)
    # P-384 leaf: one full handshake (chain + CertificateVerify
    # ecdsa_secp384r1_sha384) against a directory-only mock;
    # reaching "directory lacks" proves the handshake passed.
    mock, _log = start_mock(18445, "server384-chain.pem",
                            "server384.key",
                            extra=("--directory-only",))
    try:
        ok, out = g.cmd("acme /etc/acme/acme-p384.conf",
                        "feros$ ", 600)
        r.note(ok and b"ACME CA validation ok" in out
               and b"directory lacks" in out
               and b"CertificateVerify" not in out,
               "P-384 leaf chain + CertificateVerify accepted",
               out[-160:].decode(errors="replace").strip())
    finally:
        stop_mock(mock)
    # Main mock: P-256 leaf under P-384 intermediate/root.
    mock, mock_log = start_mock(18443, "server-chain.pem",
                                "server.key")
    try:
        ok, out = g.cmd("acme /etc/acme/acme-bad.conf",
                        "feros$ ", 600)
        r.note(ok and b"ACME FAIL" in out
               and b"certificate signature" in out,
               "wrong pinned P-384 root rejected",
               out[-160:].decode(errors="replace").strip())
        # 9 child handshakes, each with two P-384 chain
        # verifies + X25519 + JWS sign under QEMU TCG:
        # measured ~30 min on a contended host.
        ok, out = g.cmd("acme renew",
                        "feros$ ", 3600)
        for needle, name in [
                (b"ACME renew due (cert expires in",
                 "renew due (10-day cert)"),
                (b"ACME CA validation ok",
                 "P-384 chain validation ok"),
                (b"ACME directory ok", "directory fetched"),
                (b"ACME account ok", "account created (JWS)"),
                (b"ACME order ok", "order created"),
                (b"ACME http-01 challenge file written",
                 "http-01 file written"),
                (b"ACME authorization valid",
                 "authorization valid"),
                (b"ACME certificate installed for example.test",
                 "certificate installed"),
                (b"ACME renewal cron entry installed",
                 "renewal cron entry installed")]:
            r.note(ok and needle in out, name)
        if not ok or b"ACME certificate installed" not in out:
            print("ACME OUT TAIL:",
                  out[-600:].decode(errors="replace"), flush=True)
        ok, out = g.cmd("acme renew",
                        "feros$ ", 120)
        r.note(ok and b"ACME renew not due" in out,
               "renew not due after re-issue (90-day cert)",
               out[-160:].decode(errors="replace").strip())
        r.note(ok and b"cron entry already present" in out,
               "cron entry idempotent on second renew")
        ok, out = g.cmd("cat /etc/crontab", "feros$ ", 60)
        r.note(ok and b"17 3 * * * root acme renew" in out,
               "crontab has daily acme renew entry",
               out[-160:].decode(errors="replace").strip())
        ok, out = g.cmd("cat /etc/acme/cert.pem", "feros$ ", 60)
        r.note(ok and b"BEGIN CERTIFICATE" in out,
               "cert.pem on guest")
        ok, out = g.cmd("ls /etc/https", "feros$ ", 60)
        r.note(ok and b"cert.der" in out and b"key.bin" in out,
               "cert.der + key.bin installed for httpsd",
               out[-120:].decode(errors="replace").strip())
        rc = g.halt()
        r.note(rc == 33, "halt -> exit 33", f"exit={rc}")
        save_log(g, "acme")
    finally:
        stop_mock(mock)
    time.sleep(0.5)
    log = "\n".join(mock_log)
    print("MOCK LOG:", log, flush=True)
    for needle, name in [
            ("account created", "mock verified account JWS"),
            ("order created domain=example.test", "mock saw order"),
            ("http-01 key authorization verified",
             "mock fetched + verified http-01"),
            ("csr verify rc=0", "mock verified CSR signature"),
            ("certificate issued for example.test",
             "mock intermediate issued certificate"),
            ("certificate downloaded", "mock served certificate")]:
        r.note(needle in log, name)
    r.note("REJECTED" not in log and "mismatch" not in log,
           "no JWS/http-01 rejections")
    # Host-side chain check of the issued leaf (P-256 leaf,
    # SHA-384 signature by the P-384 intermediate).
    v = sp.run(["openssl", "verify", "-CAfile", f"{work}/ca.pem",
                "-untrusted", f"{work}/intermediate.pem",
                f"{work}/leaf.pem"], capture_output=True, text=True)
    r.note(v.returncode == 0 and "OK" in v.stdout,
           "issued leaf verifies to P-384 root", v.stdout.strip())
    v = sp.run(["openssl", "x509", "-in", f"{work}/leaf.pem",
                "-noout", "-ext", "subjectAltName"],
               capture_output=True, text=True)
    r.note("example.test" in v.stdout, "issued leaf SAN example.test",
           v.stdout.strip())
    return r.summary("acme")

SCENARIOS = {"argon": sc_argon, "service": sc_service,
             "dhcp": sc_dhcp, "slaac": sc_slaac, "pkg": sc_pkg, "ssh": sc_ssh, "ab": sc_ab, "acme": sc_acme}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("scenario")
    ap.add_argument("--kernel", default="build/feros.elf")
    ap.add_argument("--disk", default="build/group2/disk.img")
    ap.add_argument("--port", type=int, default=18100)
    ap.add_argument("--iso", default=None)
    a = ap.parse_args()
    fn = SCENARIOS.get(a.scenario)
    if fn is None:
        print(f"unknown scenario {a.scenario}")
        return 2
    return fn(a)


if __name__ == "__main__":
    sys.exit(main())
