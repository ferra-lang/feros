#!/usr/bin/env python3
"""ttf-test.py — host unit/golden test for the pure-Ferra
TrueType rasterizer (gui/ui/ttf.fer, docs/DESKTOP-UI.md
section 9).

Builds a host Ferra program from gui/ui/ttf.fer +
gui/ui/inter-ttf.fer (the embedded Inter subsets) with a
peek/poke shim matching tools/prelude.fer, renders every
desktop-charset glyph at the five shell sizes, and compares
against the pre-rendered Inter atlas (gui/ui/inter-atlas.fer,
FreeType/Pillow): advance, ink bounding box and alpha
coverage must agree within unhinted-vs-hinted tolerance, and
every Vietnamese glyph must have real ink.  Also checks
error paths (CFF/TTC/truncated/garbage fonts are rejected
with distinct codes, not crashes), the bounded LRU cache
(hits, evictions, slot bound) and the UTF-8 width API
(including invalid sequences measuring as .notdef).

Usage: python3 tests/host/ttf-test.py
Ferra binary: $FERRA, else the pinned release next to the
repo, else ~/workspace/work/ferra-lang/target/release/ferra.
Exit 0 iff all checks pass.
"""
import os
import re
import subprocess
import sys
import tempfile

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
VIETNAMESE = sorted(set(
    [ord(c) for c in "ÀÁÂÃÈÉÊÌÍÒÓÔÕÙÚÝàáâãèéêìíòóôõùúý"]
    + [0x0102, 0x0103, 0x0110, 0x0111, 0x0128, 0x0129,
       0x0168, 0x0169, 0x01A0, 0x01A1, 0x01AF, 0x01B0]
    + list(range(0x1EA0, 0x1EFA))
))
CODEPOINTS = [0] + list(range(32, 127)) + VIETNAMESE
# Shell sizes: (face, px) -- 0 Regular, 1 SemiBold.
SIZES = [(0, 11), (0, 13), (1, 13), (1, 16), (1, 20)]

results = []


def note(ok, name, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'} {name}"
          + (f" — {detail}" if detail else ""), flush=True)


def find_ferra():
    cand = [os.environ.get("FERRA"),
            os.path.expanduser(
                "~/workspace/work/ferra-lang/release/"
                "ferra-4.9.0-linux-x86_64"),
            os.path.expanduser(
                "~/workspace/work/ferra-lang/target/release/ferra")]
    for c in cand:
        if c and os.path.exists(c):
            return c
    return None


SHIM = r"""
// Host shim: same byte-buffer primitives as tools/prelude.fer.
fn poke(p: usize, i: usize, v: u8) {
    unsafe { (p as *mut u8).offset(i as isize).write(v); }
}
fn peek(p: usize, i: usize) -> u8 {
    unsafe { (p as *const u8).offset(i as isize).read() }
}
fn read_u64(p: usize) -> u64 {
    unsafe { (p as *const u64).read() }
}
fn write_u64(p: usize, v: u64) {
    unsafe { (p as *mut u64).write(v); }
}
fn hex_val(c: char) -> i32 {
    if c >= '0' && c <= '9' { return (c - '0') as i32; }
    if c >= 'a' && c <= 'f' { return (c - 'a') as i32 + 10; }
    0
}
fn hex_decode(hex: &str, dst: usize) -> usize {
    let mut n: usize = 0;
    let mut i: i32 = 0;
    while i + 1 < hex.len() {
        poke(dst, n, (hex_val(hex[i]) * 16 + hex_val(hex[i + 1])) as u8);
        n += 1;
        i += 2;
    }
    n
}
fn print_hex_digit(v: i32) {
    if v == 0 { print!("0"); } else if v == 1 { print!("1"); }
    else if v == 2 { print!("2"); } else if v == 3 { print!("3"); }
    else if v == 4 { print!("4"); } else if v == 5 { print!("5"); }
    else if v == 6 { print!("6"); } else if v == 7 { print!("7"); }
    else if v == 8 { print!("8"); } else if v == 9 { print!("9"); }
    else if v == 10 { print!("a"); } else if v == 11 { print!("b"); }
    else if v == 12 { print!("c"); } else if v == 13 { print!("d"); }
    else if v == 14 { print!("e"); } else { print!("f"); }
}
fn print_hex_byte(v: i32) {
    print_hex_digit(v / 16);
    print_hex_digit(v % 16);
}
"""


