#!/usr/bin/env python3
"""patch-alloc.py — size the allocator heap in a generated
user-program .s (and, for old compiler output, replace the
bump allocator with a free-list allocator).

Allocator v2 (Ferra docs/design/ALLOC-V2.md): the compiler
now emits exact size-class free lists + a quarantine ring
itself (`ferra_buckets` in the .s), so this script only
applies heap sizing (and quarantine-ring resizing when a
non-default ring is requested, e.g. sshd). The replacement
path below remains for .s files from older compilers.

Why (Phase D): Ferra's old freestanding runtime allocator
was a bump pointer and ferra_free was a no-op. The extracted
packages/crypto field arithmetic allocates tens of MiB of
short-lived limb Vecs inside one P-256 scalar multiplication
(measured: 48 MiB heap still panics OOM), even though the
live set is tiny and drop_vec does call ferra_free. This
patch keeps the ABI (size header at ptr-8, free takes the
payload pointer like drop_vec does) and adds size-class free lists (32 log2 classes, first-fit
with splitting, next pointer in the payload) behind a
262144-entry quarantine ring (see ferra_free). Realloc
frees the old block after copying (the stock one leaks it).

Usage: patch-alloc.py <file.s>   (in place)
"""
import re, sys

ALLOC = '''ferra_alloc:
    mov %rdi, %rax
    add $8, %rax
    add $7, %rax
    and $-8, %rax                  # block total, 8-aligned
    cmp $16, %rax
    jae .Lfa_size_ok
    mov $16, %rax
.Lfa_size_ok:
    push %rbx
    push %r12
    push %r13
    mov %rax, %rbx                 # rbx = total needed
    bsr %rax, %rcx                 # class = floor(log2(total))
    mov %rcx, %r12                 # r12 = class
.Lfa_class:
    cmp $32, %r12
    jae .Lfa_bump
    lea ferra_freelist(%rip), %rdx
    lea (%rdx,%r12,8), %rdx        # &bucket head
    mov (%rdx), %rsi               # node
    mov $64, %r9                   # scan cap per class
.Lfa_scan:
    test %rsi, %rsi
    jz .Lfa_next_class
    mov (%rsi), %rax
    btr $63, %rax                 # clear free-mark
    cmp %rbx, %rax
    jae .Lfa_found                 # block size >= needed
    dec %r9
    jz .Lfa_next_class
    lea 8(%rsi), %rdx
    mov (%rdx), %rsi
    jmp .Lfa_scan
.Lfa_next_class:
    inc %r12
    jmp .Lfa_class
.Lfa_found:
    mov 8(%rsi), %rcx
    mov %rcx, (%rdx)               # unlink
    mov (%rsi), %rax               # block size (marked)
    btr $63, %rax
    mov %rax, %r13
    sub %rbx, %r13                 # remainder
    cmp $32, %r13
    jb .Lfa_whole
    # split: header = needed, remainder block freed
    mov %rbx, (%rsi)
    lea (%rsi,%rbx), %rdi          # remainder base
    mov %r13, (%rdi)
    add $8, %rdi                   # ferra_free takes payload ptr
    push %rsi
    call ferra_free
    pop %rsi
    lea 8(%rsi), %rax
    jmp .Lfa_ret
.Lfa_whole:
    mov %r13, %rax
    add %rbx, %rax                 # original block size
    mov %rax, (%rsi)               # clear free-mark
    lea 8(%rsi), %rax
    jmp .Lfa_ret
.Lfa_bump:
    mov ferra_heap_cur(%rip), %rcx
    mov %rcx, %rsi
    add %rbx, %rcx
    mov $__ferra_heap_end, %r8
    cmp %r8, %rcx
    ja .Lfa_oom
    mov %rbx, (%rsi)
    mov %rcx, ferra_heap_cur(%rip)
    lea 8(%rsi), %rax
.Lfa_ret:
    pop %r13
    pop %r12
    pop %rbx
    ret
.Lfa_oom:
    pop %r13
    pop %r12
    pop %rbx
    jmp ferra_panic_oom
ferra_free:
    # Argument is the payload pointer (drop_vec/drop_box/
    # drop_slice convention; drop_string is patched below to
    # match). Block base = payload - 8, size header there.
    # Freed blocks go through a 262144-entry quarantine ring
    # before reaching the free lists: Ferra codegen drops
    # some moved Vecs at scope exit (the returned Vec is
    # freed by its producer), which the bump allocator hid
    # by never reusing memory. Immediate reuse corrupts
    # live results (measured: SHA-256 vector fails); the
    # quarantine delays reuse past the use-after-drop window
    # while still recycling in long crypto loops.
    test %rdi, %rdi
    jz .Lff_done
    sub $8, %rdi
    mov $__ferra_heap_start, %rax
    cmp %rax, %rdi
    jb .Lff_done
    mov $__ferra_heap_end, %rax
    cmp %rax, %rdi
    jae .Lff_done
    mov (%rdi), %rax
    bt $63, %rax
    jc .Lff_done                   # double free: ignore
    cmp $16, %rax
    jb .Lff_done
    cmp $67108864, %rax
    ja .Lff_done
    mov %rax, %rcx
    bts $63, %rcx
    mov %rcx, (%rdi)               # mark free
    push %rbx
    mov ferra_qidx(%rip), %rbx
    lea ferra_quarantine(%rip), %rdx
    mov (%rdx,%rbx,8), %rax       # evicted block (or 0)
    mov %rdi, (%rdx,%rbx,8)
    inc %rbx
    and $RINGMASK, %rbx
    mov %rbx, ferra_qidx(%rip)
    pop %rbx
    test %rax, %rax
    jz .Lff_done
    mov %rax, %rdi                 # evicted: to free list
    mov (%rdi), %rax
    btr $63, %rax
    bsr %rax, %rcx
    lea ferra_freelist(%rip), %rdx
    lea (%rdx,%rcx,8), %rdx
    mov (%rdx), %rax
    mov %rax, 8(%rdi)
    mov %rdi, (%rdx)
.Lff_done:
    ret
ferra_realloc:
    test %rdi, %rdi
    jne .Lre_grow
    mov %rsi, %rdi
    jmp ferra_alloc
.Lre_grow:
    push %rdi
    push %rsi
    mov %rsi, %rdi
    call ferra_alloc
    mov %rax, %r8
    pop %rsi
    pop %r9
    mov -8(%r9), %rcx
    sub $8, %rcx
    cmp %rsi, %rcx
    jbe .Lre_copy
    mov %rsi, %rcx
.Lre_copy:
    mov %r9, %rsi
    mov %r8, %rdi
    rep movsb
    mov %r9, %rdi                  # ferra_free takes payload ptr
    push %r8
    call ferra_free
    pop %rax
    ret
'''


