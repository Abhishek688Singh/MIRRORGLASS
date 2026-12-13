#!/usr/bin/env bash
# Build a Debian (.deb) package for MIRRORGLASS.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PKG_NAME="mirrorglass"
VERSION="0.1.0"
ARCH="$(dpkg --print-architecture)"
OUT_DIR="${ROOT}/dist"
STAGE_DIR="$(mktemp -d)"
trap 'rm -rf "${STAGE_DIR}"' EXIT

# 1. Ensure C++ compositor binary is built
cmake -S "${ROOT}" -B "${ROOT}/build" -DCMAKE_BUILD_TYPE=Release
cmake --build "${ROOT}/build" --target mirrorglass_compositor -j"$(nproc)"

# 2. Populate Debian package staging tree
PKG_ROOT="${STAGE_DIR}/${PKG_NAME}_${VERSION}_${ARCH}"
mkdir -p "${PKG_ROOT}/DEBIAN"
mkdir -p "${PKG_ROOT}/usr/bin"
mkdir -p "${PKG_ROOT}/usr/share/applications"
mkdir -p "${PKG_ROOT}/opt/mirrorglass"

# Binary
install -m 0755 "${ROOT}/build/mirrorglass_compositor" "${PKG_ROOT}/usr/bin/mirrorglass_compositor"
strip --strip-unneeded "${PKG_ROOT}/usr/bin/mirrorglass_compositor" || true

# Python modules, scripts, schemas, and docs
for dir in analysis calibration common layer1_vcam layer2_player layer3_control layer4_lipsync layer5_compositor layer6_recording logger profiling schema scripts; do
    if [ -d "${ROOT}/${dir}" ]; then
        cp -a "${ROOT}/${dir}" "${PKG_ROOT}/opt/mirrorglass/"
    fi
done
cp -a "${ROOT}/pyproject.toml" "${PKG_ROOT}/opt/mirrorglass/"

# Clean build artifacts / caches from staged Python tree
find "${PKG_ROOT}/opt/mirrorglass" -type d -name '__pycache__' -exec rm -rf {} +
find "${PKG_ROOT}/opt/mirrorglass" -type f \( -name '*.pyc' -o -name '*.o' -o -name '*.ko' -o -name '*.mod' -o -name '*.mod.c' -o -name '*.cmd' -o -name 'Module.symvers' -o -name 'modules.order' \) -delete

# CLI wrappers
cat > "${PKG_ROOT}/usr/bin/mirrorglass-session" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
export PYTHONPATH="/opt/mirrorglass${PYTHONPATH:+:${PYTHONPATH}}"
exec "${MIRRORGLASS_PYTHON:-python3}" /opt/mirrorglass/scripts/run_session.py "$@"
EOF
chmod 0755 "${PKG_ROOT}/usr/bin/mirrorglass-session"

cat > "${PKG_ROOT}/usr/bin/mirrorglass-audit" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
export PYTHONPATH="/opt/mirrorglass${PYTHONPATH:+:${PYTHONPATH}}"
exec "${MIRRORGLASS_PYTHON:-python3}" /opt/mirrorglass/scripts/audit_pipeline.py "$@"
EOF
chmod 0755 "${PKG_ROOT}/usr/bin/mirrorglass-audit"

cat > "${PKG_ROOT}/usr/bin/mirrorglass-gui" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
export PYTHONPATH="/opt/mirrorglass${PYTHONPATH:+:${PYTHONPATH}}"
exec "${MIRRORGLASS_PYTHON:-python3}" /opt/mirrorglass/scripts/gui.py "$@"
EOF
chmod 0755 "${PKG_ROOT}/usr/bin/mirrorglass-gui"

cat > "${PKG_ROOT}/usr/share/applications/mirrorglass.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=MIRRORGLASS
Comment=Real-time Virtual Camera & Pipeline Controller
Exec=mirrorglass-gui
Terminal=false
Categories=AudioVideo;Video;
EOF

# Installed-Size in KiB
INSTALLED_SIZE="$(du -sk "${PKG_ROOT}" | awk '{print $1}')"

cat > "${PKG_ROOT}/DEBIAN/control" <<EOF
Package: ${PKG_NAME}
Version: ${VERSION}
Section: video
Priority: optional
Architecture: ${ARCH}
Installed-Size: ${INSTALLED_SIZE}
Maintainer: MIRRORGLASS Team <dev@mirrorglass.local>
Depends: python3 (>= 3.11), python3-tk, ffmpeg, python3-numpy, python3-scipy, python3-jsonschema, python3-av
Recommends: v4l2loopback-dkms
Description: MIRRORGLASS real-time virtual camera and ground-truth dataset pipeline
 Installs the C++ shared-memory compositor (mirrorglass_compositor) and
 Python CLI/GUI entrypoints (mirrorglass-gui, mirrorglass-session, mirrorglass-audit).
EOF

# 3. Build .deb
mkdir -p "${OUT_DIR}"
DEB_PATH="${OUT_DIR}/${PKG_NAME}_${VERSION}_${ARCH}.deb"
dpkg-deb --root-owner-group --build "${PKG_ROOT}" "${DEB_PATH}"

echo "Built Debian package: ${DEB_PATH}"
