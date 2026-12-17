#!/usr/bin/env python3
"""ferbrowser-drive.py — QEMU gate for the FerBrowser shell
(Stage 6, gui/browser). Boots the Desktop edition on a fresh
image, completes GUI setup, logs in on the console, launches
/bin/ferbrowser, and drives it with QMP mouse + sendkey:
built-in home page, link click to the embedded example.com
fixture, back/forward, new tab, plain HTTP from a host server
(guest reaches it at 10.0.2.2), link navigation over HTTP,
reload, local file:// page, HTTPS honest error page, tab
close, window close. Screendump pixel probes + serial lines;
the example-page screenshot lands in
build/screenshots/ferbrowser-feros.png. Dumps in
build/ferbrowser/."""
import http.server, importlib.util, os, struct, sys, threading, time, zlib

spec = importlib.util.spec_from_file_location(
    "phasee_drive",
    os.path.join(os.path.dirname(__file__), "phasee-drive.py"))
pe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pe)
pe.OUT = "build/ferbrowser"
Results, Guest, pixel = pe.Results, pe.Guest, pe.pixel

WIN_X, WIN_Y = 32, 56          # window position (body main)
TITLE = (46, 74, 104)
EXAMPLE_BG = (238, 238, 238)   # #eee canvas of example.com
HTTP_PORT = 8901

PAGES = {
    "/": (b"<title>Gate Page</title><h1>Gate Page</h1>"
          b"<p>served over plain HTTP from the host</p>"
          b"<p><a href='/two'>second page</a></p>"),
    "/two": (b"<title>Second Page</title><h1>Second</h1>"
             b"<p>chunked-free second page</p>"),
}

class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = PAGES.get(self.path)
        if body is None:
            self.send_response(404); self.end_headers(); return
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *a):
        pass

SCREEN = [1280, 800]  # updated from the first screendump

def click(g, x, y):
    g.qmp_cmd({"execute": "input-send-event", "arguments": {
        "events": [
            {"type": "abs", "data": {"axis": "x",
             "value": x * 32768 // SCREEN[0]}},
            {"type": "abs", "data": {"axis": "y",
             "value": y * 32768 // SCREEN[1]}},
        ]}})
    time.sleep(0.4)
    g.mouse_button_qmp(True)
    time.sleep(0.4)
    g.mouse_button_qmp(False)
    time.sleep(0.8)

KEYMAP = {"/": "slash", "-": "minus", ".": "dot", " ": "spc",
          "_": "shift-minus", ":": "shift-semicolon"}
def type_text(g, text):
    for ch in text:
        g.monitor(f"sendkey {KEYMAP.get(ch, ch)}")
        time.sleep(0.12)
    time.sleep(0.5)

def dark_pixels(ppm, x0, y0, x1, y1):
    n = 0
    for y in range(y0, y1):
        for x in range(x0, x1):
            r, gg, b = pixel(ppm, x, y)
            if r < 100 and gg < 100 and b < 100:
                n += 1
    return n

def save_png(ppm, path):
    w, h, px = ppm
    raw = b"".join(b"\x00" + px[y * w * 3:(y + 1) * w * 3]
                   for y in range(h))
    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)
    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw, 6))
           + chunk(b"IEND", b""))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(png)

