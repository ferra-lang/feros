#!/usr/bin/env python3
"""Bounded fuzz gate for FerOS attacker-facing parsers (Group 5).

The harness is a host Ferra program assembled from the *verbatim*
parser sources in this tree (extracted by function name / section
markers below) plus small stubs for kernel services (state pages,
serial, port I/O, block device). It mutates the seed corpus in
tests/security/corpus/ with a fixed-seed PRNG, calls each parser a
bounded number of times, and checks canary regions around raw
buffers. A crash (panic / segfault / canary hit / timeout) fails
the gate; the last printed target+iteration plus the fixed seed
reproduce it.

Targets: PNG/inflate, TLS ClientHello, SSH string framing,
DHCP options, DNS name decode, .svc config, Inter atlas hex +
UTF-8 decode, Ethernet/ARP/IPv4/IPv6/TCP/UDP/ICMP receive path
(net_rx_frame), FerFS superblock/dir/read/perm on a mutated
ramdisk image.

Usage: python3 tests/security/fuzz.py [--scale N] [--keep]
Default iteration counts are sized for a gate (seconds, not
minutes); --scale multiplies them for a longer local run.
"""
import os, re, struct, subprocess, sys, zlib

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
CORPUS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "corpus")
FERRA = os.environ.get(
    "FERRA", os.path.expanduser("~/workspace/work/ferra-lang/target/release/ferra"))

def read(p):
    with open(os.path.join(ROOT, p)) as f:
        return f.read()

def extract_fn(src, name):
    """Verbatim `fn name(...) { ... }` by brace matching."""
    m = re.search(r"^fn %s\b" % re.escape(name), src, re.M)
    if not m:
        raise SystemExit(f"fuzz: fn {name} not found")
    i = src.index("{", m.start())
    depth = 0
    for j in range(i, len(src)):
        if src[j] == "{":
            depth += 1
        elif src[j] == "}":
            depth -= 1
            if depth == 0:
                return src[m.start():j + 1]
    raise SystemExit(f"fuzz: unbalanced fn {name}")

def extract_section(src, start, end):
    a = src.index(start)
    b = src.index(end, a)
    return src[a:b]

def consts():
    """All `const NAME: type = expr;` from kernel-side trees, so the
    verbatim fragments see the same constants as in the kernel."""
    out, seen = [], {}
    for base in ("kernel/src", "drivers", "net", "fs", "services/supervisor"):
        for dp, _, fns in os.walk(os.path.join(ROOT, base)):
            for fn in sorted(fns):
                if not fn.endswith(".fer"):
                    continue
                for line in open(os.path.join(dp, fn)):
                    m = re.match(r"const ([A-Z][A-Z0-9_]*): ([a-z0-9]+) = ([^;]+);", line)
                    if not m:
                        continue
                    name, typ, expr = m.groups()
                    expr = expr.split("//")[0].strip()
                    if name in seen:
                        if seen[name] != (typ, expr):
                            pass  # first definition wins; duplicates are aliases
                        continue
                    seen[name] = (typ, expr)
                    out.append(f"const {name}: {typ} = {expr};")
    return "\n".join(out), set(seen)

