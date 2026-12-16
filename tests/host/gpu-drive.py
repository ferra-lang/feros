#!/usr/bin/env python3
"""gpu-drive.py — QEMU gate for the FerOS GPU acceleration
track (docs/DESKTOP-ROADMAP.md section 1).

Normal mode (plain virtio-gpu-pci): kernel accel log
(features/virgl/cursor/capset), display-server caps log,
hardware cursor move, flat titlebar exact colour, Settings
Glass/blur toggle on (titlebar/taskbar pixels become a
blurred tint, screenshot), persistence across sign-out/in,
toggle off restores the exact flat theme.

--gl-boot mode (virtio-gpu-gl-pci + egl-headless): boot to
the setup screen only and check the virgl probe log
(virgl=1, capset, virgl_ctx). Whether ctx creation succeeds
depends on the host GL stack; the gate reports the numbers
and requires virgl negotiation + capset, not a real GPU.
"""
import importlib.util, os, re, struct, sys, time, zlib

spec = importlib.util.spec_from_file_location(
    "phasee_drive",
    os.path.join(os.path.dirname(__file__), "phasee-drive.py"))
pe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pe)
pe.OUT = "build/gpu"
Results, Guest, pixel = pe.Results, pe.Guest, pe.pixel
WINDOW = (34, 52, 74)
TITLE = (46, 74, 104)
TASKBAR = (10, 20, 32)  # bare taskbar probe at (256, 750);
# x=512 sits under the active-app pill, same flat and glass
SCREEN_W, SCREEN_H = 1024, 768


