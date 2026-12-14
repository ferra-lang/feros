#!/bin/sh
# tests/qemu/group1-multi.sh — multi-monitor + native-mode
# gate: virtio-gpu max_outputs=2, both scanouts at native
# mode, window dragged across displays, Settings layout
# toggle, resolution within allowed modes.  Screenshots in
# build/screenshots/, dumps in build/group1/.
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
python3 tests/host/group1-multi-drive.py \
    build/desktop/feros-desktop.elf \
    build/desktop/feros-desktop.img
