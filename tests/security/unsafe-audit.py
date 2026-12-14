#!/usr/bin/env python3
"""Unsafe-block inventory check (Group 5).

Every `unsafe` block in kernel/ and drivers/ must carry a
`// SAFETY:` justification on the preceding line, and array-base
pointers must use the `&a[last]` idiom (Ferra arrays descend in
memory; `&a[0]` points at the top element and a byte buffer
written upward from it leaves the array — see docs/SECURITY.md).
Prints the inventory count per file; exits nonzero on a missing
justification or a regression to `&a[0]`.
"""
import glob, os, re, sys
from collections import Counter

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")

def main():
    counts = Counter()
    problems = []
    files = sorted(glob.glob(os.path.join(ROOT, "kernel/src/*.fer"))
                   + glob.glob(os.path.join(ROOT, "drivers/*/src/*.fer")))
    for path in files:
        rel = os.path.relpath(path, ROOT)
        lines = open(path).read().splitlines()
        for i, line in enumerate(lines):
            if line.strip().startswith("//"):
                continue
            if re.search(r"\bunsafe\b", line):
                counts[rel] += 1
                prev = lines[i - 1] if i > 0 else ""
                if "SAFETY:" not in prev:
                    problems.append(f"{rel}:{i + 1}: unsafe without SAFETY justification")
            if re.search(r"&raw const \w+\[0\]", line):
                problems.append(f"{rel}:{i + 1}: &a[0] array base (use &a[last])")
    total = sum(counts.values())
    for rel in sorted(counts):
        print(f"unsafe {rel}: {counts[rel]}")
    print(f"unsafe total kernel+drivers: {total}")
    if problems:
        print("\n".join(problems))
        return 1
    print("UNSAFE AUDIT OK")
    return 0

if __name__ == "__main__":
    sys.exit(main())
