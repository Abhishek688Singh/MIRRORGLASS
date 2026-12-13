#!/usr/bin/env bash
# Layer 6 Remote Capture (Observer Machine): records received call window + audio.
set -euo pipefail

OUT_DIR="${1:-sessions/session_01}"
DISPLAY_IN="${2:-:0.0}"
AUDIO_SRC="${3:-default}"

mkdir -p "${OUT_DIR}"

ffmpeg -y \
  -f x11grab -framerate 30 -video_size 1280x720 -i "${DISPLAY_IN}" \
  -f pulse -i "${AUDIO_SRC}" \
  -vsync passthrough \
  -c:v libx264 -crf 18 -preset veryfast -pix_fmt yuv420p \
  -c:a aac -b:a 192k \
  "${OUT_DIR}/observer_recording.mkv"

