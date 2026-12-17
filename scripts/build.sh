#!/bin/sh
# scripts/build.sh — build a FerOS edition image from its declaration
# (FEROS.md §17, Phase B; see PHASE-B.md).
#
# Usage:
#   ./scripts/build.sh              Server edition (editions/server.toml),
#                           the default; legacy artifact paths kept
#   ./scripts/build.sh server       same, explicit
#   ./scripts/build.sh desktop      Desktop edition (editions/desktop.toml):
#                           Server plus virtio-gpu module and the
#                           display-server/desktop/gui-apps packages
#                           (Phase E, see PHASE-E.md)
#   ./scripts/build.sh minimal|dev  the other templates
#                           (editions/minimal.toml, editions/dev.toml;
#                           see docs/EDITIONS.md)
#   ./scripts/build.sh <decl.toml>  a saved custom edition declaration
#                           (tools/edition.py new/add/remove)
#   ./scripts/build.sh check        Server edition + structural checks
#   ./scripts/build.sh server check same, explicit
#
# Variant builds (used by tests/qemu/phaseb.sh for the module-toggle
# proof): FEROS_EDITION_FILE=<decl.toml> FEROS_OUT_DIR=<dir> ./scripts/build.sh
#
# What an edition build does:
#   1. tools/edition.py validates the declaration against the
#      package registry (tools/packages.py) and each selected
#      package's ferra.toml. Unknown names, duplicates, missing
#      required components, and unmet dependencies are build errors.
#   2. tools/edition.py generates <out>/kernel-main.fer by
#      assembling the kernel-side package fragments (kernel/,
#      drivers/, fs/, net/tcpip/, services/supervisor/ — see
#      KERNEL_FRAGMENTS in tools/packages.py) with the EDITION_*
#      config constants rewritten from the declaration (edition
#      name, networking on/off, httpd autostart on/off). Ferra
#      compiles the generated source, so the declaration genuinely
#      selects what the kernel initialises/runs.
#   3. Only the declared packages are built, each from its package
#      directory (user/<name>/ CLI, services/<name>/ daemons,
#      net/dhcp + net/dns, gui/ GUI programs, tests/guitest/).
#   4. tools/mkferfs.py assembles the FerFS disk with only the
#      declared packages plus /etc/edition (the manifest).
#   5. scripts/make-iso.sh assembles the GRUB ISO (skipped with a warning
#      if grub-mkrescue/xorriso are not installed).
#
# Artifacts: <out>/feros-<edition>.elf, feros-<edition>.img,
# feros-<edition>.iso, edition-manifest.txt, edition.toml.
# The default Server build uses <out>=build/ and also writes the
# legacy paths build/feros.elf, build/test-disk.img, build/feros.iso
# that scripts/check.sh and the tests/qemu/*.sh gates use. Other editions
# (templates and saved custom declarations alike) use
# build/<name>/ and never clobber the Server artifacts.
#
# Kernel compile notes (unchanged from F2/Phase A): Ferra 4.5.0
# (pinned below) compiles the generated kernel source freestanding
# to GNU asm (--emit-asm, --boot multiboot2 so _start saves %rbx to
# __ferra_boot_info); GNU as/ld link boot stub + kernel + ISR stubs
# with kernel/linker.ld. Ferra's own internal link cannot resolve
# the three assembly symbols (isr_0, sched_state_ptr, gdt) and
# fails AFTER emitting the .s — tolerated only when a fresh .s was
# emitted and those are the only undefined references. User
# programs are built the same way and linked at 0x2000000 with
# <package-dir>/<name>-gnu.ld; Ferra's own link output is discarded.
set -e
cd "$(dirname "$0")/.."
FERRA="${FERRA:-$HOME/workspace/work/ferra-lang/release/ferra-4.5.0-linux-x86_64}"

EDITION_ARG="server"
DO_CHECK=""
for a in "$@"; do
    case "$a" in
        check) DO_CHECK="check" ;;
        *.toml)
            if [ ! -f "$a" ]; then
                echo "edition declaration not found: $a" >&2; exit 2
            fi
            EDITION_ARG="$a" ;;
        *)
            if [ -f "editions/$a.toml" ]; then
                EDITION_ARG="$a"
            else
                echo "usage: ./scripts/build.sh [minimal|server|desktop|dev|<decl.toml>] [check]" >&2
                exit 2
            fi ;;
    esac
