#!/usr/bin/env python3
"""drag-drop-drive.py — QEMU gate for desktop drag-and-drop
+ the TrueType rasterizer integration (docs/DESKTOP-UI.md
sections 9-10).

Fresh Desktop image, GUI setup (root/rootpass1,
alice/secret1), QMP mouse + monitor sendkey.  The image
leaves exactly one free FerFS inode after setup (120-inode
table), so the gate spends it on a C-toggle copy-drag of
the existing /home/readme.txt into home, then drives real
held-button rename drags: Files entry -> folder entry,
Files entry -> navigation row, pinned ~/Desktop icon ->
Files window, and an Esc-cancelled drag.  Each drop is
verified by the
shell + display-server serial log lines and the Files
listing count after reload; the mid-drag ghost/highlight
and the Vietnamese filename rendering (rasterizer path) are
screendump-probed.  Screenshots land in build/screenshots/
(dnd-*.png), dumps/logs in build/drag-drop/.
Exit 0 iff all checks pass.
"""
import importlib.util
import re
import os
import shutil
import sys
import time

spec = importlib.util.spec_from_file_location(
    "phasee_drive",
    os.path.join(os.path.dirname(__file__), "phasee-drive.py"))
pe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pe)
pe.OUT = "build/drag-drop"
Results, Guest, pixel = pe.Results, pe.Guest, pe.pixel

TASKBAR = (10, 20, 32)
TITLE = (46, 74, 104)
ACCENT = (200, 90, 46)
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


def click(g, x, y):
    mouse(g, x, y)
    time.sleep(0.4)
    g.mouse_button_qmp(True)
    time.sleep(0.4)
    g.mouse_button_qmp(False)
    time.sleep(0.8)


def double_click(g, x, y):
    click(g, x, y)
    time.sleep(0.3)
    click(g, x, y)
    time.sleep(1)