def main():
    kernel = sys.argv[1] if len(sys.argv) > 1 else \
        "build/desktop/feros-desktop.elf"
    disk = sys.argv[2] if len(sys.argv) > 2 else \
        "build/desktop/feros-desktop.img"
    r = Results()
    server = http.server.HTTPServer(("127.0.0.1", HTTP_PORT), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    g = Guest(kernel, disk, "ferbrowser")
    try:
        if not pe.boot(r, g, "ferbrowser"):
            return r.summary("ferbrowser")
        # GUI setup with generous waits: Argon2id hashing in the
        # wizard takes seconds of guest time, and keystrokes
        # typed during it can be lost under host CPU contention.
        r.note(g.wait_for("desktop: setup screen up", 240),
               "setup screen up on fresh image")
        time.sleep(3)
        type_text(g, "rootpass1"); g.monitor("sendkey tab"); time.sleep(1)
        type_text(g, "rootpass1"); g.monitor("sendkey ret")
        time.sleep(25)
        type_text(g, "alice"); g.monitor("sendkey tab"); time.sleep(1)
        type_text(g, "secret1"); g.monitor("sendkey tab"); time.sleep(1)
        type_text(g, "secret1"); g.monitor("sendkey ret")
        time.sleep(25)
        for _ in range(4):
            g.monitor("sendkey tab"); time.sleep(0.6)
        g.monitor("sendkey ret")
        r.note(g.wait_for("desktop: sign-in screen up", 240),
               "desktop shell sign-in screen")
        r.note(b"setup complete user=alice" in g.buf,
               "GUI setup complete")
        # GUI sign-in (alice prefilled, password focused): the
        # shell layer covers client windows until signed in.
        time.sleep(2)
        type_text(g, "secret1")
        g.monitor("sendkey ret")
        r.note(g.wait_for("desktop: signed in user=alice", 240),
               "GUI sign-in")
        time.sleep(3)
        # Console login: the prompt can interleave with DHCP logs
        # before the sign-in screen, so do not wait_for it.
        time.sleep(2)
        g.pump(1)
        g.send("root")
        r.note(g.wait_for("Password: ", 60), "console password prompt")
        g.send("rootpass1")
        r.note(g.wait_for("Welcome, root (uid=0)", 120),
               "console login as root")
        r.note(g.wait_for("feros# ", 30), "console shell prompt")
        # Local file fixture for the file:// check.
        g.send("echo '<title>Local File</title><h1>Local</h1>' "
               "> /tmp/gate.html")
        r.note(g.wait_for("feros# ", 30), "wrote /tmp/gate.html")
        g.send("ferbrowser about:home")
        r.note(g.wait_for("ferbrowser: window up", 60), "window up")
        r.note(g.wait_for(
            "ferbrowser: navigate about:home title=FerBrowser Home", 60),
            "home page rendered by core")
        time.sleep(8)
        ppm = g.screendump("ferbrowser-home")
        SCREEN[0], SCREEN[1] = ppm[0], ppm[1]
        r.note(True, f"screen {ppm[0]}x{ppm[1]}")
        r.note(pixel(ppm, WIN_X + 5, WIN_Y + 5) == TITLE,
               "title bar colour", str(pixel(ppm, WIN_X + 5, WIN_Y + 5)))
        dark = dark_pixels(ppm, WIN_X + 100, WIN_Y + 96,
                           WIN_X + 850, WIN_Y + 612)
        r.note(2000 < dark < 200000, "home page text pixels", f"dark={dark}")
        # Click the "Example Domain" link (run at viewport
        # x=193 y=208, measured with the core on Linux).
        click(g, WIN_X + 225, WIN_Y + 96 + 200)
        r.note(g.wait_for("ferbrowser: link about:example", 30),
               "link click hit")
        r.note(g.wait_for(
            "navigate about:example title=Example Domain", 90),
            "example fixture rendered")
        time.sleep(8)
        ppm = g.screendump("ferbrowser-example")
        r.note(pixel(ppm, WIN_X + 20, WIN_Y + 110) == EXAMPLE_BG,
               "example #eee canvas",
               str(pixel(ppm, WIN_X + 20, WIN_Y + 110)))
        save_png(ppm, "build/screenshots/ferbrowser-feros.png")
        r.note(os.path.getsize(
            "build/screenshots/ferbrowser-feros.png") > 10000,
            "screenshot build/screenshots/ferbrowser-feros.png")
        # Back, then forward.
        click(g, WIN_X + 26, WIN_Y + 77)
        r.note(g.wait_for("ferbrowser: back to about:home", 30),
               "back button")
        r.note(g.wait_for("title=FerBrowser Home", 90), "back renders")
        click(g, WIN_X + 66, WIN_Y + 77)
        r.note(g.wait_for("ferbrowser: forward to about:example", 30),
               "forward button")
        r.note(g.wait_for("title=Example Domain", 90),
               "forward renders")
        # New tab, address-bar navigation over plain HTTP.
        click(g, WIN_X + 175, WIN_Y + 43)
        r.note(g.wait_for("ferbrowser: new tab 2", 30), "new tab")
        r.note(g.wait_for("title=FerBrowser Home", 90),
               "new tab home")
        click(g, WIN_X + 500, WIN_Y + 77)
        type_text(g, f"http://10.0.2.2:{HTTP_PORT}/")
        g.monitor("sendkey ret")
        r.note(g.wait_for("title=Gate Page", 90),
               "plain HTTP fetch + render")
        time.sleep(2)
        ppm = g.screendump("ferbrowser-http")
        dark = dark_pixels(ppm, WIN_X, WIN_Y + 96,
                           WIN_X + 500, WIN_Y + 400)
        r.note(dark > 500, "HTTP page text pixels", f"dark={dark}")
        # Link over HTTP (run at viewport x=8 y=131).
        click(g, WIN_X + 36, WIN_Y + 96 + 124)
        r.note(g.wait_for("title=Second Page", 90),
               "HTTP link navigation")
        # Reload.
        click(g, WIN_X + 106, WIN_Y + 77)
        r.note(g.wait_for("ferbrowser: reload http://", 30), "reload")
        r.note(g.wait_for("title=Second Page", 90), "reload renders")
        # Local file via address bar (Ctrl+L selects).
        g.monitor("sendkey ctrl-l"); time.sleep(0.5)
        type_text(g, "file:///tmp/gate.html")
        g.monitor("sendkey ret")
        r.note(g.wait_for("title=Local File", 90), "file:// page")
        # HTTPS: honest error page, no fake success.
        g.monitor("sendkey ctrl-l"); time.sleep(0.5)
        type_text(g, "https://example.com/")
        g.monitor("sendkey ret")
        r.note(g.wait_for("title=HTTPS is not wired on FerOS yet", 30),
               "HTTPS honest error page")
        # Close tab (Ctrl+W), then close the window.
        g.monitor("sendkey ctrl-w"); time.sleep(0.5)
        r.note(g.wait_for("ferbrowser: close tab, 1 left", 30),
               "close tab")
        click(g, WIN_X + 947, WIN_Y + 14)
        r.note(g.wait_for("ferbrowser: close box, exiting", 30),
               "close box exits")
        r.note(g.wait_for("feros# ", 30), "shell prompt back")
    finally:
        g.close("ferbrowser")
        server.shutdown()
    return r.summary("ferbrowser")

if __name__ == "__main__":
    sys.exit(main())