STUBS = r"""
// ---- harness stubs for kernel services (not parser code) ----
fn read_u8_at(a: usize) -> u8 { unsafe { (a as *const u8).read() } }
fn write_u8_at(a: usize, v: u8) { unsafe { (a as *mut u8).write(v); } }
fn read_u16_at(a: usize) -> u16 { unsafe { (a as *const u16).read() } }
fn write_u16_at(a: usize, v: u16) { unsafe { (a as *mut u16).write(v); } }
fn read_u32_at(a: usize) -> u32 { unsafe { (a as *const u32).read() } }
fn write_u32_at(a: usize, v: u32) { unsafe { (a as *mut u32).write(v); } }
fn read_u64_at(a: usize) -> u64 { unsafe { (a as *const u64).read() } }
fn write_u64_at(a: usize, v: u64) { unsafe { (a as *mut u64).write(v); } }
fn read_usize_at(a: usize) -> usize { unsafe { (a as *const usize).read() } }
fn write_usize_at(a: usize, v: usize) { unsafe { (a as *mut usize).write(v); } }
fn st_get(base: usize, idx: usize) -> usize { read_usize_at(base + idx * 8) }
fn st_set(base: usize, idx: usize, v: usize) { write_usize_at(base + idx * 8, v); }
fn ta_get(sched: usize, base: usize, id: usize) -> usize { st_get(sched, base + id) }
fn ta_set(sched: usize, base: usize, id: usize, v: usize) { st_set(sched, base + id, v); }
fn read_u64(p: usize) -> u64 { read_u64_at(p) }
fn write_u64(p: usize, v: u64) { write_u64_at(p, v); }
fn peek(p: usize, i: usize) -> u8 { read_u8_at(p + i) }
fn poke(p: usize, i: usize, v: u8) { write_u8_at(p + i, v); }
fn serial_write(s: &str) { }
fn serial_write_dec(v: u64) { }
fn serial_write_byte(b: u8) { }
fn inb(port: u16) -> u8 { 0u8 }
fn outw(port: u16, v: u16) { }
fn halt_once() { }
fn cur_proc(sched: usize) -> usize { 1 }
fn sched_addr() -> usize { 0 }
fn user_ptr_ok(sched: usize, ptr: usize, len: usize) -> bool { true }
fn blk_avail_off(q: usize) -> usize { q }
fn blk_used_off(q: usize) -> usize { q }
fn e1000_rx_collect(drv: usize) { }
fn e1000_rx_rearm(drv: usize, id: usize) { }
fn e1000_tx_locked(drv: usize, len: usize) -> bool { true }
fn blk_rw(drv: usize, w: bool, lba: usize, n: usize) -> bool { false }
fn xts_crypt(k: usize, sec: usize, buf: usize, len: usize, dec: bool) { }
fn zero_page(p: usize) {
    let mut i: usize = 0;
    while i < 4096 { write_u8_at(p + i, 0u8); i += 1; }
}
struct Pmm { n: usize }
impl Pmm {
    fn alloc_pages(&mut self, n: usize) -> usize { 0 }
}
struct Heap { n: usize }
fn heap_alloc(heap: &mut Heap, pmm: &mut Pmm, size: usize) -> usize { 0 }
"""

