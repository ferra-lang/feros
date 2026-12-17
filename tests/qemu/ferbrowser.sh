#!/bin/sh
# tests/qemu/ferbrowser.sh — FerBrowser Stage 6 gate: builds the
# Desktop edition (with /bin/ferbrowser) and drives the browser
# in QEMU (tests/host/ferbrowser-drive.py): home page, link
# click, back/forward, tabs, plain HTTP from a host server,
# file://, HTTPS honest error page, close. Screenshot lands in
# build/screenshots/ferbrowser-feros.png.
set -e
cd "$(dirname "$0")/../.."
QEMU="${QEMU:-qemu-system-x86_64}"
for tool in "$QEMU" python3; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "SKIP: $tool not installed"; exit 2
    fi
done
mkdir -p build/ferbrowser build/screenshots
python3 tools/gen-user.py ferbrowser > /dev/null
# Private output dir: never clobber build/desktop (other gates
# may be running against it).
FEROS_EDITION_FILE=editions/desktop.toml \
FEROS_OUT_DIR=build/ferbrowser-edition \
    ./scripts/build.sh desktop > build/ferbrowser/build-desktop.log 2>&1
python3 tests/host/ferbrowser-drive.py \
    build/ferbrowser-edition/feros-desktop.elf \
    build/ferbrowser-edition/feros-desktop.img
