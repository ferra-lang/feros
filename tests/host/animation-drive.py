#!/usr/bin/env python3
"""animation-drive.py — QEMU gate for the FerOS Desktop
animation engine (docs/DESKTOP-UI.md section 8).

Boots the Desktop edition on a fresh image, completes setup
+ sign-in, then drives the GUI and proves, from serial
`anim:` log lines and screendump pixel probes:
  - screen / launcher / window-open / minimize / restore /
    close / hover effects run in the compositor engine
    (mid-animation frame differs from start and end hashes,
    and a captured mid-animation screendump differs from
    both the before and final frames),
  - completion lands exactly on the final state (stable
    final pixels, no overlay residue),
  - input sent during an animation is still handled
    (engine counts input events between frames),
  - measured fps is logged per effect (QEMU TCG numbers),
  - Settings Animations=Off persists per user, makes
    transitions instant (no anim start), and toggling back
    on re-enables effects.
Mid-animation PNGs land in build/screenshots/
(anim-window-open-mid.png, anim-launcher-mid.png).
Dumps/logs land in build/animation/.
"""
import importlib.util, os, re, struct, sys, time, zlib

spec = importlib.util.spec_from_file_location(
    "phasee_drive",
    os.path.join(os.path.dirname(__file__), "phasee-drive.py"))
pe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pe)
pe.OUT = "build/animation"

Results, Guest, pixel = pe.Results, pe.Guest, pe.pixel
WINDOW = (34, 52, 74)
TITLE = (46, 74, 104)
TASKBAR = (10, 20, 32)
LIST_BG = (22, 38, 58)

DONE_RE = re.compile(
    rb"anim: done kind=(\d+) frames=(\d+) elapsed_ms=(\d+) "
    rb"fps_x10=(\d+) input=(\d+) start_hash=(\d+) "
    rb"mid_hash=(\d+) end_hash=(\d+)")


SCREEN_W, SCREEN_H = 1024, 768


def mouse(g, x, y):
    # Layout coords -> scanout coords: the 1024x768 shell
    # layout is centred on the primary display (1280x800
    # native under QEMU), like tests/host/group1-desktop-drive.py.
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


def click_fast(g, x, y):
    # Proven click timing (desktop-ui gate); the effect only
    # starts after the shell draws/presents, so mid-frame
    # capture after mouse-up still catches it under TCG.
    click(g, x, y)


def type_text(g, text):
    for ch in text:
        g.monitor(f"sendkey {ch}")
        time.sleep(0.12)
    time.sleep(0.5)


def key(g, name):
    g.monitor(f"sendkey {name}")
    time.sleep(0.5)


