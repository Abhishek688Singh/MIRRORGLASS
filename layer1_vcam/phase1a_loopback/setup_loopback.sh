#!/usr/bin/env bash
# Phase 1a Temporary Scaffold: v4l2loopback setup (removed in Phase 2 gate).
set -euo pipefail

VIDEO_NR="${1:-10}"
CARD_LABEL="${2:-MirrorCam-Scaffold}"

if ! command -v modprobe >/dev/null 2>&1; then
  echo "modprobe not found; cannot load v4l2loopback" >&2
  exit 1
fi

sudo modprobe -r v4l2loopback 2>/dev/null || true
sudo modprobe v4l2loopback \
  devices=1 \
  video_nr="${VIDEO_NR}" \
  card_label="${CARD_LABEL}" \
  exclusive_caps=1

echo "Loaded v4l2loopback on /dev/video${VIDEO_NR} (${CARD_LABEL})"

