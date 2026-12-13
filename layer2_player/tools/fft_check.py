"""Layer 2 FFT Loop-Peak Detector: compares plain vs. matched frame-difference FFT."""

from __future__ import annotations

import numpy as np


def compute_loop_fft_peak_ratio(frames: list[np.ndarray]) -> float:
    """Compute ratio of max non-DC FFT magnitude to median magnitude of frame-diff energy.

    A periodic loop with deterministic noise/motion yields a high peak-to-median ratio;
    jittered/matched noise & timing lowers the periodic loop peak.
    """
    if len(frames) < 8:
        return 1.0
    diffs = np.array(
        [np.mean(np.abs(frames[i].astype(np.float32) - frames[i - 1].astype(np.float32))) for i in range(1, len(frames))],
        dtype=np.float64,
    )
    diffs = diffs - np.mean(diffs)
    mag = np.abs(np.fft.rfft(diffs))
    if len(mag) <= 2:
        return 1.0
    ac = mag[1:]
    med = float(np.median(ac)) + 1e-9
    return float(np.max(ac) / med)