def drag_hold(g, x0, y0, x1, y1, steps=6):
    """Press at (x0,y0), move to (x1,y1) with the button
    held, and leave it held (caller screenshots/releases)."""
    mouse(g, x0, y0)
    time.sleep(0.5)
    g.mouse_button_qmp(True)
    time.sleep(0.5)
    for i in range(1, steps + 1):
        mouse(g, x0 + (x1 - x0) * i // steps,
              y0 + (y1 - y0) * i // steps)
        time.sleep(0.4)


def drag(g, x0, y0, x1, y1):
    drag_hold(g, x0, y0, x1, y1)
    time.sleep(2)
    g.mouse_button_qmp(False)
    time.sleep(1)


KEYMAP = {"/": "slash", "-": "minus", ".": "dot", " ": "spc",
          "_": "shift-minus", "~": "shift-grave", ">": "shift-dot"}
KEYMAP.update({c: "shift-" + c.lower()
               for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"})


def type_text(g, text):
    for ch in text:
        g.monitor(f"sendkey {KEYMAP.get(ch, ch)}")
        time.sleep(0.25)
    time.sleep(0.5)


def key(g, name):
    g.monitor(f"sendkey {name}")
    time.sleep(0.5)


def px(ppm, x, y):
    ox = max(0, (SCREEN_W - 1024) // 2)
    oy = max(0, (SCREEN_H - 768) // 2)
    return pixel(ppm, x + ox, y + oy)


def region_bright(ppm, x0, y0, x1, y1):
    n = 0
    for y in range(y0, y1):
        for x in range(x0, x1):
            if sum(px(ppm, x, y)) > 400:
                n += 1
    return n


def region_colour(ppm, x0, y0, x1, y1, colour):
    n = 0
    for y in range(y0, y1):
        for x in range(x0, x1):
            if px(ppm, x, y) == colour:
                n += 1
    return n


def wait_ppm(g, name, pred, timeout=60):
    ppm = None
    end = time.time() + timeout
    while time.time() < end:
        ppm = g.screendump(name)
        if pred(ppm):
            return ppm
        time.sleep(1)
    return ppm


def shot(g, name):
    os.makedirs("build/screenshots", exist_ok=True)
    ppm = g.screendump(name)
    src = f"build/drag-drop/{name}.ppm"
    shutil.copyfile(src, f"build/screenshots/{name}.ppm")
    try:
        from PIL import Image
        Image.open(src).save(f"build/screenshots/{name}.png")
    except Exception:
        pass
    return ppm


def wait_buf(g, text, timeout=90):
    """Wait for text anywhere in the serial log (server and
    shell lines interleave, so no consumed position)."""
    end = time.time() + timeout
    needle = text.encode()
    while time.time() < end:
        if needle in g.buf:
            return True
        if not g.pump(1):
            break
    return needle in g.buf


def wait_re(g, pattern, timeout=180):
    """Wait for a regex in the serial log.  Shell and server
    prints interleave mid-line, so drop-log checks allow
    other output between the fields they assert."""
    end = time.time() + timeout
    rx = re.compile(pattern.encode(), re.S)
    while time.time() < end:
        if rx.search(g.buf):
            return True
        if not g.pump(1):
            break
    return bool(rx.search(g.buf))


def wait_count(g, text, n, timeout=240):
    """Wait until `text` has appeared n times in the log."""
    end = time.time() + timeout
    needle = text.encode()
    while time.time() < end:
        if g.buf.count(needle) >= n:
            return True
        if not g.pump(1):
            break
    return g.buf.count(needle) >= n


def wait_drop(g, dst, occurrence=1, timeout=180):
    """Wait for the `occurrence`-th drop log line landing
    at `dst`.  Shell, display-server and animation prints
    interleave mid-line at chunk granularity (observed:
    target=1501, target= len=230, dst=1/home/...), so the
    target kind and r= fields cannot be matched reliably;
    the drop is identified by its destination path near a
    "dnd drop" marker, and success/target are proven by
    the listing and pinned-icon checks around each drop
    (the release point determines the target kind)."""
    pat = (r"desktop: dnd drop.{0,350}dst=.{0,30}" +
           re.escape(dst))
    # Overlapping count: one match window can span the
    # next drop line, so count with a lookahead.
    rx = re.compile(("(?=" + pat + ")").encode(), re.S)
    end = time.time() + timeout
    while time.time() < end:
        if len(rx.findall(g.buf)) >= occurrence:
            return True
        if not g.pump(1):
            break
    return len(rx.findall(g.buf)) >= occurrence


def wait_re_count(g, pattern, n, timeout=120):
    """Wait until `pattern` matches n times in the log
    (interleave-tolerant alternative to wait_count)."""
    rx = re.compile(pattern.encode(), re.S)
    end = time.time() + timeout
    while time.time() < end:
        if len(rx.findall(g.buf)) >= n:
            return True
        if not g.pump(1):
            break
    return len(rx.findall(g.buf)) >= n


def launcher(g, item_y):
    click(g, 68, 748)
    time.sleep(0.5)
    click(g, 118, item_y)


def main():
    global SCREEN_W, SCREEN_H
    kernel = sys.argv[1] if len(sys.argv) > 1 else \
        "build/desktop/feros-desktop.elf"
    disk = sys.argv[2] if len(sys.argv) > 2 else \
        "build/desktop/feros-desktop.img"
    r = Results()
    g = Guest(kernel, disk, "dnd")
    try:
        r.note(g.wait_for("edition: desktop", 30), "boot edition desktop")
        r.note(g.wait_for("display-server: scanout", 180),
               "display server scanout log")
        ppm0 = g.screendump("dnd-boot-mode")
        SCREEN_W, SCREEN_H = ppm0[0], ppm0[1]
        r.note(wait_buf(g, "desktop: setup screen up", 900),
               "setup screen up on fresh image")
        # TrueType rasterizer initialised both faces.
        r.note(wait_buf(
            g, "desktop: ttf rasterizer regular=0 semibold=0", 120),
            "TrueType rasterizer init (both Inter faces)")
        # GUI setup: root + alice, DHCP default.
        type_text(g, "rootpass1"); key(g, "tab")
        type_text(g, "rootpass1"); key(g, "ret"); time.sleep(1)
        type_text(g, "alice"); key(g, "tab")
        type_text(g, "secret1"); key(g, "tab")
        type_text(g, "secret1"); key(g, "ret"); time.sleep(1)
        for _ in range(4):
            key(g, "tab")
        key(g, "ret")
        r.note(wait_buf(g, "desktop: sign-in screen up", 1200),
               "sign-in after setup")
        # Keystrokes can be dropped while the guest is busy
        # (Argon2 + full-frame redraws under TCG contention);
        # retry the password if sign-in reports failure.
        signed = False
        for _attempt in range(4):
            fails = g.buf.count(b"desktop: sign-in failed")
            type_text(g, "secret1"); key(g, "ret")
            end = time.time() + 600
            while time.time() < end:
                if b"desktop: signed in user=alice uid=1000" in g.buf:
                    signed = True
                    break
                if g.buf.count(b"desktop: sign-in failed") > fails:
                    break
                if not g.pump(1):
                    break
            if signed:
                break
            time.sleep(2)
        r.note(signed, "sign-in as alice")
        ppm = wait_ppm(g, "dnd-desktop",
                       lambda p: px(p, 950, 750) == TASKBAR,
                       timeout=300)
        r.note(px(ppm, 950, 750) == TASKBAR, "desktop taskbar")

        # Seed through the Terminal.
        term_ok = False
        for _attempt in range(3):
            launcher(g, 654)  # Terminal
            if wait_buf(g, "desktop: terminal connected", 300):
                term_ok = True
                break
        r.note(term_ok, "terminal shell connected")
        # Inode budget: the Desktop image ships 103/120
        # inodes used and first-time setup + boot self-tests
        # + service logs consume 16 more, leaving exactly
        # ONE free inode when the desktop comes up (measured
        # 2026-12-16; creating dropbox/ then moving
        # /home/readme.txt failed ENOSPC r=-28, and a move
        # out of root-owned /home cannot rename as alice
        # either).  So the gate spends its single inode on
        # a copy-drag of the existing /home/readme.txt into
        # home, and every later drag is a rename inside
        # alice-owned directories (zero new inodes).
        files_ok = False
        for _attempt in range(3):
            launcher(g, 634)  # Files
            if wait_count(g, "desktop: files listed /home/alice count=1",
                          1, timeout=300):
                files_ok = True
                break
        r.note(files_ok, "Files opens at home (Desktop only)")

        # /home rows (dirs first, then byte order): alice/,
        # Tieng Viet.txt, dtest.txt, persist.txt,
        # readme.txt (row 4, y=261).  Copy-drag readme.txt
        # onto the Home nav row with the C toggle.
        click(g, 484, 128)  # path field
        time.sleep(1)
        key(g, "ctrl-x")
        type_text(g, "/home"); key(g, "ret")
        r.note(wait_buf(g, "desktop: files listed /home count=5", 180),
               "/home listing before readme drag")
        drag_hold(g, 400, 261, 430, 266)
        # The C/Esc keys only act in dragging state; under
        # TCG lag the move events may not be processed yet
        # when the key lands, so wait for the drag-start
        # log first (and retry C until the toggle logs).
        wait_buf(g, "desktop: dnd start src=/home/readme.txt", 60)
        copy_ok = False
        for _attempt in range(3):
            key(g, "c")
            if wait_buf(g, "desktop: dnd copy=1", 15):
                copy_ok = True
                break
        r.note(copy_ok, "C toggles copy during drag")
        for i in range(1, 5):
            mouse(g, 430 + (200 - 430) * i // 4,
                  266 + (165 - 266) * i // 4)
            time.sleep(0.4)
        time.sleep(2)
        g.mouse_button_qmp(False)
        time.sleep(1)
        r.note(wait_buf(g, "display-server: drag offer client="),
               "protocol DragOffer reached display server")
        r.note(wait_drop(g, "/home/alice/readme.txt", occurrence=1),
               "copy drop on Home nav row")
        click(g, 200, 165)  # nav Home
        r.note(wait_count(g, "desktop: files listed /home/alice count=2", 1),
               "home listing (Desktop, readme.txt)")
        ppm = wait_ppm(g, "dnd-files-home",
                       lambda p: px(p, 700, 94) == TITLE)
        shot(g, "dnd-files-home")
        r.note(region_bright(ppm, 344, 180, 700, 240) > 60,
               "Files entry names rendered (rasterizer text)")

        # Move readme.txt (row 1, y=207) onto Desktop/
        # (row 0, y=189): rename, with mid-drag ghost and
        # target-highlight probes.  List rows are
        # y = 180 + row*18, centre +9.
        drag_hold(g, 400, 207, 450, 189)
        ppm = wait_ppm(
            g, "dnd-ghost",
            lambda p: region_colour(p, 312, 180, 880, 198, ACCENT) > 40,
            timeout=60)
        shot(g, "dnd-ghost")
        r.note(region_colour(ppm, 312, 180, 880, 198, ACCENT) > 40,
               "mid-drag target highlight on folder row")
        r.note(region_colour(ppm, 460, 200, 690, 252, ACCENT) > 20,
               "mid-drag ghost panel follows cursor")
        time.sleep(2)
        g.mouse_button_qmp(False)
        time.sleep(1)
        r.note(wait_drop(g, "/home/alice/Desktop/readme.txt", occurrence=1),
               "drop on folder entry moves file")
        r.note(wait_count(g, "desktop: files listed /home/alice count=1", 2),
               "home listing refreshed after move")
        r.note(wait_re_count(
            g, r"desktop: pinned icons count=\d*1\b", 1),
            "pinned icons reload after drop into Desktop")

        # Open Desktop/, drag readme.txt (row 0) back to
        # the Home nav row: nav move (rename).
        # Double-click can merge into one press under TCG
        # input lag; retry until the folder opens.
        opened = False
        for _attempt in range(4):
            double_click(g, 400, 189)  # Desktop/ row
            if wait_count(
                    g,
                    "desktop: files listed /home/alice/Desktop count=1",
                    1, timeout=45):
                opened = True
                break
        r.note(opened, "Desktop contains the moved file")
        drag(g, 400, 189, 200, 165)
        r.note(wait_drop(g, "/home/alice/readme.txt", occurrence=2),
               "drop on navigation row moves file home")
        click(g, 200, 165)  # nav Home
        r.note(wait_count(g, "desktop: files listed /home/alice count=2", 2),
               "home listing restored")

        # Move readme.txt into Desktop/ again so it becomes
        # the pinned icon, then drag the pinned icon into
        # the Files window (current folder = home).
        drag(g, 400, 207, 450, 189)
        r.note(wait_drop(g, "/home/alice/Desktop/readme.txt", occurrence=2),
               "second folder-entry move (pin seed)")
        r.note(wait_re_count(
            g, r"desktop: pinned icons count=\d*1\b", 2),
            "pinned icon back after second move")
        ppm = wait_ppm(g, "dnd-pinned",
                       lambda p: region_bright(p, 16, 16, 96, 84) > 30,
                       timeout=60)
        shot(g, "dnd-pinned")
        r.note(region_bright(ppm, 16, 16, 96, 84) > 30,
               "pinned readme icon rendered")
        drag(g, 56, 50, 500, 400)
        r.note(wait_drop(g, "/home/alice/readme.txt", occurrence=3),
               "pinned icon drop into Files window moves file")
        r.note(wait_count(g, "desktop: files listed /home/alice count=2", 3),
               "home listing after pinned drop")
        # The ghost panel must be erased by the drop's
        # repaint (regression: an animation-region present
        # used to leave it on screen).
        time.sleep(3)
        ppm = g.screendump("dnd-after-drop")
        r.note(region_colour(ppm, 460, 300, 700, 380, ACCENT) == 0,
               "ghost panel erased after drop")

        # Esc cancels a drag: no drop is performed.
        g.pump(3)
        drops_before = g.buf.count(b"desktop: dnd drop")
        drag_hold(g, 400, 207, 460, 300)
        wait_count(g, "desktop: dnd start", 6, timeout=60)
        key(g, "esc")
        r.note(wait_buf(g, "desktop: dnd cancel", 30),
               "Esc cancels drag")
        g.mouse_button_qmp(False)
        time.sleep(2)
        g.pump(1)
        r.note(g.buf.count(b"desktop: dnd drop") == drops_before,
               "cancelled drag performs no drop")

        # Vietnamese filename through the rasterizer: /home
        # still holds alice/, Tieng Viet.txt, dtest.txt,
        # persist.txt and the original readme.txt.
        # /home count=5 already logged twice (first visit
        # and the copy-drop refresh), so this navigation
        # is the third occurrence; retry the path entry
        # until it lands.
        listed = False
        for _attempt in range(4):
            click(g, 484, 128)  # path field
            time.sleep(0.5)
            key(g, "ctrl-x")
            type_text(g, "/home"); key(g, "ret")
            if wait_count(g, "desktop: files listed /home count=5",
                          3, timeout=45):
                listed = True
                break
        r.note(listed, "/home listing (Vietnamese sample present)")
        # Tieng Viet.txt is row 1; probe its name cell and
        # require the lower rows too (a stale home listing
        # has only two rows and cannot pass both).
        ppm = wait_ppm(
            g, "dnd-vietnamese",
            lambda p: region_bright(p, 344, 198, 560, 216) > 40
            and region_bright(p, 344, 234, 560, 270) > 40,
            timeout=60)
        shot(g, "dnd-vietnamese-ttf")
        r.note(region_bright(ppm, 344, 198, 560, 216) > 40
               and region_bright(ppm, 344, 234, 560, 270) > 40,
               "Vietnamese filename rendered by rasterizer")
        shot(g, "dnd-final")
    finally:
        g.close("dnd")
    return r.summary("drag-drop")


if __name__ == "__main__":
    sys.exit(main())
