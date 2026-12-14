#!/bin/sh
# tests/qemu/group1-desktop.sh — Group 1 Desktop gate: IME,
# sign-out, multi-window/drag/resize/minimize, clipboard,
# flexible resolution, Files CRUD/editor, Settings
# persistence, Terminal PTY job control, pinned icons,
# System Monitor (tests/host/group1-desktop-drive.py).
# Screenshots land in build/screenshots/, dumps in
# build/group1/.
set -e
cd "$(dirname "$0")/../.."
QEMU="${QEMU:-qemu-system-x86_64}"
for tool in "$QEMU" python3; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "SKIP: $tool not installed"; exit 2
    fi
done
mkdir -p build/group1 build/screenshots
python3 tools/gen-user.py > /dev/null
./scripts/build.sh desktop > build/group1/build-desktop.log 2>&1
python3 tests/host/group1-desktop-drive.py \
    build/desktop/feros-desktop.elf \
    build/desktop/feros-desktop.img
