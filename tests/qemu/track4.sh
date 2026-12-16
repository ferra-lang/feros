#!/bin/sh
# tests/qemu/track4.sh — Track 4 real-hardware driver gates
# (quality-desktop wave; driver in tests/host/track4-drive.py).
# Subcommands: audio | power | wifi | bt
# Run ./scripts/build.sh desktop first (Desktop artifacts in
# build/desktop/, which carry the /bin tools).
set -e
cd "$(dirname "$0")/../.."
case "${1:-}" in
audio|power|wifi|bt)
    [ -f build/desktop/feros-desktop.elf ] || { echo "FAIL: build/desktop/feros-desktop.elf missing (run ./scripts/build.sh desktop)"; exit 2; }
    exec python3 tests/host/track4-drive.py "$1"
    ;;
*)
    echo "usage: $0 audio|power|wifi|bt" >&2
    exit 2
    ;;
esac
