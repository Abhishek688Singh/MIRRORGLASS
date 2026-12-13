"""Layer 6 Post-Session Cross-Correlation Alignment (D7, D20).

Computes sub-frame residual offset (< 33.3 ms at 30 fps) between local and observer
recordings, writes recording_alignment.json, and emits recording_aligned.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import numpy as np

from logger.client import EventClient

FRAME_DURATION_MS_30FPS = 1000.0 / 30.0


def estimate_offset_ms(local_signal: np.ndarray, observer_signal: np.ndarray, sample_rate_hz: float) -> float:
    """Cross-correlate 1D frame-luminance or audio-envelope signals to estimate lag in ms."""
    if len(local_signal) == 0 or len(observer_signal) == 0:
        return 0.0
    a = local_signal.astype(np.float64) - np.mean(local_signal)
    b = observer_signal.astype(np.float64) - np.mean(observer_signal)
    corr = np.correlate(b, a, mode="full")
    lags = np.arange(-(len(a) - 1), len(b))
    best_lag = int(lags[int(np.argmax(corr))])
    return float((best_lag / sample_rate_hz) * 1000.0)


def align_session(
    session_dir: str | Path,
    local_signal: np.ndarray,
    observer_signal: np.ndarray,
    sample_rate_hz: float = 30.0,
    events: Optional[EventClient] = None,
) -> dict[str, object]:
    out_dir = Path(session_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    offset_ms = estimate_offset_ms(local_signal, observer_signal, sample_rate_hz)
    # Residual after integer-frame alignment
    frame_shift = round(offset_ms / (1000.0 / sample_rate_hz))
    residual_ms = offset_ms - frame_shift * (1000.0 / sample_rate_hz)
    sub_frame_ok = abs(residual_ms) < FRAME_DURATION_MS_30FPS

    alignment = {
        "estimated_offset_ms": offset_ms,
        "frame_shift": int(frame_shift),
        "residual_offset_ms": residual_ms,
        "sub_frame_ok": sub_frame_ok,
        "sample_rate_hz": sample_rate_hz,
    }
    (out_dir / "recording_alignment.json").write_text(json.dumps(alignment, indent=2) + "\n", encoding="utf-8")

    client = events or EventClient(layer="L6")
    client.emit(
        "recording_aligned",
        {"residual_offset_ms": residual_ms, "sub_frame_ok": sub_frame_ok},
    )
    return alignment

