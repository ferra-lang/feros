#!/bin/sh
# tests/qemu/drag-drop.sh — drag-and-drop + TrueType
# rasterizer gate (docs/DESKTOP-UI.md sections 9-10).
# Builds the Desktop edition and drives real drags in QEMU
# (tests/host/drag-drop-drive.py): Files entry -> folder
# entry / navigation row (move), C-toggle copy to Tmp,
# pinned icon -> Files window, Esc cancel, mid-drag
# ghost/highlight screendump probes, Vietnamese filename
# rendering through the rasterizer.  The host-side
# rasterizer golden test is tests/host/ttf-test.py.
# Screenshots land in build/screenshots/dnd-*.png.
set -e
cd "$(dirname "$0")/../.."
QEMU="${QEMU:-qemu-system-x86_64}"
for tool in "$QEMU" python3; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "SKIP: $tool not installed"; exit 2
    fi
done
mkdir -p build/drag-drop
python3 tools/gen-user.py desktop display-server > /dev/null
./scripts/build.sh desktop > build/drag-drop/build-desktop.log 2>&1
python3 tests/host/drag-drop-drive.py \
    build/desktop/feros-desktop.elf \
    build/desktop/feros-desktop.img
