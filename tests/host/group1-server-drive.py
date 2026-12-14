#!/usr/bin/env python3
"""group1-server-drive.py — QEMU gate for Group 1 (Desktop &
input) server-side items: permission defaults + sticky /tmp,
rename/mv/rm/mkdir, SYS_STATS via top (once + interactive q/k
with permission checks), burn cpu/mem visibility, shell job
control (bg/fg/jobs, Ctrl-Z stop, Ctrl-C interrupt over the
serial PTY). Fresh Server image, console setup, alice + bob.
Log lands in build/group1/server.log. Exit 0 iff all pass."""
import os, re, select, subprocess, sys, time

QEMU = os.environ.get("QEMU", "qemu-system-x86_64")
OUT = "build/group1"


class Results:
    def __init__(self):
        self.items = []

    def note(self, ok, name, detail=""):
        self.items.append(bool(ok))
        print(f"{'PASS' if ok else 'FAIL'} {name}"
              + (f" — {detail}" if detail else ""), flush=True)

    def summary(self, label):
        n = sum(1 for x in self.items if x)
        print(f"group1-server-drive {label}: {n}/{len(self.items)} passed")
        return 0 if n == len(self.items) and self.items else 1


class Guest:
    def __init__(self, kernel, disk):
        os.makedirs(OUT, exist_ok=True)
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

    def wait_for(self, text, timeout=120):
        end = time.time() + timeout
        needle = text.encode()
        while time.time() < end:
            idx = self.buf.find(needle, self.pos)
            if idx >= 0:
                self.pos = idx + len(needle)
                return True
            r, _, _ = select.select([self.p.stdout], [], [], 0.5)
            if r:
                chunk = os.read(self.p.stdout.fileno(), 65536)
                if not chunk:
                    break
                self.buf += chunk
            if self.p.poll() is not None:
                break
        return False

    def send(self, line):
        self.p.stdin.write((line + "\n").encode())
        self.p.stdin.flush()
        time.sleep(0.3)

    def send_raw(self, data):
        self.p.stdin.write(data)
        self.p.stdin.flush()
        time.sleep(0.3)

    def cmd(self, line, prompt="feros$ ", timeout=120):
        """Run a shell command, wait for the next prompt, return
        the output slice between the command and the prompt."""
        start = len(self.buf)
        self.send(line)
        ok = self.wait_for(prompt, timeout)
        return ok, self.buf[start:]

    def close(self):
        with open(f"{OUT}/server.log", "wb") as f:
            f.write(self.buf)
        if self.p.poll() is None:
            self.p.kill()
            self.p.wait()


def login(r, g, user, password, prompt):
    r.note(g.wait_for("FerOS login: ", 180), f"login prompt ({user})")
    g.send(user)
    r.note(g.wait_for("Password: ", 60), f"password prompt ({user})")
    g.send(password)
    r.note(g.wait_for(prompt, 120), f"shell prompt ({user})")