def region_diff(p1, p2, x0, y0, x1, y1):
    ox = max(0, (SCREEN_W - 1024) // 2)
    oy = max(0, (SCREEN_H - 768) // 2)
    n = 0
    for y in range(y0 + oy, y1 + oy):
        for x in range(x0 + ox, x1 + ox):
            if pixel(p1, x, y) != pixel(p2, x, y):
                n += 1
    return n


def wait_ppm(g, name, pred, timeout=300):
    ppm = None
    end = time.time() + timeout
    while time.time() < end:
        ppm = g.screendump(name)
        if pred(ppm):
            return ppm
        time.sleep(1)
    return ppm


def wait_buf(g, needle, mark, timeout=120):
    """Wait for needle in serial output at/after mark."""
    end = time.time() + timeout
    while time.time() < end:
        if needle in g.buf[mark:]:
            return True
        if not g.pump(1):
            break
    return needle in g.buf[mark:]


def wait_re(g, pattern, mark, timeout=120):
    # Serial lines from the shell and display server can
    # interleave character-wise (both print concurrently),
    # e.g. "desktop: animations anim: enabled=on1".
    end = time.time() + timeout
    while time.time() < end:
        if re.search(pattern, g.buf[mark:]):
            return True
        if not g.pump(1):
            break
    return re.search(pattern, g.buf[mark:]) is not None


def done_lines(g, mark=0):
    out = []
    for m in DONE_RE.finditer(g.buf[mark:]):
        out.append({k: int(v) for k, v in zip(
            ("kind", "frames", "elapsed_ms", "fps_x10", "input",
             "start_hash", "mid_hash", "end_hash"), m.groups())})
    return out


def wait_done(g, kind, mark, timeout=180):
    end = time.time() + timeout
    while time.time() < end:
        for d in done_lines(g, mark):
            if d["kind"] == kind:
                return d
        if not g.pump(1):
            break
    for d in done_lines(g, mark):
        if d["kind"] == kind:
            return d
    return None


def save_png(ppm, path):
    w, h, px = ppm
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        from PIL import Image
        Image.frombytes("RGB", (w, h), px).save(path)
        return
    except ImportError:
        pass
    raw = b"".join(b"\x00" + px[y * w * 3:(y + 1) * w * 3]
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


def capture_mid(g, name, before, region, kind, mark, timeout=300,
                poke=False):
    """Screendump repeatedly until the effect completes;
    return (mid_ppm, final_ppm, done_dict). The mid frame is
    the capture most different from both before and final."""
    caps = []
    end = time.time() + timeout
    done = None
    n = 0
    while time.time() < end:
        ppm = g.screendump(f"{name}-cap{n}")
        if len(caps) < 60:
            caps.append(ppm)
        n += 1
        if poke:
            # Input while the effect runs: must be processed
            # between frames (engine counts it in the done log).
            g.monitor("sendkey tab")
            mouse(g, 512 + (n % 5) * 8, 300)
        ds = [d for d in done_lines(g, mark) if d["kind"] == kind]
        if ds:
            done = ds[0]
            break
        g.pump(0.2)
    if done is None:
        done = wait_done(g, kind, mark, 60)
    time.sleep(1)
    final = g.screendump(f"{name}-final")
    x0, y0, x1, y1 = region
    best, best_score = None, 0
    for ppm in caps:
        score = min(region_diff(ppm, before, x0, y0, x1, y1),
                    region_diff(ppm, final, x0, y0, x1, y1))
        if score > best_score:
            best, best_score = ppm, score
    return best, final, done, best_score, len(caps)


def launcher_item(g, item_y):
    click(g, 68, 748)
    wait_ppm(g, "anim-launcher-menu",
             lambda p: px(p, 200, 714) == WINDOW, timeout=300)
    click(g, 118, item_y)


def main():
    kernel = sys.argv[1] if len(sys.argv) > 1 else \
        "build/desktop/feros-desktop.elf"
    disk = sys.argv[2] if len(sys.argv) > 2 else \
        "build/desktop/feros-desktop.img"
    global SCREEN_W, SCREEN_H
    r = Results()
    g = Guest(kernel, disk, "anim")
    try:
        r.note(g.wait_for("edition: desktop", 30), "boot edition desktop")
        r.note(g.wait_for("display-server: scanout", 300),
               "display server scanout log")
        ppm0 = g.screendump("anim-boot-mode")
        SCREEN_W, SCREEN_H = ppm0[0], ppm0[1]
        r.note((SCREEN_W, SCREEN_H) in
               [(1024, 768), (1280, 800), (1280, 720)],
               "negotiated scanout mode", f"{SCREEN_W}x{SCREEN_H}")
        r.note(g.wait_for("desktop: setup screen up", 240),
               "setup screen up on fresh image")
        # Setup wizard: rootpass1 / alice+secret1 / defaults.
        type_text(g, "rootpass1")
        key(g, "tab")
        type_text(g, "rootpass1")
        key(g, "ret")
        time.sleep(1)
        type_text(g, "alice")
        key(g, "tab")
        type_text(g, "secret1")
        key(g, "tab")
        type_text(g, "secret1")
        key(g, "ret")
        time.sleep(1)
        for _ in range(4):
            key(g, "tab")
        key(g, "ret")
        r.note(g.wait_for("desktop: sign-in screen up", 480),
               "sign-in screen up after setup")
        # Sign-in (alice prefilled, password focused).
        mark = len(g.buf)
        type_text(g, "secret1")
        key(g, "ret")
        r.note(wait_re(g, rb"signed in user=alice", mark, 360),
               "sign-in success as alice")
        r.note(wait_re(g, rb"animations on|enabled=on|enabled=1", mark, 120),
               "animations on by default at sign-in (engine sync)")
        # The sign-in->desktop slide starts after the signed-in
        # log; earlier kind=8 completions are setup steps.
        d = wait_done(g, 8, len(g.buf), 480)
        r.note(d is not None, "screen transition effect ran (kind=8)",
               str(d))
        ppm = wait_ppm(g, "anim-00-desktop",
                       lambda p: px(p, 512, 750) == TASKBAR)
        r.note(px(ppm, 512, 750) == TASKBAR, "taskbar after sign-in")

        # Launcher open: capture a mid-animation frame.
        before = g.screendump("anim-01-before-launcher")
        mark = len(g.buf)
        click_fast(g, 68, 748)
        mid, final, d, score, ncaps = capture_mid(
            g, "anim-launcher", before, (8, 624, 228, 724), 5, mark)
        r.note(d is not None, "launcher open effect ran (kind=5)", str(d))
        r.note(mid is not None and score > 200,
               "launcher mid frame differs from start and end",
               f"score={score}px caps={ncaps}")
        if mid is not None:
            save_png(mid, "build/screenshots/anim-launcher-mid.png")
        r.note(px(final, 200, 714) == WINDOW,
               "launcher final state exact (menu colour)",
               str(px(final, 200, 714)))
        if d:
            r.note(d["mid_hash"] not in (0, d["start_hash"], d["end_hash"]),
                   "launcher mid hash differs from start/end hashes",
                   str(d))

        # Window open (Files) + input during the animation.
        before = final
        mark = len(g.buf)
        click_fast(g, 118, 634)
        # Input while the effect runs: Tab + mouse move must
        # still be processed between frames.
        g.monitor("sendkey tab")
        mouse(g, 512, 300)
        mid, final, d, score, ncaps = capture_mid(
            g, "anim-window-open", before, (120, 80, 904, 640), 1, mark,
            poke=True)
        r.note(d is not None, "window open effect ran (kind=1)", str(d))
        r.note(mid is not None and score > 500,
               "window-open mid frame differs from start and end",
               f"score={score}px caps={ncaps}")
        if mid is not None:
            save_png(mid, "build/screenshots/anim-window-open-mid.png")
        if d:
            r.note(d["frames"] >= 1 and d["fps_x10"] > 0,
                   "window-open fps measured and logged",
                   f"frames={d['frames']} elapsed_ms={d['elapsed_ms']} "
                   f"fps={d['fps_x10'] / 10}")
            r.note(d["mid_hash"] not in (0, d["start_hash"], d["end_hash"]),
                   "window-open mid hash differs from start/end", str(d))
            input_during = d["input"]
        else:
            input_during = 0
        r.note(px(final, 700, 94) == TITLE,
               "files title bar at final state", str(px(final, 700, 94)))
        r.note(px(final, 700, 400) == LIST_BG,
               "files list at final state", str(px(final, 700, 400)))
        # Completion lands exactly: a later frame is identical
        # in the window region (no overlay residue).
        mouse(g, 512, 750)
        time.sleep(2)
        again = g.screendump("anim-02-files-stable")
        diff = region_diff(final, again, 120, 80, 904, 640)
        r.note(diff < 1000,
               "final state stable after completion (no overlay residue)",
               f"{diff}px differ")

        # Minimize -> restore -> close.
        mark = len(g.buf)
        click_fast(g, 865, 94)
        g.monitor("sendkey tab")
        d = wait_done(g, 3, mark, 240)
        r.note(d is not None, "minimize effect ran (kind=3)", str(d))
        if d:
            input_during = max(input_during, d["input"])
        ppm = wait_ppm(g, "anim-03-minimized",
                       lambda p: px(p, 700, 94) != TITLE)
        r.note(px(ppm, 700, 94) != TITLE, "window minimized final state")
        mark = len(g.buf)
        click_fast(g, 226, 748)
        g.monitor("sendkey tab")
        d = wait_done(g, 4, mark, 240)
        r.note(d is not None, "restore effect ran (kind=4)", str(d))
        if d:
            input_during = max(input_during, d["input"])
        ppm = wait_ppm(g, "anim-04-restored",
                       lambda p: px(p, 700, 94) == TITLE)
        r.note(px(ppm, 700, 94) == TITLE, "window restored final state")
        r.note(input_during >= 1,
               "input during animation still handled",
               f"input events counted={input_during}")
        mark = len(g.buf)
        click(g, 889, 94)
        d = wait_done(g, 2, mark, 240)
        r.note(d is not None, "window close effect ran (kind=2)", str(d))
        ppm = wait_ppm(g, "anim-05-closed",
                       lambda p: px(p, 700, 94) != TITLE)
        r.note(px(ppm, 700, 94) != TITLE, "window closed final state")

        # Hover colour fade.
        mouse(g, 512, 300)
        time.sleep(2)
        mark = len(g.buf)
        mouse(g, 68, 748)
        d = wait_done(g, 7, mark, 120)
        r.note(d is not None, "hover fade effect ran (kind=7)", str(d))

        # Settings: toggle animations off.
        mark = len(g.buf)
        launcher_item(g, 674)
        r.note(wait_re(g, rb"settings shown", mark, 300),
               "settings display shown")
        ppm = wait_ppm(g, "anim-06-settings",
                       lambda p: px(p, 300, 181) == TITLE, timeout=120)
        save_png(ppm, "build/screenshots/anim-settings.png")
        # Animations button: Settings geo (180,128), BTN6
        # rect (396,608,360,30).
        mark = len(g.buf)
        click(g, 576, 623)
        r.note(wait_re(g, rb"animations off|enabled=\s*0", mark, 120),
               "animations toggled off in Settings + engine synced")
        r.note(wait_re(g, rb"settings saved", mark, 60),
               "animations choice persisted to ~/.feros-settings")
        # Close Settings: instant, no effect starts.
        mark = len(g.buf)
        click_fast(g, 949, 142)
        ppm = wait_ppm(g, "anim-07-settings-closed-off",
                       lambda p: px(p, 576, 623) != WINDOW, timeout=120)
        time.sleep(2)
        g.pump(1)
        r.note(b"anim: start" not in g.buf[mark:],
               "animations off: close is instant (no effect)",
               g.buf[mark:][-200:].decode(errors="replace"))
        # Sign out and back in: the off choice must persist.
        launcher_item(g, 714)
        r.note(g.wait_for("desktop: sign-in screen up", 480),
               "sign-in screen after sign-out")
        time.sleep(2)
        click(g, 512, 344)
        type_text(g, "alice")
        key(g, "tab")
        type_text(g, "secret1")
        mark = len(g.buf)
        key(g, "ret")
        r.note(wait_re(g, rb"signed in user=alice", mark, 360),
               "second sign-in as alice")
        r.note(wait_re(g, rb"animations|enabled=", mark, 120),
               "animations setting reloaded at sign-in (see instant open)")
        ppm = wait_ppm(g, "anim-08-desktop-off",
                       lambda p: px(p, 512, 750) == TASKBAR, timeout=120)
        r.note(px(ppm, 512, 750) == TASKBAR,
               "desktop final state with animations off")
        # Open Settings instantly, toggle back on.
        mark = len(g.buf)
        launcher_item(g, 674)
        ppm = wait_ppm(g, "anim-09-settings-off",
                       lambda p: px(p, 300, 181) == TITLE, timeout=120)
        g.pump(1)
        r.note(b"anim: start" not in g.buf[mark:],
               "animations off: launcher+window open instant")
        mark = len(g.buf)
        click(g, 576, 623)
        r.note(wait_re(g, rb"animations on|enabled=on|enabled=1", mark, 120),
               "animations toggled back on")
        mark = len(g.buf)
        click(g, 949, 142)
        d = wait_done(g, 2, mark, 240)
        r.note(d is not None,
               "close effect runs again after re-enable", str(d))

        # Measured fps table (QEMU TCG) for the report.
        print("anim fps table (QEMU TCG, guest-tick elapsed):")
        for d in done_lines(g):
            print(f"  kind={d['kind']} frames={d['frames']} "
                  f"elapsed_ms={d['elapsed_ms']} "
                  f"fps={d['fps_x10'] / 10} input={d['input']}")
        save_png(g.screendump("anim-10-final"),
                 "build/screenshots/anim-final.png")
    finally:
        g.close("anim")
    return r.summary("animation")


if __name__ == "__main__":
    sys.exit(main())
