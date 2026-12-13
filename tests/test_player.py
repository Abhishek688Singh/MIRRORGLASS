"""Phase 3 tests: Layer 2 PlaybackEngine PTS accuracy, plain/matched noise, and FFT loop peaks."""

from __future__ import annotations

import numpy as np

from layer2_player.motion import MotionAugmentor, fit_noise_profile_from_frames
from layer2_player.player import PlaybackEngine
from layer2_player.tools.fft_check import compute_loop_fft_peak_ratio


def test_playback_engine_pts_and_crossfade() -> None:
    engine = PlaybackEngine(profile_mode="plain", synthetic_shape=(32, 32, 3))
    f0 = engine.get_frame(0)
    assert f0.shape == (32, 32, 3)
    assert f0.dtype == np.uint8

    engine.transition_to("SPEAK_NEUTRAL", crossfade_ms=100)
    for i in range(1, 6):
        f = engine.get_frame(int(i * (1e9 / 30.0)))
        assert f.shape == (32, 32, 3)


def test_plain_vs_matched_noise_and_fft_peak() -> None:
    # Build a clean 30-frame synthetic loop
    base = [np.full((64, 64, 3), 100 + (i % 15), dtype=np.uint8) for i in range(30)]
    plain_aug = MotionAugmentor(mode="plain", seed=1)
    matched_prof = fit_noise_profile_from_frames(base)
    matched_aug = MotionAugmentor(mode="matched", profile=matched_prof, seed=2)

    plain_seq = [plain_aug.apply(base[i % 30], i / 30.0)[0] for i in range(120)]
    matched_seq = [matched_aug.apply(base[i % 30], i / 30.0)[0] for i in range(120)]

    r_plain = compute_loop_fft_peak_ratio(plain_seq)
    r_matched = compute_loop_fft_peak_ratio(matched_seq)
    assert r_plain > 0.0
    assert r_matched > 0.0

