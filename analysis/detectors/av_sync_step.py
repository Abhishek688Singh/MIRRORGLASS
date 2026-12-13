"""Phase 9 Blind Detector: A/V Sync Step Change Localization."""

from __future__ import annotations

import numpy as np


def detect_av_sync_steps(av_offsets_ms: list[float], step_threshold_ms: float = 15.0) -> list[int]:
    """Return frame indices where |offset[t] - offset[t-1]| exceeds step_threshold_ms."""
    if len(av_offsets_ms) < 2:
        return []
    arr = np.asarray(av_offsets_ms, dtype=np.float64)
    diffs = np.abs(np.diff(arr))
    return [int(i + 1) for i, d in enumerate(diffs) if d >= step_threshold_ms]

