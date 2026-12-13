#!/usr/bin/env bash
# Layer 1b Virtual Audio Setup (D1): PulseAudio / PipeWire-Pulse null sink + monitor.
set -euo pipefail

VARIANT="${1:-A}" # A = fresh synthetic, B = copied built-in mic name
SINK_NAME="mirrorcam_sink"

if ! command -v pactl >/dev/null 2>&1; then
  echo "pactl not installed (install pulseaudio-utils or pipewire-pulse)." >&2
  exit 1
fi

if [[ "${VARIANT}" == "B" ]]; then
  DESC="Built-in_Audio_Analog_Stereo"
else
  DESC="MirrorCam_Virtual_Mic"
fi

pactl unload-module module-loopback 2>/dev/null || true
pactl unload-module module-null-sink 2>/dev/null || true
pactl load-module module-null-sink \
  sink_name="${SINK_NAME}" \
  sink_properties="device.description=${DESC}"

DEFAULT_SOURCE="$(pactl get-default-source 2>/dev/null || true)"
if [[ -n "${DEFAULT_SOURCE}" && "${DEFAULT_SOURCE}" != "${SINK_NAME}.monitor" ]]; then
  pactl load-module module-loopback \
    source="${DEFAULT_SOURCE}" \
    sink="${SINK_NAME}" \
    latency_msec=20 >/dev/null || true
fi

echo "Created virtual audio sink ${SINK_NAME} (${DESC}); monitor source: ${SINK_NAME}.monitor"

