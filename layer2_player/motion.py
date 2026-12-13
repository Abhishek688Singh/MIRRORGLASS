"""Layer 2 Motion & Noise Augmentation Profiles (D2).

Supports two profiles:
- plain: fixed Gaussian noise (sigma=2.0), deterministic 0.2 Hz breathing sine drift,
  periodic 4.0 s blink trigger.
- matched: noise sigma/temporal correlation fitted to calibration/real_cam_baseline.mkv,
  jittered breathing frequency/phase and randomized 3-5 s blink intervals.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Optional

import numpy as np

ProfileMode = Literal["plain", "matched"]


@dataclass
class NoiseProfile:
    sigma: float = 2.0
    temporal_alpha: float = 0.0
    breathing_hz: float = 0.2
    breathing_amp_px: float = 1.5
    blink_interval_s: float = 4.0
    blink_jitter_s: float = 0.0


def fit_noise_profile_from_frames(frames: list[np.ndarray]) -> NoiseProfile:
    """Estimate sensor noise sigma from consecutive frame differences."""
    if len(frames) < 2:
        return NoiseProfile(sigma=2.0, temporal_alpha=0.15, breathing_hz=0.21, blink_jitter_s=0.8)
    diffs = [frames[i].astype(np.float32) - frames[i - 1].astype(np.float32) for i in range(1, len(frames))]
    # Diff of two independent Gaussian fields has variance 2 * sigma^2
    std_diff = float(np.mean([np.std(d) for d in diffs]))
    sigma = max(0.5, min(12.0, std_diff / math.sqrt(2.0)))
    return NoiseProfile(
        sigma=sigma,
        temporal_alpha=0.2,
        breathing_hz=0.21,
        breathing_amp_px=1.8,
        blink_interval_s=4.0,
        blink_jitter_s=0.9,
    )


def fit_noise_profile_from_video(video_path: str | Path, max_frames: int = 60) -> NoiseProfile:
    """Fit NoiseProfile from calibration/real_cam_baseline.mkv using PyAV if present."""
    p = Path(video_path)
    if not p.exists():
        return NoiseProfile(sigma=2.2, temporal_alpha=0.2, breathing_hz=0.21, blink_jitter_s=0.9)
    try:
        import av  # type: ignore
    except ImportError:
        return NoiseProfile(sigma=2.2, temporal_alpha=0.2, breathing_hz=0.21, blink_jitter_s=0.9)

    frames: list[np.ndarray] = []
    with av.open(str(p)) as container:
        for frame in container.decode(video=0):
            frames.append(frame.to_ndarray(format="bgr24"))
            if len(frames) >= max_frames:
                break
    return fit_noise_profile_from_frames(frames)


class MotionAugmentor:
    """Applies sensor noise and subtle breathing/blink modulation per D2."""

    def __init__(
        self,
        mode: ProfileMode = "plain",
        profile: Optional[NoiseProfile] = None,
        seed: int = 42,
    ) -> None:
        self.mode = mode
        if profile is not None:
            self.profile = profile
        elif mode == "plain":
            self.profile = NoiseProfile(sigma=2.0, temporal_alpha=0.0, breathing_hz=0.2, blink_jitter_s=0.0)
        else:
            self.profile = NoiseProfile(sigma=2.4, temporal_alpha=0.25, breathing_hz=0.21, blink_jitter_s=0.9)
        self._rng = np.random.default_rng(seed)
        self._prev_noise: Optional[np.ndarray] = None
        self._next_blink_s = self.profile.blink_interval_s

    def apply(self, frame_bgr: np.ndarray, t_sec: float) -> tuple[np.ndarray, bool]:
        """Return augmented uint8 BGR frame and whether a blink is active at t_sec."""
        h, w, _ = frame_bgr.shape
        out = frame_bgr.astype(np.float32)

        # Breathing vertical micro-drift (sub-pixel/1px shift)
        freq = self.profile.breathing_hz
        if self.mode == "matched":
            freq += float(self._rng.normal(0.0, 0.008))
        shift_y = int(round(self.profile.breathing_amp_px * math.sin(2.0 * math.pi * freq * t_sec)))
        if shift_y != 0:
            out = np.roll(out, shift=shift_y, axis=0)

        # Noise injection
        noise = self._rng.normal(0.0, self.profile.sigma, size=(h, w, 3)).astype(np.float32)
        if self.mode == "matched" and self.profile.temporal_alpha > 0.0:
            if self._prev_noise is not None and self._prev_noise.shape == noise.shape:
                a = self.profile.temporal_alpha
                noise = a * self._prev_noise + (1.0 - a) * noise
            self._prev_noise = noise
        out = np.clip(out + noise, 0.0, 255.0).astype(np.uint8)

        # Blink timing
        blink_active = False
        if t_sec >= self._next_blink_s:
            blink_active = True
            jitter = (
                float(self._rng.uniform(-self.profile.blink_jitter_s, self.profile.blink_jitter_s))
                if self.mode == "matched"
                else 0.0
            )
            self._next_blink_s = t_sec + max(1.5, self.profile.blink_interval_s + jitter)

        return out, blink_active