def build_test_program(tmp):
    ttf = open(os.path.join(ROOT, "gui/ui/ttf.fer")).read()
    data = open(os.path.join(ROOT, "gui/ui/inter-ttf.fer")).read()
    cps = ", ".join(str(cp) for cp in CODEPOINTS)
    main = r"""
fn main() {
    let mut arena: Vec<u64> = Vec::new();
    let mut i: usize = 0;
    while i < 36000 {
        arena.push(0u64);
        i += 1;
    }
    let fonts: usize = unsafe { (&raw const arena[0]) as usize };
    ttf_fonts_init(fonts);
    let n0 = hex_decode(inter_ttf_regular(), ttf_font_ptr(fonts, 0));
    let n1 = hex_decode(inter_ttf_semibold(), ttf_font_ptr(fonts, 1));
    let r0 = ttf_init_face(fonts, 0, ttf_font_ptr(fonts, 0), n0);
    let r1 = ttf_init_face(fonts, 1, ttf_font_ptr(fonts, 1), n1);
    println!("init {} {} {} {}", r0, r1, n0, n1);
    let cps: [i32; NCP] = [CPS];
    let faces: [usize; 5] = [0, 0, 1, 1, 1];
    let pxs: [i32; 5] = [11, 13, 13, 16, 20];
    let mut s: usize = 0;
    while s < 5 {
        let mut k: usize = 0;
        while k < NCP {
            let cp = cps[k];
            let slot = ttf_glyph(fonts, faces[s], pxs[s], cp);
            if slot < 0 {
                println!("G {} {} {} err {}", s, pxs[s], cp, slot);
            } else {
                let adv = ttf_slot_metric(fonts, slot as usize, 0);
                let bx = ttf_slot_metric(fonts, slot as usize, 1);
                let by = ttf_slot_metric(fonts, slot as usize, 2);
                let w = ttf_slot_metric(fonts, slot as usize, 3);
                let h = ttf_slot_metric(fonts, slot as usize, 4);
                print!("G {} {} {} {} {} {} {} {} ", s, pxs[s], cp,
                       adv, bx, by, w, h);
                let alpha = ttf_slot_alpha(fonts, slot as usize);
                let mut j: i32 = 0;
                while j < w * h {
                    print_hex_byte(peek(alpha, j as usize) as i32);
                    j += 1;
                }
                println!("");
            }
            k += 1;
        }
        s += 1;
    }
    // Cache behaviour: same glyph again is a hit; rendering
    // far more distinct glyphs than entries evicts, bounded.
    let hits0 = ttf_stats(fonts, 0);
    let _a = ttf_glyph(fonts, 0, 13, 65);
    let _b = ttf_glyph(fonts, 0, 13, 65);
    let _c = ttf_glyph(fonts, 0, 13, 65);
    println!("cache hits-delta {} misses {} evictions {}",
             ttf_stats(fonts, 0) - hits0, ttf_stats(fonts, 1),
             ttf_stats(fonts, 2));
    // UTF-8 width API (Vietnamese + invalid bytes).
    println!("width viet {} ascii {} empty {}",
             ttf_text_width(fonts, 0, 13, "Tiếng Việt"),
             ttf_text_width(fonts, 0, 13, "Files"),
             ttf_text_width(fonts, 0, 13, ""));
    let buf = fonts + 512 + 128;
    poke(buf, 0, 65u8);          // 'A'
    poke(buf, 1, 255u8);         // invalid byte -> .notdef
    poke(buf, 2, 225u8);        // truncated 3-byte seq
    poke(buf, 3, 186u8);
    poke(buf, 4, 0u8);
    println!("width invalid {} notdef {}",
             ttf_buf_width(fonts, 0, 13, buf, 16),
             ttf_advance_px(fonts, 0, 13, 0));
    // Error paths on mutated copies in the other face slot.
    let fp = ttf_font_ptr(fonts, 1);
    // CFF: 'OTTO' sfnt version.
    poke(fp, 0, 79u8); poke(fp, 1, 84u8);
    poke(fp, 2, 84u8); poke(fp, 3, 79u8);
    println!("err cff {}", ttf_init_face(fonts, 1, fp, n1));
    // Collection: 'ttcf'.
    poke(fp, 0, 116u8); poke(fp, 1, 116u8);
    poke(fp, 2, 99u8); poke(fp, 3, 102u8);
    println!("err ttc {}", ttf_init_face(fonts, 1, fp, n1));
    // Garbage version.
    poke(fp, 0, 1u8); poke(fp, 1, 2u8);
    poke(fp, 2, 3u8); poke(fp, 3, 4u8);
    println!("err garbage {}", ttf_init_face(fonts, 1, fp, n1));
    // Truncated: valid header, directory cut off.
    let _n = hex_decode(inter_ttf_semibold(), fp);
    println!("err trunc {}", ttf_init_face(fonts, 1, fp, 40));
    println!("err empty {}", ttf_init_face(fonts, 1, fp, 0));
    // Corrupt a table offset (first directory record) to
    // point outside the font.
    poke(fp, 20, 255u8); poke(fp, 21, 255u8);
    poke(fp, 22, 255u8); poke(fp, 23, 255u8);
    println!("err badoffset {}", ttf_init_face(fonts, 1, fp, n1));
    // Face 0 must still work after all that.
    println!("face0 still {}", ttf_glyph(fonts, 0, 13, 7871));
    println!("done");
}
"""
    main = main.replace("NCP", str(len(CODEPOINTS)))
    main = main.replace("CPS", cps)
    src = os.path.join(tmp, "ttf-test.fer")
    with open(src, "w") as f:
        f.write(SHIM + data + ttf + main)
    return src


