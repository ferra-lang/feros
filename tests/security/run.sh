#!/bin/sh
# tests/security/run.sh — Group 5 security gate: fuzzing harnesses
# (bounded iterations), auth/permission negative tests, and the
# unsafe-block inventory check. See docs/SECURITY.md.
set -e
cd "$(dirname "$0")/../.."
python3 tests/security/unsafe-audit.py
python3 tests/security/negative.py
python3 tests/security/fuzz.py "$@"
echo "SECURITY GATE OK"
