#!/usr/bin/env bash
# Capture a 10-second real-camera calibration video for Layer 2 matched noise
# and Phase 9 PRNU baseline analysis.
set -euo pipefail

DEVICE="${1:-/dev/video0}"
OUT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_FILE="${OUT_DIR}/real_cam_baseline.mkv"

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "ffmpeg not found" >&2
  exit 1
fi

ffmpeg -y -f v4l2 -framerate 30 -video_size 1280x720 -i "${DEVICE}" \
  -t 10 -c:v libx264 -crf 18 -pix_fmt yuv420p "${OUT_FILE}"

echo "Saved calibration baseline to ${OUT_FILE}"

