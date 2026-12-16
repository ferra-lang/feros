#!/bin/sh
# tests/qemu/gpu.sh — GPU acceleration gate (quality-desktop
# wave, docs/DESKTOP-ROADMAP.md section 1). Builds the Desktop
# edition, then:
#   1. plain virtio-gpu-pci: caps/hardware-cursor log, glass
#      toggle + persistence + flat fallback (gpu-drive.py);
#   2. virtio-gpu-gl-pci + egl-headless boot: virgl feature
#      negotiation + capset/context probe log (--gl-boot).
# Screenshots land in build/screenshots/gpu-*.png, dumps in
# build/gpu/. Set GPU_SKIP_GL=1 to skip the GL boot (hosts
# without a usable EGL stack).
set -e
cd "$(dirname "$0")/../.."
QEMU="${QEMU:-qemu-system-x86_64}"
for tool in "$QEMU" python3; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "SKIP: $tool not installed"; exit 2
    fi
done
mkdir -p build/gpu build/screenshots
python3 tools/gen-user.py display-server desktop > /dev/null
./scripts/build.sh desktop > build/gpu/build-desktop.log 2>&1
cp build/desktop/feros-desktop.img build/gpu/fresh.img
cp build/gpu/fresh.img build/gpu/run.img
python3 tests/host/gpu-drive.py \
    build/desktop/feros-desktop.elf build/gpu/run.img
if [ -z "$GPU_SKIP_GL" ]; then
    # virgl needs a host GL stack: egl-headless requires a DRM
    # render node + libEGL. Probe first; on hosts without one
    # (this CI host: no /dev/dri, no libEGL) QEMU refuses
    # virtio-gpu-gl-pci outright, so skip with the reason
    # instead of failing the 2D gate.
    if timeout 10 "$QEMU" -display egl-headless -machine none \
            -serial none -monitor none 2>build/gpu/egl-probe.log; then
        cp build/gpu/fresh.img build/gpu/run-gl.img
        python3 tests/host/gpu-drive.py --gl-boot \
            build/desktop/feros-desktop.elf build/gpu/run-gl.img
    else
        echo "SKIP virgl boot: host GL unavailable:" \
            "$(head -n 1 build/gpu/egl-probe.log)"
    fi
fi