def parse_atlas():
    """size -> {cp: (adv,bx,by,w,h,alpha bytes)} from the
    generated atlas source."""
    text = open(os.path.join(ROOT, "gui/ui/inter-atlas.fer")).read()

    def blob(name):
        m = re.search(rf"fn {name}\(\) -> &str \{{\s*\"([0-9a-f]+)\"",
                      text)
        return bytes.fromhex(m.group(1))

    cps_raw = blob("inter_codepoints")
    cps = [cps_raw[i] | (cps_raw[i + 1] << 8)
           for i in range(0, len(cps_raw), 2)]
    sizes = []
    for s in range(5):
        metrics = blob(f"inter_metrics_{s}")
        alpha = blob(f"inter_alpha_{s}")
        glyphs = {}
        for gi, cp in enumerate(cps):
            m = metrics[gi * 7:(gi + 1) * 7]
            adv, bx, by, w, h = m[0], m[1] - 8, m[2] - 32, m[3], m[4]
            off = m[5] | (m[6] << 8)
            glyphs[cp] = (adv, bx, by, w, h, alpha[off:off + w * h])
        sizes.append(glyphs)
    return sizes


def alpha_at(glyph, x, y):
    adv, bx, by, w, h, alpha = glyph
    if bx <= x < bx + w and by <= y < by + h:
        return alpha[(y - by) * w + (x - bx)]
    return 0