done
case "$EDITION_ARG" in
    *.toml) DECL="${FEROS_EDITION_FILE:-$EDITION_ARG}"
            OUT_NAME=$(basename "$EDITION_ARG" .toml) ;;
    *) DECL="${FEROS_EDITION_FILE:-editions/$EDITION_ARG.toml}"
       OUT_NAME="$EDITION_ARG" ;;
esac
if [ -n "$FEROS_OUT_DIR" ]; then
    OUT="$FEROS_OUT_DIR"
elif [ "$EDITION_ARG" = "server" ] && [ -z "$FEROS_EDITION_FILE" ]; then
    OUT="build"
else
    OUT="build/$OUT_NAME"
fi
mkdir -p "$OUT"

# 1. Validate the declaration (unknown names are a build error).
#    Planned components warn on stderr and are excluded from the
#    module/package lists; they are never built or installed.
eval "$(python3 tools/edition.py emit-shell "$DECL")"
echo "building edition '$EDITION_NAME' from $DECL -> $OUT/"
echo "  kernel modules: $EDITION_MODULES"
echo "  kernel packages: $EDITION_KERNEL_PACKAGES"
echo "  packages: $EDITION_PACKAGES"
if [ -n "$EDITION_PLANNED" ]; then
    echo "  planned/missing (NOT in this image): $EDITION_PLANNED"
fi
python3 tools/edition.py manifest "$DECL" > "$OUT/edition-manifest.txt"
cp "$DECL" "$OUT/edition.toml"

# 2. Generated kernel source + compile.
python3 tools/edition.py generate-kernel "$DECL" "$OUT/kernel-main.fer"
set +e
"$FERRA" build "$OUT/kernel-main.fer" --target freestanding-x86_64 --boot multiboot2 --emit-asm --output "$OUT/kernel" > "$OUT/ferra-build.log" 2>&1
FERRA_CODE=$?
set -e
if [ "$FERRA_CODE" -ne 0 ]; then
    if [ ! -f "$OUT/kernel.s" ] || [ "$OUT/kernel.s" -ot "$OUT/kernel-main.fer" ]; then
        echo "Ferra build failed (no fresh asm output):"
        cat "$OUT/ferra-build.log"
        exit 1
    fi
    UNDEF=$(grep -o "undefined reference to \`[^']*'" "$OUT/ferra-build.log" \
        | sed "s/.*\`//;s/'//" | sort -u | tr '\n' ' ')
    if [ "$UNDEF" != "__rodata_end __text_start ap_slot_cr3 ap_slot_entry ap_slot_gdt ap_slot_idt ap_slot_stack ap_trampoline_end ap_trampoline_start feros_boot_flags feros_sb_scratch feros_sig feros_sig_nprime feros_sig_pubkey feros_sig_r2 gdt isr_0 sched_state_ptr smp_atomic_inc smp_spin_lock smp_spin_unlock " ]; then
        echo "Ferra build failed (unexpected undefined references: $UNDEF):"
        cat "$OUT/ferra-build.log"
        exit 1
    fi
    echo "note: Ferra's own link step cannot resolve isr.s symbols (expected); linking with GNU ld below"
fi
as kernel/boot.s -o "$OUT/boot.o"
as kernel/isr.s -o "$OUT/isr.o"
as "$OUT/kernel.s" -o "$OUT/kernel.o"
ld -T kernel/linker.ld "$OUT/boot.o" "$OUT/kernel.o" "$OUT/isr.o" -o "$OUT/feros-$EDITION_NAME.elf"
echo "built $OUT/feros-$EDITION_NAME.elf ($(wc -c < "$OUT/feros-$EDITION_NAME.elf") bytes)"

