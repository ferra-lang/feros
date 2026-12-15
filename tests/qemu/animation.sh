#!/bin/sh
# tests/qemu/animation.sh — Desktop animation-engine gate
# (docs/DESKTOP-UI.md section 8). Builds the Desktop edition
# and drives the GUI in QEMU: screen/launcher/window/
# minimize/restore/close/hover effects in the compositor
# engine, mid-animation screendumps (PNGs in
# build/screenshots/), exact final states, input during an
# animation, measured fps (QEMU TCG), and the persisted
# Settings Animations on/off (reduced-motion) switch
# (tests/host/animation-drive.py). Dumps land in
# build/animation/.
set -e
cd "$(dirname "$0")/../.."
QEMU="${QEMU:-qemu-system-x86_64}"
for tool in "$QEMU" python3; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "SKIP: $tool not installed"; exit 2
    fi
done
mkdir -p build/animation build/screenshots
python3 tools/gen-user.py > /dev/null
./scripts/build.sh desktop > build/animation/build-desktop.log 2>&1
python3 tests/host/animation-drive.py \
    build/desktop/feros-desktop.elf \
    build/desktop/feros-desktop.img
