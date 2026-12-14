#!/usr/bin/env python3
# tools/sign-kernel.py — sign a FerOS kernel ELF (Group 3
# Secure Boot groundwork, see kernel/src/secureboot.fer).
#
# Usage: sign-kernel.py <kernel.elf> <rsa-key.pem>
# The key is generated (RSA-2048) if it does not exist.
# Patches in place: feros_sig_pubkey (modulus), feros_sig_r2
# (R^2 mod n, R=2^2048), feros_sig_nprime (-n^-1 mod 2^32)
# and feros_sig (PKCS#1 v1.5 SHA-256 signature over
# SHA256(SHA256([0x100000,sig)) || SHA256([sig+256,rodata_end)))).
import hashlib
import os
import struct
import subprocess
import sys
import tempfile


def parse_elf(data):
    assert data[:4] == b"\x7fELF" and data[4] == 2 and data[5] == 1
    e_phoff = struct.unpack_from("<Q", data, 32)[0]
    e_shoff = struct.unpack_from("<Q", data, 40)[0]
    e_phentsize, e_phnum = struct.unpack_from("<HH", data, 54)
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", data, 58)
    loads = []
    for i in range(e_phnum):
        off = e_phoff + i * e_phentsize
        p_type, _flags = struct.unpack_from("<II", data, off)
        p_offset, p_vaddr, _paddr, p_filesz, p_memsz = \
            struct.unpack_from("<QQQQQ", data, off + 8)
        if p_type == 1:
            loads.append((p_offset, p_vaddr, p_filesz, p_memsz))
    sections = []
    for i in range(e_shnum):
        off = e_shoff + i * e_shentsize
        name, sh_type = struct.unpack_from("<II", data, off)
        sh_addr, sh_offset, sh_size = struct.unpack_from("<QQQ", data, off + 16)
        sh_link, _info = struct.unpack_from("<II", data, off + 40)
        sh_entsize = struct.unpack_from("<Q", data, off + 56)[0]
        sections.append((name, sh_type, sh_addr, sh_offset, sh_size,
                         sh_link, sh_entsize))
    syms = {}
    for (_n, sh_type, _a, sh_offset, sh_size, sh_link, sh_entsize) in sections:
        if sh_type != 2:  # SHT_SYMTAB
            continue
        strtab = sections[sh_link]
        for j in range(sh_size // sh_entsize):
            off = sh_offset + j * sh_entsize
            st_name = struct.unpack_from("<I", data, off)[0]
            st_value = struct.unpack_from("<Q", data, off + 8)[0]
            end = data.index(b"\0", strtab[3] + st_name)
            name = data[strtab[3] + st_name:end].decode()
            syms[name] = st_value
    return loads, syms


def va_to_off(loads, va):
    for (off, vaddr, filesz, _memsz) in loads:
        if vaddr <= va < vaddr + filesz:
            return off + (va - vaddr)
    raise SystemExit(f"VA {va:#x} not in any PT_LOAD file range")


def mem_image(data, loads, base, end):
    img = bytearray(end - base)
    for (off, vaddr, filesz, _memsz) in loads:
        lo = max(base, vaddr)
        hi = min(end, vaddr + filesz)
        if lo < hi:
            img[lo - base:hi - base] = \
                data[off + (lo - vaddr):off + (hi - vaddr)]
    return bytes(img)


def main():
    elf_path, key_path = sys.argv[1], sys.argv[2]
    if not os.path.exists(key_path):
        subprocess.run(["openssl", "genpkey", "-algorithm", "RSA",
                        "-pkeyopt", "rsa_keygen_bits:2048",
                        "-out", key_path], check=True,
                       capture_output=True)
        print(f"generated {key_path}")
    data = bytearray(open(elf_path, "rb").read())
    loads, syms = parse_elf(data)
    sig_va = syms["feros_sig"]
    rodata_end = syms["__rodata_end"]
    # Patch public key material first (it is inside the
    # signed range), with the signature field zeroed.
    mod = subprocess.run(["openssl", "rsa", "-in", key_path,
                          "-modulus", "-noout"], check=True,
                         capture_output=True, text=True).stdout
    n = int(mod.strip().split("=", 1)[1], 16)
    assert n.bit_length() == 2048
    r2 = pow(1 << 4096, 1, n)
    nprime = (-pow(n, -1, 1 << 32)) % (1 << 32)
    patches = [
        ("feros_sig_pubkey", n.to_bytes(256, "big")),
        ("feros_sig_r2", r2.to_bytes(256, "big")),
        ("feros_sig_nprime", struct.pack("<Q", nprime)),
        ("feros_sig", bytes(256)),
    ]
    for name, blob in patches:
        off = va_to_off(loads, syms[name])
        data[off:off + len(blob)] = blob
    base = 0x100000
    img = mem_image(data, loads, base, rodata_end)
    part1 = img[syms["__text_start"] - base:sig_va - base]
    part2 = img[sig_va + 256 - base:]
    digest = hashlib.sha256(
        hashlib.sha256(part1).digest() +
        hashlib.sha256(part2).digest()).digest()
    # openssl dgst signs SHA256(input); we need the signature
    # over our composite digest, so sign via pkeyutl with a
    # prebuilt DigestInfo.
    di = bytes.fromhex("3031300d060960864801650304020105000420") + digest
    with tempfile.NamedTemporaryFile(delete=False) as f:
        f.write(di)
        di_path = f.name
    sig = subprocess.run(
        ["openssl", "pkeyutl", "-sign", "-inkey", key_path,
         "-pkeyopt", "rsa_padding_mode:pkcs1", "-in", di_path],
        check=True, capture_output=True).stdout
    os.unlink(di_path)
    assert len(sig) == 256, len(sig)
    off = va_to_off(loads, sig_va)
    data[off:off + 256] = sig
    open(elf_path, "wb").write(data)
    print(f"signed {elf_path}: digest={digest.hex()}")


if __name__ == "__main__":
    main()
