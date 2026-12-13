#!/usr/bin/env bash
# Package reproducible pinned lab source bundle (research-only, no consumer installer).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="${1:-${ROOT}/dist/mirrorglass-lab-bundle.tar.gz}"

mkdir -p "$(dirname "${OUT}")"
tar -czf "${OUT}" \
  --exclude='.venv' \
  --exclude='build' \
  --exclude='dist' \
  --exclude='__pycache__' \
  -C "${ROOT}" .

echo "Packaged lab bundle: ${OUT}"