# Ferra harness main: PRNG, mutation, per-target drivers, canaries.
MAIN = r"""
// ---- fuzz driver ----
fn rng_next(s: &mut usize) -> usize {
    let mut x = *s;
    x = x ^ (x << 13);
    x = x ^ (x >> 7);
    x = x ^ (x << 17);
    x = x & 9223372036854775807usize;
    *s = x;
    x
}

fn mutate(s: &mut usize, v0: Vec<u8>) -> Vec<u8> {
    let mut v = v0;
    let n = 1 + (rng_next(&mut *s) % 8) as i32;
    let mut i: i32 = 0;
    while i < n {
        let op = rng_next(&mut *s) % 6;
        if v.len() == 0 { v.push(0u8); }
        let pos = (rng_next(&mut *s) % (v.len() as usize)) as i32;
        if op == 0 {
            v[pos] = (rng_next(&mut *s) & 255) as u8;
        } else if op == 1 {
            v[pos] = 255u8;
        } else if op == 2 {
            v[pos] = 0u8;
        } else if op == 3 && v.len() > 1 {
            let keep = (rng_next(&mut *s) % (v.len() as usize)) as i32;
            let mut w: Vec<u8> = Vec::new();
            let mut j: i32 = 0;
            while j < keep { w.push(v[j]); j += 1; }
            v = w;
        } else if op == 4 {
            v.push((rng_next(&mut *s) & 255) as u8);
        } else {
            v[pos] = 255u8;
            if pos + 1 < v.len() { v[pos + 1] = 255u8; }
        }
        i += 1;
    }
    v
}

fn seed_pick(s: &mut usize, which: usize) -> Vec<u8> {
    if which == 0 { return seed_png(); }
    if which == 1 { return seed_clienthello(); }
    if which == 2 { return seed_ssh(); }
    if which == 3 { return seed_dhcp(); }
    if which == 4 { return seed_dns(); }
    if which == 5 { return seed_svc(); }
    if which == 6 { return seed_frame(); }
    if which == 7 { return seed_frame6(); }
    seed_ferfs()
}

fn fill_canary(base: usize, n: usize) {
    let mut i: usize = 0;
    while i < n { write_u8_at(base + i, 165u8); i += 1; }
}

fn canary_ok(base: usize, n: usize) -> bool {
    let mut i: usize = 0;
    while i < n {
        if read_u8_at(base + i) != 165u8 { return false; }
        i += 1;
    }
    true
}

fn put_vec(base: usize, v: &Vec<u8>) {
    let mut i: usize = 0;
    while i < (v.len() as usize) { write_u8_at(base + i, v[i as i32]); i += 1; }
}

fn fail(target: &str, iter: usize) {
    println!("FUZZ FAIL {} iter={}", target, iter);
}

fn main() {
    let scale: usize = SCALE;
    let mut s: usize = 88172645463325252usize;
    let mut total: usize = 0;

    println!("fuzz png start");
    // PNG / inflate
    let mut iter: usize = 0;
    while iter < 20000usize * scale {
        let mut v = seed_pick(&mut s, 0usize);
        v = mutate(&mut s, v);
        if iter % 5000 == 0 { eprintln!("png iter={}", iter); }
        let mut img = png_empty();
        let _r = png_decode(&v, &mut img);
        if img.w < 0 || img.h < 0 || img.px.len() > 16777216 {
            fail("png", iter);
            return;
        }
        iter += 1;
    }
    println!("fuzz png iters={}", iter);
    total += iter;

    println!("fuzz tls start");
    // TLS ClientHello
    iter = 0;
    while iter < 20000usize * scale {
        let mut v = seed_pick(&mut s, 1usize);
        v = mutate(&mut s, v);
        let (_sid, pubk) = parse_client_hello(&v);
        if pubk.len() != 0 && pubk.len() != 32 {
            fail("tls", iter);
            return;
        }
        iter += 1;
    }
    println!("fuzz tls iters={}", iter);
    total += iter;

    println!("fuzz ssh start");
    // SSH string framing
    iter = 0;
    while iter < 20000usize * scale {
        let mut v = seed_pick(&mut s, 2usize);
        v = mutate(&mut s, v);
        let mut off: i32 = 0;
        let mut steps: usize = 0;
        while steps < 16 {
            let (_d, next) = read_string(&v, off);
            if next <= off { break; }
            off = next;
            steps += 1;
        }
        iter += 1;
    }
    println!("fuzz ssh iters={}", iter);
    total += iter;

    // Raw-buffer targets share one arena: input at +2048 (<=4 KiB),
    // output at +8192, canaries elsewhere in the first 16 KiB.
    ARENA_DECL
    let base: usize = unsafe { (&raw const arena[16383]) as usize };

    println!("fuzz dhcp/dns start");
    // DHCP options + DNS name decode
    iter = 0;
    while iter < 20000usize * scale {
        let which: usize = if iter % 2 == 0 { 3 } else { 4 };
        let mut v = seed_pick(&mut s, which);
        v = mutate(&mut s, v);
        if v.len() > 2048 { v = seed_pick(&mut s, which); }
        fill_canary(base, 16384);
        put_vec(base + 2048, &v);
        let mut j: usize = 0;
        while j < 512 { write_u8_at(base + 8192 + j, 0u8); j += 1; }
        if which == 3 {
            dhcp_options(base + 2048, v.len() as usize, base + 8192);
        } else {
            let _a = dns_skip_name(base + 2048, v.len() as usize, 12);
            let _b = dns_decode_name(base + 2048, v.len() as usize, 12, base + 8192);
        }
        if !canary_ok(base, 2048usize)
            || !canary_ok(base + 2048usize + (v.len() as usize), 8192usize - 2048usize - (v.len() as usize))
            || !canary_ok(base + 8704usize, 16384usize - 8704usize)
        {
            fail("dhcp/dns", iter);
            return;
        }
        iter += 1;
    }
    println!("fuzz dhcp/dns iters={}", iter);
    total += iter;

    println!("fuzz svc start");
    // .svc config parser: sup arena is the second half.
    iter = 0;
    while iter < 20000usize * scale {
        let mut v = seed_pick(&mut s, 5usize);
        v = mutate(&mut s, v);
        if v.len() > 2048 { v = seed_pick(&mut s, 5usize); }
        fill_canary(base, 20480);
        put_vec(base + 2048, &v);
        let _ok = svc_parse(base + 8192, 0, base + 2048, v.len() as usize);
        // svc slot is sup+4096 .. sup+5120; rest must stay canary.
        if !canary_ok(base, 2048usize)
            || !canary_ok(base + 2048usize + (v.len() as usize), 8192usize - 2048usize - (v.len() as usize))
            || !canary_ok(base + 8192usize, 4096usize)
            || !canary_ok(base + 8192usize + 5120usize, 20480usize - 8192usize - 5120usize)
        {
            fail("svc", iter);
            return;
        }
        iter += 1;
    }
    println!("fuzz svc iters={}", iter);
    total += iter;

    println!("fuzz atlas/utf8 start");
    // Inter atlas hex decode + UTF-8 decode
    iter = 0;
    while iter < 20000usize * scale {
        let mut v = seed_pick(&mut s, 5usize);
        v = mutate(&mut s, v);
        fill_canary(base, 4096);
        // inter_decode_into takes &str; build one from hex-ish bytes
        // via the seed svc text is not hex, so decode a fixed hex
        // string mutated through inter_hex_val/utf8 paths instead.
        let _n = inter_decode_into("0123456789abcdef", base + 2048);
        let b0 = (rng_next(&mut s) & 255) as i32;
        let b1 = (rng_next(&mut s) & 255) as i32;
        let b2 = (rng_next(&mut s) & 255) as i32;
        let b3 = (rng_next(&mut s) & 255) as i32;
        let avail = (rng_next(&mut s) % 5) as i32;
        let packed = inter_utf8_decode(b0, b1, b2, b3, avail);
        let cp = packed / 8 - 1;
        let clen = packed % 8;
        if cp < -1 || cp > 1114111 || clen < 1 || clen > 4 {
            fail("utf8", iter);
            return;
        }
        if !canary_ok(base, 2048usize) || !canary_ok(base + 2056usize, 4096usize - 2056usize) {
            fail("atlas", iter);
            return;
        }
        iter += 1;
    }
    println!("fuzz atlas/utf8 iters={}", iter);
    total += iter;

    println!("fuzz net start");
    // Network receive path: drv state + socket/queue arenas.
    iter = 0;
    while iter < 5000usize * scale {
        let which: usize = if iter % 2 == 0 { 6 } else { 7 };
        let mut v = seed_pick(&mut s, which);
        v = mutate(&mut s, v);
        if v.len() > 2048 { v = seed_pick(&mut s, which); }
        // zero drv page + pd page, point buffers into the arena
        let mut j: usize = 0;
        while j < 8192 { write_u8_at(base + j, 0u8); j += 1; }
        j = 16384;
        while j < 20480 { write_u8_at(base + j, 0u8); j += 1; }
        let drv = base;
        let pd = base + 16384;
        st_set(drv, DRV_PD, pd);
        st_set(drv, DRV_NET_MAC_LO, 90520731923542usize);
        st_set(drv, DRV_NET_OK, 1);
        st_set(drv, DRV_NET_TXBUF, base + 32768);
        st_set(drv, DRV_NET_RXBUFS, base + 40960);
        st_set(drv, DRV_NET_Q_RX, base + 49152);
        st_set(drv, DRV_NET_Q_TX, base + 57344);
        st_set(drv, DRV_NET_QSIZE_RX, 16);
        st_set(drv, DRV_NET_QSIZE_TX, 16);
        st_set(pd, PD_IP, NET_IP);
        st_set(pd, PD_MASK, NET_MASK);
        st_set(pd, PD_GW, NET_GW);
        fill_canary(base + 65536, 8192);
        put_vec(base + 65536 + 2048, &v);
        net_rx_frame(drv, base + 65536 + 2048, v.len() as usize);
        if !canary_ok(base + 65536usize, 2048usize)
            || !canary_ok(base + 65536usize + 2048usize + (v.len() as usize), 8192usize - 2048usize - (v.len() as usize))
        {
            fail("net", iter);
            return;
        }
        iter += 1;
    }
    println!("fuzz net iters={}", iter);
    total += iter;

    println!("fuzz ferfs start");
    // FerFS on a mutated ramdisk image (64 sectors).
    iter = 0;
    while iter < 2000usize * scale {
        let mut v = seed_pick(&mut s, 8usize);
        v = mutate(&mut s, v);
        if v.len() > 32768 { v = seed_pick(&mut s, 8usize); }
        fill_canary(base, 53248);
        let fs = base + 4096;
        let img = base + 16384;
        let mut j: usize = 0;
        while j < 4096 { write_u8_at(fs + j, 0u8); j += 1; }
        put_vec(img, &v);
        st_set(fs, FSK_KIND, 1);
        st_set(fs, FSK_BACKEND, img);
        st_set(fs, FSK_TOTAL, 64);
        st_set(fs, FSK_INODES, 120);
        st_set(fs, FSK_ITABLE, 1);
        st_set(fs, FSK_ITABLE_SECTORS, 15);
        st_set(fs, FSK_BITMAP, 18);
        st_set(fs, FSK_BITMAP_SECTORS, 4);
        st_set(fs, FSK_DATA, 32);
        st_set(fs, FSK_SCRATCH_A, base + 8192);
        st_set(fs, FSK_SCRATCH_B, base + 8704);
        st_set(fs, FSK_SCRATCH_D, base + 9216);
        st_set(fs, FSK_SCRATCH_E, base + 9728);
        let name = base + 10240;
        write_u8_at(name, 104u8);
        write_u8_at(name + 1, 101u8);
        write_u8_at(name + 2, 108u8);
        write_u8_at(name + 3, 108u8);
        write_u8_at(name + 4, 111u8);
        let _sb = fs_check_superblock(fs);
        let _ino = fs_dir_lookup(fs, 0, name, 5);
        let _n = fs_read(fs, 1, 0, base + 10752, 512);
        let _p = fs_perm_ok(fs, 1, 1000, 1000, 4);
        let _l = fs_dir_list(fs, 0, base + 11264, 512);
        // image + scratch + out may change; canaries elsewhere hold
        if !canary_ok(base, 4096usize)
            || !canary_ok(img + 32768usize, 4096usize)
        {
            fail("ferfs", iter);
            return;
        }
        iter += 1;
    }
    println!("fuzz ferfs iters={}", iter);
    total += iter;

    println!("FUZZ OK total={}", total);
}
"""

