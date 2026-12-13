"""Phase 9 Blind Detector: PRNU Sensor Fingerprint Correlation (using Phase 3 baseline)."""

from __future__ import annotations

import numpy as np


def extract_noise_residual(frame_gray: np.ndarray) -> np.ndarray:
    """High-pass spatial residual (3x3 box subtraction) as lightweight PRNU proxy."""
    f = frame_gray.astype(np.float32)
    # 3x3 mean via padded slicing
    pad = np.pad(f, 1, mode="edge")
    mean3 = (
        pad[:-2, :-2] + pad[:-2, 1:-1] + pad[:-2, 2:]
        + pad[1:-1, :-2] + pad[1:-1, 1:-1] + pad[1:-1, 2:]
        + pad[2:, :-2] + pad[2:, 1:-1] + pad[2:, 2:]
    ) / 9.0
    return f - mean3


def estimate_prnu_reference(baseline_frames_gray: list[np.ndarray]) -> np.ndarray:
    if not baseline_frames_gray:
        raise ValueError("Need at least 1 baseline frame")
    residuals = [extract_noise_residual(fr) for fr in baseline_frames_gray]
    ref = np.mean(residuals, axis=0)
    norm = float(np.linalg.norm(ref)) + 1e-9
    return ref / norm


def score_prnu_correlation(frames_gray: list[np.ndarray], prnu_ref: np.ndarray, threshold: float = 0.05) -> list[bool]:
    """Return per-frame boolean predictions: True = generated (low PRNU correlation), False = real."""
    preds: list[bool] = []
    for fr in frames_gray:
        res = extract_noise_residual(fr)
        norm = float(np.linalg.norm(res)) + 1e-9
        corr = float(np.sum((res / norm) * prnu_ref))
        preds.append(corr < threshold)
    return preds

