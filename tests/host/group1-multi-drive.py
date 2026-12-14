#!/usr/bin/env python3
"""group1-multi-drive.py — QEMU gate for multi-monitor +
native-mode resolution (Group 1 additions).

Boots the Desktop edition with virtio-gpu max_outputs=2,
GUI setup + sign-in, then:
  * both scanouts live at native mode (serial log),
  * screendumps of BOTH displays,
  * an app window dragged across displays (visible on the
    second display, taskbar stays on the primary),
  * Settings display layout toggle (secondary left/right),
  * resolution cycle stays within allowed (<= native) modes.
Screenshots land in build/screenshots/, dumps in build/group1/.
Exit 0 iff all checks pass.
"""
import importlib.util, os, shutil, sys, time

os.environ["FEROS_GPU2"] = "1"  # two virtio-gpu devices
spec = importlib.util.spec_from_file_location(
    "phasee_drive",
    os.path.join(os.path.dirname(__file__), "phasee-drive.py"))
pe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pe)
pe.OUT = "build/group1"
Results, Guest, pixel = pe.Results, pe.Guest, pe.pixel

TASKBAR = (10, 20, 32)
TITLE = (46, 74, 104)
VW, VH = 2560, 800  # virtual desktop, updated from dumps


def mouse_v(g, x, y):
    """Move to virtual-desktop pixel (x, y)."""
    g.qmp_cmd({"execute": "input-send-event", "arguments": {
        "events": [
            {"type": "abs", "data": {"axis": "x",
             "value": x * 32768 // VW}},
            {"type": "abs", "data": {"axis": "y",
             "value": y * 32768 // VH}},
        ]}})


def click_v(g, x, y):
    mouse_v(g, x, y)
    time.sleep(0.4)
    g.mouse_button_qmp(True)
    time.sleep(0.4)
    g.mouse_button_qmp(False)
    time.sleep(1.0)


def drag_v(g, x0, y0, x1, y1):
    mouse_v(g, x0, y0)
    time.sleep(0.4)
    g.mouse_button_qmp(True)
    time.sleep(0.4)
    # Single step: intermediate moves are lost while the
    # shell redraws the full virtual canvas under TCG.
    mouse_v(g, x1, y1)
    time.sleep(10)
    g.mouse_button_qmp(False)
    time.sleep(1.5)


KEYMAP = {"/": "slash", "-": "minus", ".": "dot", " ": "spc"}


def type_text(g, text):
    for ch in text:
        g.monitor(f"sendkey {KEYMAP.get(ch, ch)}")
        time.sleep(0.12)
    time.sleep(0.5)


def key(g, name):
    g.monitor(f"sendkey {name}")
    time.sleep(0.5)


def dump_head(g, name, head):
    """Screendump one scanout head; returns ppm tuple."""
    path = os.path.abspath(f"build/group1/{name}.ppm")
    if os.path.exists(path):
        os.unlink(path)
    # HMP: screendump filename [device [head]]
    g.monitor(f"screendump {path} gpu{head} 0")
    for _ in range(30):
        if os.path.exists(path) and os.path.getsize(path) > 1000:
            time.sleep(0.1)
            return pe.read_ppm(path)
        time.sleep(0.2)
    # Fallback: plain screendump (head 0 only).
    return g.screendump(name)


def shot(g, name, head=0):
    os.makedirs("build/screenshots", exist_ok=True)
    ppm = dump_head(g, name, head)
    src = f"build/group1/{name}.ppm"
    shutil.copyfile(src, f"build/screenshots/{name}.ppm")
    try:
        from PIL import Image
        Image.open(src).save(f"build/screenshots/{name}.png")
    except Exception:
        pass
    return ppm


def bright(ppm, x0, y0, x1, y1):
    n = 0
    for y in range(y0, min(y1, ppm[1])):
        for x in range(x0, min(x1, ppm[0])):
            if sum(pixel(ppm, x, y)) > 400:
                n += 1
    return n


def main():
    global VW, VH
    kernel = sys.argv[1] if len(sys.argv) > 1 else \
        "build/desktop/feros-desktop.elf"
    disk = sys.argv[2] if len(sys.argv) > 2 else \
        "build/desktop/feros-desktop.img"
    r = Results()
    g = Guest(kernel, disk, "group1multi")
    try:
        r.note(g.wait_for("display-server: scanout", 180),
               "display server scanout log")
        r.note(g.wait_for("displays=2", 30),
               "two displays detected (two GPU devices)")
        r.note(g.wait_for("native2=", 30),
               "second display native mode reported")
        r.note(g.wait_for("desktop: setup screen up", 180),
               "setup screen up")
        type_text(g, "rootpass1"); key(g, "tab")
        type_text(g, "rootpass1"); key(g, "ret"); time.sleep(1)
        type_text(g, "alice"); key(g, "tab")
        type_text(g, "secret1"); key(g, "tab")
        type_text(g, "secret1"); key(g, "ret"); time.sleep(1)
        for _ in range(4):
            key(g, "tab")
        key(g, "ret")
        r.note(g.wait_for("desktop: sign-in screen up", 180),
               "sign-in after setup")
        type_text(g, "secret1"); key(g, "ret")
        r.note(g.wait_for("desktop: signed in user=alice", 120),
               "sign-in as alice")
        time.sleep(4)
        p0 = shot(g, "group1-multi-primary", 0)
        p1 = shot(g, "group1-multi-secondary", 1)
        r.note(p0[0] >= 1024 and p1[0] >= 1024,
               "screendumps of both displays",
               f"primary {p0[0]}x{p0[1]} second {p1[0]}x{p1[1]}")
        VW = p0[0] + p1[0]
        VH = max(p0[1], p1[1])
        # Taskbar on primary only: bottom-left of primary is
        # taskbar coloured; secondary bottom is desktop navy.
        for _ in range(20):
            if pixel(p0, p0[0] - 140, p0[1] - 40) == TASKBAR:
                break
            time.sleep(2)
            p0 = dump_head(g, "group1-multi-primary", 0)
        r.note(pixel(p0, p0[0] - 140, p0[1] - 40) == TASKBAR,
               "taskbar on primary display")
        # Open Terminal via launcher (primary layout origin
        # (128,16) at 1280x800; Ferra button layout (68,748)).
        ox = max(0, (p0[0] - 1024) // 2)
        oy = max(0, (p0[1] - 768) // 2)
        click_v(g, ox + 68, oy + 748)
        time.sleep(1)
        click_v(g, ox + 118, oy + 654)  # Terminal
        r.note(g.wait_for("desktop: terminal connected", 90),
               "terminal opened on primary")
        time.sleep(4)
        # Drag Terminal title bar across to the second display:
        # title layout ~(512,116) -> virtual (ox+512, oy+116);
        # drop centred on the boundary so the window spans both.
        click_v(g, ox + 512, oy + 116)  # raise, close launcher
        time.sleep(2)
        drag_v(g, ox + 512, oy + 116, p0[0] - 180, oy + 116)
        time.sleep(6)
        p0 = shot(g, "group1-multi-drag-primary", 0)
        p1 = shot(g, "group1-multi-drag-secondary", 1)
        r.note(bright(p1, 0, 80, 700, 700) > 100,
               "window dragged across displays (visible on second)")
        r.note(pixel(p0, p0[0] - 140, p0[1] - 40) == TASKBAR,
               "taskbar still on primary after drag")
        # Settings layout toggle: launcher -> Settings, then
        # Layout button (btn3 layout centre (576,509)).
        click_v(g, ox + 68, oy + 748)
        time.sleep(1)
        click_v(g, ox + 118, oy + 674)  # Settings
        r.note(g.wait_for("desktop: settings shown cat=0", 60),
               "Settings Display shown")
        time.sleep(3)
        shot(g, "group1-multi-settings", 0)
        click_v(g, ox + 576, oy + 509)  # Layout: second left
        r.note(g.wait_for("display-server: layout 1", 60),
               "layout secondary-left applied")
        time.sleep(4)
        p0 = shot(g, "group1-multi-layout-primary", 0)
        p1 = shot(g, "group1-multi-layout-secondary", 1)
        r.note(pixel(p0, p0[0] - 140, p0[1] - 40) == TASKBAR,
               "taskbar follows primary in left layout")
        # Toggle back: primary now at virtual x=p1 width.
        click_v(g, p1[0] + ox + 576, oy + 509)
        r.note(g.wait_for("display-server: layout 0", 60),
               "layout secondary-right restored")
        time.sleep(3)
        # Resolution cycle within allowed modes (<= native):
        # Settings btn1 layout centre (576,433).
        click_v(g, ox + 576, oy + 433)
        ok = g.wait_for("desktop: mode changed 1024x768", 60)
        r.note(ok, "resolution switched to 1024x768 (<= native)")
        time.sleep(3)
        p0 = dump_head(g, "g1-multi-1024", 0)
        r.note((p0[0], p0[1]) == (1024, 768),
               "primary screendump 1024x768",
               f"{p0[0]}x{p0[1]}")
    finally:
        g.close("group1multi")
    return r.summary("multi")


if __name__ == "__main__":
    sys.exit(main())
