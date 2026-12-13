#!/usr/bin/env bash
# Layer 6 Local Capture (Build Machine): records virtual camera + virtual mic monitor.
set -euo pipefail

OUT_DIR="${1:-sessions/session_01}"
VIDEO_DEV="${2:-/dev/video10}"
AUDIO_SRC="${3:-mirrorcam_sink.monitor}"

mkdir -p "${OUT_DIR}"

ffmpeg -y \
  -f v4l2 -framerate 30 -video_size 1280x720 -i "${VIDEO_DEV}" \
  -f pulse -i "${AUDIO_SRC}" \
  -vsync passthrough \
  -c:v libx264 -crf 18 -preset veryfast -pix_fmt yuv420p \
  -c:a aac -b:a 192k \
  "${OUT_DIR}/local_recording.mkv"

