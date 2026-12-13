#!/usr/bin/env bash
# Phase 2 §10 Scaffold Removal Gate
set -euo pipefail

echo "[Phase 2 Gate] Checking loaded kernel modules for OBS / v4l2loopback..."
if lsmod | grep -iE "obs|v4l2loopback" >/dev/null 2>&1; then
  echo "FAIL: Temporary scaffold module still loaded:" >&2
  lsmod | grep -iE "obs|v4l2loopback" >&2
  exit 1
fi

if command -v v4l2-ctl >/dev/null 2>&1; then
  echo "[Phase 2 Gate] V4L2 device list:"
  v4l2-ctl --list-devices || true
else
  echo "[Phase 2 Gate] v4l2-ctl not installed; skipping device list."
fi

echo "PASS: No OBS or v4l2loopback scaffold modules loaded."