def main():
    path = sys.argv[1]
    # Optional quarantine ring entries (power of two). sshd
    # gets a larger ring: one session runs x25519 x2 + ECDSA
    # sign (and a verify child runs two more scalar mults),
    # whose allocation count wraps the default ring and lets
    # reuse corrupt live session state. sshd exits per
    # session, so delayed recycling cannot exhaust its heap.
    ring = int(sys.argv[2]) if len(sys.argv) > 2 else 262144
    assert ring & (ring - 1) == 0
    # Heap bytes after the image (loader PT_NOTE must match;
    # image + heap must fit the 64 MiB user load region, so
    # sshd's larger ring pairs with a smaller heap).
    heap = int(sys.argv[3]) if len(sys.argv) > 3 else 58720256
    s = open(path).read()
    if "ferra_freelist" in s:
        return 0
    if "ferra_buckets" in s:
        # Allocator v2: compiler-emitted free lists +
        # quarantine. Only sizing: heap extent, and ring
        # resize when requested (count cap, wrap mask and
        # the BSS ring buffer move together).
        s = s.replace(
            "__ferra_heap_end = __ferra_heap_start + 16777216",
            "__ferra_heap_end = __ferra_heap_start + %d" % heap)
        if ring != 262144:
            start = s.index("ferra_free:")
            end = s.index("ferra_realloc:", start)
            seg = s[start:end]
            seg = seg.replace("$262144", "$%d" % ring)
            seg = seg.replace("$262143", "$%d" % (ring - 1))
            s = s[:start] + seg + s[end:]
            s = s.replace("ferra_q_ring_buf:\n    .space 2097152",
                          "ferra_q_ring_buf:\n    .space %d" % (ring * 8))
        open(path, "w").write(s)
        return 0
    # Replace from ferra_alloc: through the end of ferra_realloc
    # (the next top-level label after it).
    start = s.index("ferra_alloc:")
    m = re.search(r"\nferra_str_eq:", s[start:])
    if not m:
        print(f"patch-alloc: {path}: ferra_str_eq not found")
        return 1
    end = start + m.start() + 1
    s = s[:start] + ALLOC.replace('RINGMASK', str(ring - 1)) + s[end:]
    # drop_string passes base (ptr-8); make it pass payload
    # like every other drop helper.
    s = s.replace("    sub $8, %rdi                   # base = ptr - 8\n", "")
    s += """
    .section .data
    .balign 8
ferra_freelist:
    .zero 256
ferra_qidx:
    .quad 0
"""
    # Quarantine ring in .bss (512 KiB in .data would push
    # the ELF over the FerFS file cap), inserted before
    # __ferra_bss_end so the heap starts after it.
    q = """
    .section .bss
    .balign 8
ferra_quarantine:
    .zero %d
""" % (ring * 8)
    # Stack sits above the quarantine: stack_top/heap_start
    # move up 64 KiB past bss end.
    s = s.replace("__ferra_stack_top = __ferra_bss_end",
                  "__ferra_stack_top = __ferra_bss_end + 65536")
    s = s.replace("__ferra_heap_end = __ferra_heap_start + 16777216",
                  "__ferra_heap_end = __ferra_heap_start + %d" % heap)
    s = s.replace("__ferra_heap_start = __ferra_bss_end",
                  "__ferra_heap_start = __ferra_bss_end + 65536")
    marker = "__ferra_bss_end:"
    if marker in s:
        s = s.replace(marker, q + marker, 1)
    else:
        s += q
    open(path, "w").write(s)
    return 0

if __name__ == "__main__":
    sys.exit(main())
