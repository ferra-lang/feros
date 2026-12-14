#!/bin/sh
# tests/qemu/group1-server.sh — Group 1 server-side gate:
# permission defaults + sticky /tmp, rename/mv/rm/mkdir,
# SYS_STATS top (once + interactive q/k), burn cpu/mem,
# shell job control with Ctrl-Z/Ctrl-C over the serial PTY
# (tests/host/group1-server-drive.py). Log in build/group1/.
set -e
cd "$(dirname "$0")/../.."
QEMU="${QEMU:-qemu-system-x86_64}"
for tool in "$QEMU" python3; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "SKIP: $tool not installed"; exit 2
    fi
done
mkdir -p build/group1
python3 tools/gen-user.py > /dev/null
./scripts/build.sh server > build/group1/build-server.log 2>&1
python3 tests/host/group1-server-drive.py \
    build/feros-server.elf \
    build/feros-server.img