def main():
    ferra = find_ferra()
    if not ferra:
        print("SKIP: ferra binary not found (set $FERRA)")
        return 2
    with tempfile.TemporaryDirectory() as tmp:
        src = build_test_program(tmp)
        exe = os.path.join(tmp, "ttf-test")
        build = subprocess.run([ferra, "build", src, "--output", exe],
                               capture_output=True, text=True)
        if build.returncode != 0:
            print(build.stdout[-4000:], build.stderr[-4000:])
            note(False, "host Ferra build of ttf.fer")
            return 1
        run = subprocess.run([exe], capture_output=True, text=True,
                             timeout=300)
    lines = run.stdout.splitlines()
    note(run.returncode == 0 and lines and lines[-1] == "done",
         "rasterizer program runs to completion",
         f"rc={run.returncode} lines={len(lines)}")
    init = [l for l in lines if l.startswith("init ")]
    note(init and init[0].split()[1:3] == ["0", "0"],
         "both Inter subset faces parse (TTF_OK)",
         init[0] if init else "no init line")

    rendered = {}
    errors = 0
    for line in lines:
        if not line.startswith("G "):
            continue
        parts = line.split(" ")
        if parts[4] == "err":
            errors += 1
            continue
        size, px, cp = int(parts[1]), int(parts[2]), int(parts[3])
        adv, bx, by, w, h = (int(x) for x in parts[4:9])
        alpha = bytes.fromhex(parts[9]) if len(parts) > 9 else b""
        rendered[(size, cp)] = (adv, bx, by, w, h, alpha)
    note(errors == 0 and len(rendered) == 5 * len(CODEPOINTS),
         "all 230 glyphs render at all 5 shell sizes",
         f"rendered={len(rendered)} errors={errors}")

    atlas = parse_atlas()
    adv_exact = adv_off1 = adv_bad = 0
    mae_total = 0.0
    mae_n = 0
    mae_worst = (0.0, None)
    bbox_bad = 0
    viet_ink_missing = []
    space_ink = []
    for size in range(5):
        for cp in CODEPOINTS:
            got = rendered.get((size, cp))
            want = atlas[size][cp]
            if got is None:
                continue
            d = abs(got[0] - want[0])
            if d == 0:
                adv_exact += 1
            elif d == 1:
                adv_off1 += 1
            else:
                adv_bad += 1
            # FreeType hinting snaps stems/cap-height to the
            # pixel grid (atlas 'A' ink is 11px tall at 13px
            # em; the unhinted outline is 9.5px), so bearing_y
            # may differ by 2px, and stacked Vietnamese
            # diacritics compress by up to 3px of height at
            # 20px.  Anything larger is a bug
            # (stray outline point, wrong transform).
            if (abs(got[1] - want[1]) > 1 or abs(got[2] - want[2]) > 2
                    or abs(got[3] - want[3]) > 2
                    or abs(got[4] - want[4]) > 3):
                bbox_bad += 1
            # Alpha MAE on the union ink box (pen/baseline
            # aligned); unhinted vs FreeType-hinted rendering
            # differs at edges, so this is a coverage check,
            # not byte equality.
            x0 = min(got[1], want[1])
            x1 = max(got[1] + got[3], want[1] + want[3])
            y0 = min(got[2], want[2])
            y1 = max(got[2] + got[4], want[2] + want[4])
            if x1 > x0 and y1 > y0:
                err = sum(
                    abs(alpha_at(got, x, y) - alpha_at(want, x, y))
                    for y in range(y0, y1) for x in range(x0, x1))
                mae = err / ((x1 - x0) * (y1 - y0))
                mae_total += mae
                mae_n += 1
                if mae > mae_worst[0]:
                    mae_worst = (mae, (size, cp))
            if cp in VIETNAMESE and sum(got[5]) == 0:
                viet_ink_missing.append((size, cp))
            if cp == 32 and sum(got[5]) != 0:
                space_ink.append(size)
    total = 5 * len(CODEPOINTS)
    note(adv_bad == 0,
         "advances match atlas (exact or off-by-one rounding)",
         f"exact={adv_exact}/{total} off1={adv_off1} bad={adv_bad}")
    note(bbox_bad == 0,
         "ink bounding boxes within hinting tolerance of atlas",
         f"bad={bbox_bad}/{total}")
    mean_mae = mae_total / mae_n if mae_n else 999
    note(mean_mae < 30,
         "alpha coverage close to FreeType atlas (mean MAE)",
         f"mean={mean_mae:.1f} worst={mae_worst[0]:.1f} "
         f"at size/cp={mae_worst[1]}")
    note(not viet_ink_missing,
         "every Vietnamese glyph has ink at every size",
         f"missing={viet_ink_missing[:5]}")
    note(not space_ink, "space renders empty", str(space_ink))

    cache = [l for l in lines if l.startswith("cache ")]
    ok = False
    detail = cache[0] if cache else "no cache line"
    if cache:
        p = cache[0].split()
        hits_delta, evictions = int(p[2]), int(p[6])
        ok = hits_delta == 2 and evictions > 0
        detail += f" (entries cap 80)"
    note(ok, "bounded LRU cache: hits + evictions", detail)

    width = [l for l in lines if l.startswith("width ")]
    # "Tiếng Việt" at 13px Regular must be wider than "Files"
    # and non-zero; invalid bytes measure A + 2x .notdef
    # (0xFF invalid, then truncated E1 BA = 2 invalid bytes?
    # E1 BA needs a third continuation byte; NUL ends it, so
    # E1 is invalid and BA is a stray continuation: also
    # invalid.  Total A + 3*.notdef is wrong; the decoder
    # resyncs per byte: FF, E1, BA = 3 .notdef.)
    ok = False
    detail = " | ".join(width)
    if len(width) == 2:
        viet = int(width[0].split()[2])
        ascii_w = int(width[0].split()[4])
        empty = int(width[0].split()[6])
        invalid = int(width[1].split()[2])
        notdef = int(width[1].split()[4])
        a_adv = rendered[(1, 65)][0]
        ok = (viet > ascii_w > 0 and empty == 0
              and invalid == a_adv + 3 * notdef)
    note(ok, "UTF-8 width API (Vietnamese, invalid -> .notdef)",
         detail)

    errs = {l.split()[1]: int(l.split()[2])
            for l in lines if l.startswith("err ")}
    note(errs.get("cff") == -2, "CFF font rejected (TTF_ERR_CFF)",
         str(errs))
    note(errs.get("ttc") == -3, "TTC rejected (TTF_ERR_TTC)")
    note(errs.get("garbage") == -1, "garbage sfnt rejected")
    note(errs.get("trunc", 0) < 0 and errs.get("empty", 0) < 0,
         "truncated/empty font rejected")
    note(errs.get("badoffset", 0) < 0,
         "out-of-bounds table offset rejected")
    note(any(l.startswith("face0 still ") and
             int(l.split()[2]) >= 0 for l in lines),
         "good face unaffected by bad-face rejects")

    passed = sum(results)
    print(f"ttf-test: {passed}/{len(results)} passed")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