def main():
    kernel = sys.argv[1] if len(sys.argv) > 1 else \
        "build/feros-server.elf"
    disk = sys.argv[2] if len(sys.argv) > 2 else \
        "build/feros-server.img"
    r = Results()
    g = Guest(kernel, disk)
    try:
        # Fresh image: console setup (DHCP default choice 1).
        r.note(g.wait_for("FerOS first-time setup", 180),
               "console setup on fresh Server image")
        g.wait_for("Root password: "); g.send("rootpass1")
        g.wait_for("Confirm password: "); g.send("rootpass1")
        g.wait_for("Username for the first user: "); g.send("alice")
        g.wait_for("User password: "); g.send("secret1")
        g.wait_for("Confirm password: "); g.send("secret1")
        g.wait_for("Hostname [feros]: "); g.send("")
        g.wait_for("Choice [1]: "); g.send("")
        login(r, g, "alice", "secret1", "feros$ ")

        # --- Permission defaults (stat builtin) ---
        for path, want in [("/home/alice", "mode=0700"),
                           ("/root", "mode=0700"),
                           ("/tmp", "mode=1777"),
                           ("/etc/shadow", "mode=0600"),
                           ("/etc/passwd", "mode=0644"),
                           ("/etc", "mode=0755"),
                           ("/bin/top", "mode=0755"),
                           ("/bin/sh", "mode=0755")]:
            ok, out = g.cmd(f"stat {path}")
            r.note(ok and want.encode() in out, f"stat {path} {want}",
                   out.decode(errors="replace").strip().splitlines()[-2]
                   if out.strip() else "")
        ok, out = g.cmd("stat /www/index.html")
        r.note(ok and b"uid=0" in out and b"mode=0644" in out,
               "web root root-owned 0644 (www read-only)")
        ok, out = g.cmd("ls /home/alice")
        r.note(ok and b"Desktop" not in out,
               "Server edition: no ~/Desktop pinned folder")
        ok, out = g.cmd("cat /etc/shadow")
        r.note(ok and b"alice" not in out,
               "alice cannot read /etc/shadow")

        # --- mkdir / rename / rm ---
        ok, out = g.cmd("mkdir /home/alice/work")
        r.note(ok and b"failed" not in out, "mkdir work")
        ok, out = g.cmd("echo hello-group1 > /home/alice/work/a.txt")
        r.note(ok, "create a.txt via redirect")
        ok, out = g.cmd("mv /home/alice/work/a.txt /home/alice/work/b.txt")
        r.note(ok and b"failed" not in out, "mv rename a.txt -> b.txt")
        ok, out = g.cmd("cat /home/alice/work/b.txt")
        r.note(ok and b"hello-group1" in out, "renamed file content")
        ok, out = g.cmd("rm /home/alice/work/b.txt")
        r.note(ok and b"failed" not in out, "rm b.txt")
        ok, out = g.cmd("ls /home/alice/work")
        r.note(ok and b"b.txt" not in out, "b.txt gone after rm")

        # --- top --once + burn visibility ---
        ok, out = g.cmd("top --once")
        r.note(ok and b"uptime" in out and b"RAM" in out
               and b"kernel" in out and b"COMMAND" in out,
               "top --once header + kernel row")
        ok, out = g.cmd("burn cpu 300 &")
        m = re.search(rb"task=(\d+)", out)
        r.note(ok and m is not None, "burn cpu backgrounded",
               out.decode(errors="replace").strip()[-60:])
        burn_pid = m.group(1).decode() if m else "0"
        time.sleep(3)
        ok, out = g.cmd("burn mem 4 300 &")
        m2 = re.search(rb"task=(\d+)", out)
        r.note(ok and m2 is not None, "burn mem backgrounded")
        mem_pid = m2.group(1).decode() if m2 else "0"
        time.sleep(3)
        ok, out = g.cmd("top --once")
        lines = out.decode(errors="replace").splitlines()
        burn_rows = [ln for ln in lines if ln.strip().endswith("burn")]
        r.note(len(burn_rows) >= 2, "top shows both burn processes",
               "; ".join(burn_rows))
        # CPU burner: high CPU ticks.  Mem burner: >= 8MiB res.
        cpu_ticks = []
        res_kib = []
        for ln in burn_rows:
            f = ln.split()
            if len(f) >= 8:
                cpu_ticks.append(int(f[4]))
                res_kib.append(int(f[6]))
        r.note(cpu_ticks and max(cpu_ticks) >= 50,
               "cpu burner accumulated CPU ticks", str(cpu_ticks))
        r.note(res_kib and max(res_kib) >= 8192,
               "mem burner resident >= 8 MiB", str(res_kib))

        # --- jobs / fg / Ctrl-Z / bg / Ctrl-C ---
        ok, out = g.cmd("jobs")
        r.note(ok and b"burn" in out, "jobs lists background burns")
        g.send("burn cpu 20")
        time.sleep(2)
        g.send_raw(b"\x1a")  # Ctrl-Z
        r.note(g.wait_for("stopped", 30), "Ctrl-Z stops foreground burn")
        r.note(g.wait_for("feros$ ", 30), "prompt after Ctrl-Z")
        ok, out = g.cmd("jobs")
        r.note(ok and b"stopped" in out, "jobs shows stopped job")
        # fg the stopped job (last job number), then Ctrl-C it.
        jm = re.findall(rb"\[(\d+)\][^\n]*stopped", out)
        job_no = jm[-1].decode() if jm else "1"
        g.send(f"fg {job_no}")
        time.sleep(2)
        g.send_raw(b"\x03")  # Ctrl-C
        r.note(g.wait_for("feros$ ", 30),
               "Ctrl-C interrupts foregrounded burn, prompt returns")

        # --- top interactive: k kill own, permission, q quit ---
        g.send("top")
        r.note(g.wait_for("COMMAND", 30), "interactive top table")
        g.send_raw(b"k")
        r.note(g.wait_for("kill pid:", 30), "top k prompt")
        g.send(burn_pid)
        r.note(g.wait_for(f"killed {burn_pid}", 30),
               "top k kills own burn")
        g.send_raw(b"k")
        g.wait_for("kill pid:", 30)
        g.send("1")  # a root-owned service/kernel task
        r.note(g.wait_for("kill failed", 30),
               "top k root task refused (permission)")
        g.send_raw(b"q")
        r.note(g.wait_for("feros$ ", 30), "top q quits to prompt")
        ok, out = g.cmd(f"kill {mem_pid}")
        r.note(ok and b"failed" not in out, "kill mem burner")

        # --- sticky /tmp: bob cannot delete alice's file ---
        ok, out = g.cmd("echo sticky-test > /tmp/alice-file.txt")
        r.note(ok, "alice creates /tmp/alice-file.txt")
        g.send("exit")
        login(r, g, "root", "rootpass1", "feros# ")
        ok, out = g.cmd("useradd bob secret2", prompt="feros# ",
                        timeout=120)
        r.note(ok and b"created bob" in out, "useradd bob")
        ok, out = g.cmd("stat /home/bob", prompt="feros# ")
        r.note(ok and b"mode=0700" in out, "bob home 0700")
        g.send("exit")
        login(r, g, "bob", "secret2", "feros$ ")
        ok, out = g.cmd("rm /tmp/alice-file.txt")
        r.note(ok and b"failed" in out,
               "sticky /tmp: bob cannot delete alice's file")
        ok, out = g.cmd("mv /tmp/alice-file.txt /tmp/stolen.txt")
        r.note(ok and b"failed" in out,
               "sticky /tmp: bob cannot rename alice's file")
        ok, out = g.cmd("cat /tmp/alice-file.txt")
        r.note(ok and b"sticky-test" in out,
               "/tmp file world-readable")
        g.send("exit")
        login(r, g, "alice", "secret1", "feros$ ")
        ok, out = g.cmd("rm /tmp/alice-file.txt")
        r.note(ok and b"failed" not in out,
               "owner can delete own /tmp file")
        g.send("exit")
        login(r, g, "root", "rootpass1", "feros# ")
        g.send("halt")
        try:
            code = g.p.wait(timeout=30)
        except subprocess.TimeoutExpired:
            code = None
        r.note(code == 33, "halt exits QEMU 33", str(code))
    finally:
        g.close()
    return r.summary("server")


if __name__ == "__main__":
    sys.exit(main())