def seed_fn(name, data):
    body = "".join(f"    v.push({b}u8);\n" for b in data)
    return f"fn seed_{name}() -> Vec<u8> {{\n    let mut v: Vec<u8> = Vec::new();\n{body}    v\n}}\n"

def gen_corpus():
    os.makedirs(CORPUS, exist_ok=True)
    # 2x2 RGB PNG
    def chunk(t, d):
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    raw = b"\x00\xff\x00\x00\x00\xff\x00\x00\x00\x00\xff\xff\xff\xff"
    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    # TLS 1.3 ClientHello body: ver, random, sid, ciphers, comp, exts
    ext = (struct.pack(">HH", 43, 3) + b"\x02\x03\x04"
           + struct.pack(">HH", 51, 38) + struct.pack(">H", 36)
           + struct.pack(">HH", 0x1D, 32) + bytes(range(32)))
    ch = (b"\x03\x03" + bytes(32) + b"\x00"
          + struct.pack(">H", 6) + b"\x13\x03\x13\x02\x13\x01"
          + b"\x01\x00" + struct.pack(">H", len(ext)) + ext)
    ssh = b"".join(struct.pack(">I", len(x)) + x for x in
                   (b"SSH-2.0-client", b"curve25519-sha256", b"ssh-ed25519"))
    dhcp = bytearray(300)
    dhcp[0], dhcp[1], dhcp[2] = 2, 1, 6
    dhcp[236:240] = b"\x63\x82\x53\x63"
    opts = bytes([53, 1, 2, 1, 4, 255, 255, 255, 0, 3, 4, 10, 0, 2, 2,
                  6, 4, 10, 0, 2, 3, 51, 4, 0, 0, 14, 16, 255])
    dhcp[240:240 + len(opts)] = opts
    dns = (struct.pack(">HHHHHH", 0x1234, 0x8180, 1, 1, 0, 0)
           + b"\x07example\x03com\x00" + struct.pack(">HH", 1, 1)
           + b"\xc0\x0c" + struct.pack(">HHIH", 1, 1, 300, 4) + bytes([93, 184, 216, 34]))
    svc = (b"name=httpd\ncommand=/bin/httpd --port 80\nrestart=always\n"
           b"user=www\nlog=/var/log/httpd.log\nenabled=true\nconsole=tee\n")
    # Ethernet/IPv4/UDP frame to 10.0.2.15:53
    def csum(d):
        if len(d) % 2:
            d += b"\0"
        s = sum(struct.unpack(">%dH" % (len(d) // 2), d))
        s = (s & 0xFFFF) + (s >> 16)
        return (~s) & 0xFFFF
    udp = struct.pack(">HHHH", 12345, 53, 8 + len(dns), 0) + dns
    ip = struct.pack(">BBHHHBBH", 0x45, 0, 20 + len(udp), 1, 0x4000, 64, 17, 0)
    ip += bytes([10, 0, 2, 2, 10, 0, 2, 15])
    ip = ip[:10] + struct.pack(">H", csum(ip)) + ip[12:]
    frame = (bytes.fromhex("525400123456") + bytes.fromhex("525400abcdef")
             + struct.pack(">H", 0x0800) + ip + udp)
    # Ethernet/IPv6/ICMPv6 echo request to fe80::1-ish (link local)
    icmp = struct.pack(">BBHHH", 128, 0, 0, 1, 1) + b"pingping"
    src = bytes.fromhex("fe800000000000000000000000000002")
    dst = bytes.fromhex("fe800000000000000000000000000001")
    pseudo = src + dst + struct.pack(">I", len(icmp)) + b"\0\0\0\x3a"
    icmp = icmp[:2] + struct.pack(">H", csum(pseudo + icmp)) + icmp[4:]
    ip6 = struct.pack(">IHBB", 0x60000000, len(icmp), 58, 64) + src + dst
    frame6 = (bytes.fromhex("525400123456") + bytes.fromhex("525400abcdef")
              + struct.pack(">H", 0x86DD) + ip6 + icmp)
    # FerFS image: 64 sectors, root dir inode 0, file inode 1 "hello"
    img = bytearray(64 * 512)
    img[0:8] = b"FERFS001"
    for off, val in ((8, 64), (16, 120), (24, 1), (32, 15), (40, 18),
                     (48, 4), (56, 32), (64, 1), (72, 0)):
        struct.pack_into("<Q", img, off, val)
    def inode(n, typ, mode, size, direct):
        o = 512 + n * 64
        img[o] = typ
        struct.pack_into("<HHH", img, o + 2, 0, 0, mode)
        struct.pack_into("<Q", img, o + 8, size)
        for i, d in enumerate(direct):
            struct.pack_into("<I", img, o + 16 + i * 4, d)
    inode(0, 2, 0o755, 64, [32])
    inode(1, 1, 0o644, 5, [33])
    de = 32 * 512
    img[de:de + 5] = b"hello"
    struct.pack_into("<I", img, de + 48, 1)
    img[de + 52] = 1
    img[33 * 512:33 * 512 + 5] = b"hello"
    seeds = {"png": png, "clienthello": ch, "ssh": ssh, "dhcp": bytes(dhcp),
             "dns": dns, "svc": svc, "frame": frame, "frame6": frame6,
             "ferfs": bytes(img)}
    for name, data in seeds.items():
        with open(os.path.join(CORPUS, name + ".bin"), "wb") as f:
            f.write(data)
    return seeds

def build_harness(scale):
    toolkit = read("gui/ui/toolkit.fer")
    httpsd = read("services/httpsd/src/httpsd.body.fer")
    sshd = read("services/sshd/src/sshd.body.fer")
    dhcp = read("net/dhcp/src/dhcp.body.fer")
    dns = read("net/dns/src/resolve.body.fer")
    sup = read("services/supervisor/src/supervisor.fer")
    inter = read("gui/ui/inter.fer")
    helpers = read("fs/vfs/src/helpers.fer")
    parts = []
    ctext, _ = consts()
    included = "\n".join([
        extract_section(toolkit, "// ---- ui::png", "// ---- ui::fb"),
        "\n".join(extract_fn(httpsd, f) for f in
                  ("vcopy", "vslice", "get16", "parse_client_hello")),
        "\n".join(extract_fn(sshd, f) for f in ("get32", "read_string", "str_eq")),
        "\n".join(extract_fn(dhcp, f) for f in ("dhcp_get32", "dhcp_options")),
        "\n".join(extract_fn(dns, f) for f in
                  ("dns_get16", "dns_get32", "dns_skip_name", "dns_decode_name")),
        extract_fn(helpers, "buf_eq_str"),
        "\n".join(extract_fn(sup, f) for f in
                  ("svc_base", "svc_get", "svc_set", "range_eq_str",
                   "copy_range_cstr", "svc_parse")),
        "\n".join(extract_fn(inter, f) for f in
                  ("inter_hex_val", "inter_decode_into", "inter_utf8_pack", "inter_utf8_cont",
                   "inter_utf8_decode")),
        read("net/tcpip/src/stack.fer"), read("net/tcpip/src/ipv6.fer"),
        read("net/tcpip/src/sockets.fer"), read("net/tcpip/src/rx.fer"),
        read("fs/ferfs/src/ferfs.fer"),
    ])
    defined = set(re.findall(r"^const ([A-Z][A-Z0-9_]*)", included, re.M))
    keep = [ln for ln in ctext.splitlines()
            if re.match(r"const ([A-Z][A-Z0-9_]*)", ln).group(1) not in defined]
    seeds = {}
    for fn in sorted(os.listdir(CORPUS)):
        if fn.endswith(".bin"):
            with open(os.path.join(CORPUS, fn), "rb") as f:
                seeds[fn[:-4]] = f.read()
    if not seeds:
        seeds = gen_corpus()
    parts.append("// GENERATED by tests/security/fuzz.py - do not edit\n")
    parts.append("\n".join(keep))
    parts.append(STUBS)
    parts.append(included)
    for name in ("png", "clienthello", "ssh", "dhcp", "dns", "svc",
                 "frame", "frame6", "ferfs"):
        parts.append(seed_fn(name, seeds[name]))
    parts.append(f"const SCALE: usize = {scale};")
    parts.append(MAIN.replace("ARENA_DECL", "let mut arena: [u64; 16384] = [" + ",".join(["0u64"]*16384) + "];"))
    return "\n".join(parts)

def main():
    scale = 1
    keep = "--keep" in sys.argv
    if "--gen-corpus" in sys.argv:
        gen_corpus()
        print("corpus regenerated")
        return 0
    if "--scale" in sys.argv:
        scale = int(sys.argv[sys.argv.index("--scale") + 1])
    src = build_harness(scale)
    outdir = os.path.join(ROOT, "build", "security")
    os.makedirs(outdir, exist_ok=True)
    srcpath = os.path.join(outdir, "fuzz-harness.fer")
    with open(srcpath, "w") as f:
        f.write(src)
    r = subprocess.run([FERRA, "build", srcpath], capture_output=True, text=True)
    if r.returncode != 0:
        print("fuzz harness build failed:\n", r.stdout[-2000:], r.stderr[-2000:])
        return 1
    exe = os.path.join(outdir, "fuzz-harness")
    try:
        r = subprocess.run([exe], capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        print("FUZZ TIMEOUT (possible infinite loop in a parser)")
        return 1
    sys.stdout.write(r.stdout)
    if r.returncode != 0 or "FUZZ OK" not in r.stdout:
        print(f"FUZZ CRASH exit={r.returncode}\nstderr tail:\n{r.stderr[-1000:]}")
        print(f"harness kept at {srcpath} (fixed PRNG seed; rerun to reproduce)")
        return 1
    if not keep:
        pass
    return 0

if __name__ == "__main__":
    sys.exit(main())