# 3. Declared user packages only, each from its package directory
#    (EDITION_PACKAGE_DIRS is parallel to EDITION_PACKAGES).
#    "shell" is kernel-embedded (services/supervisor).
set -- $EDITION_PACKAGE_DIRS
for pkg in $EDITION_PACKAGES; do
    pkg_dir="$1"; shift
    if [ "$pkg" = "shell" ]; then
        continue
    fi
    # FerBrowser's vendored core uses Ferra >= 4.10 stdlib
    # (Vec/String ops the pinned 4.5.0 lacks); compile that one
    # package with FERRA_BROWSER, defaulting to a sibling
    # ferra-lang checkout's debug build when present.
    PKG_FERRA="$FERRA"
    if [ "$pkg" = "ferbrowser" ]; then
        if [ -n "$FERRA_BROWSER" ]; then
            PKG_FERRA="$FERRA_BROWSER"
        elif [ -x "$HOME/workspace/work/ferra-lang/target/debug/ferra" ]; then
            PKG_FERRA="$HOME/workspace/work/ferra-lang/target/debug/ferra"
        else
            echo "note: ferbrowser needs Ferra >= 4.10; set FERRA_BROWSER (pinned $FERRA will fail)"
        fi
    fi
    set +e
    "$PKG_FERRA" build "$pkg_dir/$pkg.fer" --target freestanding-x86_64 --emit-asm --output "$OUT/$pkg" > "$OUT/$pkg-build.log" 2>&1
    PKG_CODE=$?
    set -e
    if [ "$PKG_CODE" -ne 0 ] || [ ! -f "$OUT/$pkg.s" ] || [ "$OUT/$pkg.s" -ot "$pkg_dir/$pkg.fer" ]; then
        echo "Ferra $pkg build failed:"
        cat "$OUT/$pkg-build.log"
        exit 1
    fi
    # Phase D: crypto programs get a free-list allocator (the
    # stock bump allocator OOMs inside one P-256 operation).
    # acme respawns itself per ACME request (one TLS handshake
    # per process, like httpsd) for the same heap reason.
    case "$pkg" in
        sshd) python3 tools/patch-alloc.py "$OUT/$pkg.s" 131072 41943040 ;;
        httpsd|cryptotest|acme|desktop|gui-apps|ferra-pkg) python3 tools/patch-alloc.py "$OUT/$pkg.s" ;;
        # ferbrowser re-renders per navigation under the
        # 56 MiB heap cap; the packed raster (core
        # pai_raster_packed) keeps per-render churn low
        # enough for the default quarantine ring.
        ferbrowser) python3 tools/patch-alloc.py "$OUT/$pkg.s" ;;
    esac
    as "$OUT/$pkg.s" -o "$OUT/$pkg.o"
    ld -T "$pkg_dir/$pkg-gnu.ld" "$OUT/$pkg.o" -o "$OUT/$pkg.elf"
    # The loader only reads PT_LOAD, so strip the symbol table
    # (keeps every package under the FerFS max file size).
    strip "$OUT/$pkg.elf"
    ENTRY=$(readelf -h "$OUT/$pkg.elf" | awk '/Entry point/ {print $NF}')
    if [ "$ENTRY" != "0x2000000" ]; then
        echo "$pkg.elf entry is $ENTRY, expected 0x2000000"
        exit 1
    fi
    echo "built $OUT/$pkg.elf (entry $ENTRY)"
done

# 4. FerFS disk image with only the declared packages.
PKG_CSV=$(echo "$EDITION_PACKAGES" | tr ' ' ',')
python3 tools/mkferfs.py --packages "$PKG_CSV" --builddir "$OUT" \
    --edition-manifest "$OUT/edition-manifest.txt" \
    --edition-decl "$DECL" \
    "$OUT/feros-$EDITION_NAME.img" \
    "$OUT/hello.elf" "$OUT/args.elf" "$OUT/nettest.elf" \
    "$OUT/dnstest.elf" "$OUT/netlisten.elf" "$OUT/httpd.elf"

# 5. GRUB ISO (optional tooling; warn and continue without it).
if ./scripts/make-iso.sh "$OUT/feros-$EDITION_NAME.elf" "$OUT/feros-$EDITION_NAME.iso"; then
    :
else
    echo "warning: ISO not built (see scripts/make-iso.sh message above); kernel ELF + disk image are ready"
fi

# UEFI ESP image (Group 4): EFI loader + this kernel. Optional
# tooling (clang/lld/mtools); warn and continue without it.
if ./scripts/build-efi.sh "$OUT/feros-$EDITION_NAME.elf" "$OUT/feros-$EDITION_NAME-esp.img"; then
    :
else
    echo "warning: UEFI ESP not built (see scripts/build-efi.sh message above)"
fi

# Legacy paths for the default Server build (scripts/check.sh, qemu gates).
if [ "$OUT" = "build" ]; then
    cp "$OUT/feros-$EDITION_NAME.elf" build/feros.elf
    cp "$OUT/feros-$EDITION_NAME.img" build/test-disk.img
    if [ -f "$OUT/feros-$EDITION_NAME.iso" ]; then
        cp "$OUT/feros-$EDITION_NAME.iso" build/feros.iso
    fi
fi

if [ "$DO_CHECK" = "check" ]; then
    ./scripts/check.sh
fi