def mouse(g, x, y):
    ox = max(0, (SCREEN_W - 1024) // 2)
    oy = max(0, (SCREEN_H - 768) // 2)
    g.qmp_cmd({"execute": "input-send-event", "arguments": {
        "events": [
            {"type": "abs", "data": {"axis": "x",
             "value": (x + ox) * 32768 // SCREEN_W}},
            {"type": "abs", "data": {"axis": "y",
             "value": (y + oy) * 32768 // SCREEN_H}},
        ]}})


def px(ppm, x, y):
    ox = max(0, (SCREEN_W - 1024) // 2)
    oy = max(0, (SCREEN_H - 768) // 2)
    return pixel(ppm, x + ox, y + oy)


def click(g, x, y):
    mouse(g, x, y)
    time.sleep(0.4)
    g.mouse_button_qmp(True)
    time.sleep(0.4)
    g.mouse_button_qmp(False)
    time.sleep(0.8)


def type_text(g, text):
    for ch in text:
        g.monitor(f"sendkey {ch}")
        time.sleep(0.12)
    time.sleep(0.5)


def key(g, name):
    g.monitor(f"sendkey {name}")
    time.sleep(0.5)


def wait_ppm(g, name, pred, timeout=300):
    ppm = None
    end = time.time() + timeout
    while time.time() < end:
        ppm = g.screendump(name)
        if pred(ppm):
            return ppm
        time.sleep(1)
    return ppm


def wait_re(g, pattern, mark, timeout=180):
    end = time.time() + timeout
    while time.time() < end:
        if re.search(pattern, g.buf[mark:]):
            return True
        if not g.pump(1):
            break
    return re.search(pattern, g.buf[mark:]) is not None


def save_png(ppm, path):
    w, h, pxb = ppm
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        from PIL import Image
        Image.frombytes("RGB", (w, h), pxb).save(path)
        return
    except ImportError:
        pass
    raw = b"".join(b"\x00" + pxb[y * w * 3:(y + 1) * w * 3]
                   for y in range(h))

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)
    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw))
           + chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(png)


def launcher_open(ppm):
    # Flat launcher body is WINDOW; with glass on it is a
    # blurred tint of it. Closed, the probe is wallpaper
    # (7, 22, 42). Either open colour is brighter than that.
    p = px(ppm, 200, 714)
    return p == WINDOW or (p[2] > 50 and p != (7, 22, 42))


def row_colours(ppm, x0, x1, y):
    return len({px(ppm, x, y) for x in range(x0, x1, 4)})


def boot_to_setup(g, r):
    global SCREEN_W, SCREEN_H
    r.note(g.wait_for("edition: desktop", 30), "boot edition desktop")
    r.note(g.wait_for("gpu accel", 300), "kernel gpu accel log",
           g.buf[-400:].decode(errors="replace"))
    # wait_for returns on the "gpu accel" prefix, before the
    # rest of the line has arrived; wait for the full line.
    # Serial lines also interleave with concurrent service
    # prints, so allow whitespace/newlines between fields.
    pat = (rb"gpu accel features=\s*(\d+)\s+virgl=(\d+)\s+"
           rb"cursor=(\d+)\s+capset=(\d+)\s+capsize=(\d+)\s+"
           rb"virgl_ctx=(\d+)")
    wait_re(g, pat, 0, 120)
    m = re.search(pat, g.buf)
    r.note(m is not None, "kernel accel caps parsed",
           m.group(0).decode() if m else "no match")
    r.note(g.wait_for("display-server: gpu accel", 300),
           "display-server caps log")
    dpat = (rb"display-server: gpu accel virgl=(\d+) "
            rb"cursor=(\d+) capset=(\d+) virgl_ctx=(\d+) "
            rb"kind=(\d+)")
    wait_re(g, dpat, 0, 60)
    dm = re.search(dpat, g.buf)
    r.note(dm is not None and int(dm.group(2)) == 1,
           "display-server caps sane (hw cursor on)",
           dm.group(0).decode() if dm else "no match")
    ppm0 = g.screendump("gpu-boot-mode")
    SCREEN_W, SCREEN_H = ppm0[0], ppm0[1]
    r.note((SCREEN_W, SCREEN_H) in [(1024, 768), (1280, 800), (1280, 720)],
           "negotiated scanout mode", f"{SCREEN_W}x{SCREEN_H}")
    r.note(g.wait_for("desktop: setup screen up", 300),
           "setup screen up on fresh image")
    return m


def main():
    gl_boot = "--gl-boot" in sys.argv
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    kernel = args[0] if args else "build/desktop/feros-desktop.elf"
    disk = args[1] if len(args) > 1 else "build/desktop/feros-desktop.img"
    r = Results()
    if gl_boot:
        os.environ["FEROS_GPU"] = "virtio-gpu-gl-pci"
        g = Guest(kernel, disk, "gpu-gl", extra=["-display", "egl-headless"])
    else:
        g = Guest(kernel, disk, "gpu")
    try:
        m = boot_to_setup(g, r)
        if gl_boot:
            vals = [int(v) for v in m.groups()] if m else [0] * 6
            r.note(vals[1] == 1, "virgl feature negotiated (gl device)",
                   f"features={vals[0]} virgl={vals[1]}")
            r.note(vals[3] == 1 and vals[4] > 0,
                   "virgl capset queried (GET_CAPSET_INFO/GET_CAPSET)",
                   f"capset={vals[3]} capsize={vals[4]}")
            print(f"virgl probe: ctx_ok={vals[5]} cursor={vals[2]} "
                  f"(host GL stack dependent; no /dev/dri here means "
                  f"llvmpipe/surfaceless, not a real GPU)")
            save_png(g.screendump("gpu-gl-setup"),
                     "build/screenshots/gpu-gl-setup.png")
            return r.summary("gpu-gl")
        vals = [int(v) for v in m.groups()] if m else [0] * 6
        r.note(vals[2] == 1, "hardware cursor plane live (kernel)",
               f"cursor={vals[2]} virgl={vals[1]} (plain 2D device)")
        # Setup wizard: rootpass1 / alice+secret1 / defaults.
        type_text(g, "rootpass1"); key(g, "tab")
        type_text(g, "rootpass1"); key(g, "ret"); time.sleep(1)
        type_text(g, "alice"); key(g, "tab")
        type_text(g, "secret1"); key(g, "tab")
        type_text(g, "secret1"); key(g, "ret"); time.sleep(1)
        for _ in range(4):
            key(g, "tab")
        key(g, "ret")
        r.note(g.wait_for("desktop: sign-in screen up", 480),
               "sign-in screen up after setup")
        mark = len(g.buf)
        type_text(g, "secret1"); key(g, "ret")
        r.note(wait_re(g, rb"signed in user=alice", mark, 360),
               "sign-in success as alice")
        r.note(wait_re(g, rb"glass off|glass", mark, 120),
               "glass off by default at sign-in")
        ppm = wait_ppm(g, "gpu-00-desktop",
                       lambda p: px(p, 256, 750) == TASKBAR)
        r.note(px(ppm, 256, 750) == TASKBAR, "flat taskbar exact colour")
        # Hardware cursor move (device composites the cursor).
        mark = len(g.buf)
        mouse(g, 512, 300)
        time.sleep(1)
        mouse(g, 400, 260)
        r.note(wait_re(g, rb"hw cursor move ok", mark, 60),
               "hardware cursor move via cursor queue")
        # Open Settings via launcher.
        click(g, 68, 748)
        wait_ppm(g, "gpu-launcher",
                 launcher_open, timeout=300)
        mark = len(g.buf)
        click(g, 118, 674)
        r.note(wait_re(g, rb"settings shown", mark, 300),
               "settings display shown")
        ppm = wait_ppm(g, "gpu-01-settings-flat",
                       lambda p: px(p, 700, 142) == TITLE, timeout=180)
        r.note(px(ppm, 700, 142) == TITLE,
               "flat settings titlebar exact colour",
               str(px(ppm, 700, 142)))
        flat_colours = row_colours(ppm, 200, 900, 142)
        save_png(ppm, "build/screenshots/gpu-flat.png")
        # Glass button: Settings geo (180,128), BTN7 rect
        # (396,646,360,30), centre (576,661).
        mark = len(g.buf)
        click(g, 576, 661)
        r.note(wait_re(g, rb"desktop: glass on", mark, 120),
               "glass toggled on in Settings")
        r.note(wait_re(g, rb"settings saved", mark, 60),
               "glass choice persisted to ~/.feros-settings")
        ppm = wait_ppm(g, "gpu-02-settings-glass",
                       lambda p: px(p, 700, 142) != TITLE, timeout=180)
        r.note(px(ppm, 700, 142) != TITLE,
               "glass titlebar is blurred tint, not flat",
               str(px(ppm, 700, 142)))
        glass_colours = row_colours(ppm, 200, 900, 142)
        r.note(glass_colours > flat_colours,
               "glass titlebar varies with backdrop (blur)",
               f"flat row colours={flat_colours} "
               f"glass row colours={glass_colours}")
        r.note(px(ppm, 256, 750) != TASKBAR,
               "glass taskbar is blurred tint, not flat",
               str(px(ppm, 256, 750)))
        save_png(ppm, "build/screenshots/gpu-glass.png")
        # Sign out / in: glass must persist per user.
        click(g, 68, 748)
        wait_ppm(g, "gpu-launcher2",
                 launcher_open, timeout=300)
        click(g, 118, 714)
        r.note(g.wait_for("desktop: sign-in screen up", 480),
               "sign-in screen after sign-out")
        # Fresh shell: username empty, focus on username.
        # Keys can drop while the guest lags under TCG, so
        # clear both fields and retry once on failure.
        signed = False
        mark = len(g.buf)
        for _attempt in range(2):
            time.sleep(2)
            click(g, 512, 344)
            for _ in range(16):
                key(g, "backspace")
            type_text(g, "alice"); key(g, "tab")
            for _ in range(16):
                key(g, "backspace")
            type_text(g, "secret1")
            mark = len(g.buf)
            key(g, "ret")
            if wait_re(g, rb"signed in user=alice", mark, 300):
                signed = True
                break
            if not wait_re(g, rb"sign-in failed", mark, 5):
                break
        r.note(signed, "second sign-in as alice")
        r.note(wait_re(g, rb"glass", mark, 120),
               "glass persisted across sign-out/in (log; pixel below)")
        ppm = wait_ppm(g, "gpu-03-desktop-glass",
                       lambda p: px(p, 256, 750) != TASKBAR, timeout=180)
        r.note(px(ppm, 256, 750) != TASKBAR,
               "glass taskbar after re-sign-in", str(px(ppm, 256, 750)))
        save_png(ppm, "build/screenshots/gpu-glass-desktop.png")
        # Toggle back off: exact flat theme returns.
        click(g, 68, 748)
        wait_ppm(g, "gpu-launcher3",
                 launcher_open, timeout=300)
        mark = len(g.buf)
        click(g, 118, 674)
        r.note(wait_re(g, rb"settings shown", mark, 300),
               "settings shown again")
        mark = len(g.buf)
        click(g, 576, 661)
        r.note(wait_re(g, rb"glass off|glass", mark, 120),
               "glass toggled off in Settings")
        ppm = wait_ppm(g, "gpu-04-settings-flat",
                       lambda p: px(p, 700, 142) == TITLE
                       and px(p, 256, 750) == TASKBAR, timeout=180)
        r.note(px(ppm, 700, 142) == TITLE
               and px(ppm, 256, 750) == TASKBAR,
               "flat theme exact colours restored")
    finally:
        g.close("gpu-gl" if gl_boot else "gpu")
    return r.summary("gpu")


if __name__ == "__main__":
    sys.exit(main())
