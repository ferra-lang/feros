#!/usr/bin/env python3
"""ferfs-large.py — host-side FerFS checker for the Stage 2 gate.

Parses a FerFS image (legacy or Stage 2 large volume), extracts
a file through direct/indirect/chain blocks, and verifies:
  - superblock geometry (total, bitmap width for the total,
    fixed layout fields, version 1);
  - sector 22 untouched by the bitmap (encryption header slot);
  - every block pointer in range, no block owned twice,
    chain length <= 512;
  - the bitmap used-set equals the reachable block set
    (no leaked or double-freed blocks);
  - the extracted file equals the deterministic pattern the
    guest program tests/bigfile/bigfile.fer writes/checks,
    with the same FNV-1a32 checksum.

Usage:
  ferfs-large.py gen <host-file> <bytes>
  ferfs-large.py fnv <bytes>
  ferfs-large.py check-image <image> <guest-path> <bytes>
"""
import struct
import sys

SECTOR = 512
DATA_START = 32
MAX_TOTAL = 53280
MAX_CHAIN = 512


def pattern_byte(i):
    return (i * 31 + (i >> 8) * 7 + (i >> 16)) & 0xFF


def pattern(n):
    # byte(i) = base[i & 65535] + (i >> 16) (mod 256), so build
    # one 64 KiB block and translate it per 64 KiB chunk.
    base = bytes(pattern_byte(i) for i in range(65536))
    out = bytearray()
    for chunk in range((n + 65535) // 65536):
        table = bytes((x + chunk) & 0xFF for x in range(256))
        out += base.translate(table)
    return bytes(out[:n])


def fnv1a32(data):
    h = 2166136261
    for b in data:
        h = ((h ^ b) * 16777619) & 0xFFFFFFFF
    return h


def bitmap_sectors_for(total):
    need = (total - DATA_START + 4095) // 4096
    return max(4, min(13, need))


def bitmap_sector(idx):
    return 18 + idx if idx < 4 else 19 + idx


class Image:
    def __init__(self, path):
        self.data = open(path, "rb").read()
        assert self.data[:8] == b"FERFS001", "bad magic"
        u64 = lambda off: struct.unpack_from("<Q", self.data, off)[0]
        self.total = u64(8)
        assert u64(16) == 120, "inode count"
        assert u64(24) == 1 and u64(32) == 15, "itable geometry"
        assert u64(40) == 18, "bitmap start"
        self.bitmap_sectors = u64(48)
        assert u64(56) == DATA_START, "data start"
        assert u64(64) == 1, "version"
        assert DATA_START < self.total <= MAX_TOTAL, "total range"
        assert self.bitmap_sectors == bitmap_sectors_for(self.total), \
            f"bitmap width {self.bitmap_sectors} for total {self.total}"
        assert len(self.data) >= self.total * SECTOR, "image truncated"

    def sector(self, sec):
        assert DATA_START <= sec < self.total, f"block {sec} out of range"
        return self.data[sec * SECTOR:(sec + 1) * SECTOR]

    def inode(self, ino):
        off = SECTOR + ino * 64
        typ = self.data[off]
        size = struct.unpack_from("<Q", self.data, off + 8)[0]
        direct = [struct.unpack_from("<I", self.data, off + 16 + i * 4)[0]
                  for i in range(10)]
        indirect = [struct.unpack_from("<I", self.data, off + 56 + i * 4)[0]
                    for i in range(2)]
        return typ, size, direct, indirect

    def file_blocks(self, ino):
        """(data blocks, container blocks) for an inode."""
        typ, size, direct, indirect = self.inode(ino)
        assert typ in (1, 2), f"inode {ino} type {typ}"
        nblocks = (size + SECTOR - 1) // SECTOR
        blocks = []
        containers = []
        idx = 0

        def entries(sec, count):
            raw = self.sector(sec)
            return [struct.unpack_from("<I", raw, i * 4)[0]
                    for i in range(count)]

        while idx < min(nblocks, 10):
            blocks.append(direct[idx])
            idx += 1
        if idx < nblocks:
            containers.append(indirect[0])
            for sec in entries(indirect[0], 128):
                if idx >= nblocks:
                    break
                blocks.append(sec)
                idx += 1
        if idx < nblocks:
            containers.append(indirect[1])
            ent = entries(indirect[1], 128)
            for sec in ent[:127]:
                if idx >= nblocks:
                    break
                blocks.append(sec)
                idx += 1
            chain = ent[127]
            hops = 0
            while idx < nblocks:
                assert chain != 0, "chain ends early"
                assert hops < MAX_CHAIN, "chain too long"
                containers.append(chain)
                ent = entries(chain, 128)
                for sec in ent[:127]:
                    if idx >= nblocks:
                        break
                    blocks.append(sec)
                    idx += 1
                chain = ent[127]
                hops += 1
        return blocks, containers

    def extract(self, ino):
        typ, size, _, _ = self.inode(ino)
        blocks, _ = self.file_blocks(ino)
        out = b"".join(self.sector(sec) if sec else b"\x00" * SECTOR
                       for sec in blocks)
        return out[:size]

    def lookup(self, path):
        ino = 0
        for comp in [c for c in path.split("/") if c]:
            data = self.extract(ino)
            found = None
            for off in range(0, len(data), 64):
                name = data[off:off + 48].split(b"\x00")[0].decode()
                child = struct.unpack_from("<I", data, off + 48)[0]
                if child and name == comp:
                    found = child
                    break
            assert found is not None, f"{comp} not found in {path}"
            ino = found
        return ino

    def check_bitmap(self):
        reachable = set()
        for ino in range(120):
            typ = self.data[SECTOR + ino * 64]
            if typ == 0:
                continue
            blocks, containers = self.file_blocks(ino)
            for sec in blocks + containers:
                if sec == 0:
                    continue
                assert sec not in reachable, f"block {sec} owned twice"
                reachable.add(sec)
        used = set()
        for idx in range(self.bitmap_sectors):
            raw = self.data[bitmap_sector(idx) * SECTOR:
                            (bitmap_sector(idx) + 1) * SECTOR]
            for bit in range(4096):
                if raw[bit // 8] >> (bit % 8) & 1:
                    sec = DATA_START + idx * 4096 + bit
                    if sec < self.total:
                        used.add(sec)
        assert used == reachable, (
            f"bitmap/reachable mismatch: leaked={sorted(used - reachable)[:8]}"
            f" unmarked={sorted(reachable - used)[:8]}")
        return len(used)


def main():
    cmd = sys.argv[1]
    if cmd == "gen":
        data = pattern(int(sys.argv[3]))
        open(sys.argv[2], "wb").write(data)
        print(f"gen {sys.argv[2]} bytes={len(data)} "
              f"fnv={fnv1a32(data):08x}")
    elif cmd == "fnv":
        data = pattern(int(sys.argv[2]))
        print(f"{fnv1a32(data):08x}")
    elif cmd == "check-image":
        img = Image(sys.argv[2])
        ino = img.lookup(sys.argv[3])
        data = img.extract(ino)
        want = int(sys.argv[4])
        assert len(data) == want, f"size {len(data)} != {want}"
        assert data == pattern(want), "pattern mismatch"
        used = img.check_bitmap()
        print(f"HOST CHECK OK {sys.argv[3]} bytes={len(data)} "
              f"fnv={fnv1a32(data):08x} total={img.total} "
              f"bitmap_sectors={img.bitmap_sectors} used_blocks={used}")
    else:
        print(__doc__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
