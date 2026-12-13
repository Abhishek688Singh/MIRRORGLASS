"""Phase 8 §12 Dataset Acceptance Tests: 4-way parity and residual < 1 frame."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from analysis.detectors.av_sync_step import detect_av_sync_steps
from analysis.detectors.prnu import estimate_prnu_reference, score_prnu_correlation
from analysis.score_checker import score_session_labels
from layer6_recording.align_recordings import FRAME_DURATION_MS_30FPS, align_session
from layer6_recording.build_dataset import package_session
from logger.client import EventClient


def test_dataset_4way_parity_and_alignment(tmp_path: Path) -> None:
    sdir = tmp_path / "session_01"
    events_path = sdir / "events.jsonl"
    client = EventClient(layer="L5", session_id="s01", fallback_jsonl=events_path)

    n_frames = 20
    for i in range(n_frames):
        client.emit(
            "output_frame",
            {
                "frame_idx": i,
                "pts_ns": i * 33_333_333,
                "source": "real" if i < 10 else "generated",
                "state": "IDLE" if i < 10 else "SPEAKING",
            },
        )

    # Alignment with 2-frame integer lag -> residual ~ 0 ms (< 1 frame)
    sig = np.sin(np.linspace(0, 4 * np.pi, 60))
    obs = np.roll(sig, 2)
    alignment = align_session(sdir, sig, obs, sample_rate_hz=30.0, events=client)
    assert abs(float(alignment["residual_offset_ms"])) < FRAME_DURATION_MS_30FPS
    assert alignment["sub_frame_ok"] is True

    package_session(sdir, "s01", "mixed_switch", profile_mode="matched", descriptor_variant="B", render_mkv=True)

    labels = json.loads((sdir / "labels.json").read_text(encoding="utf-8"))
    meta = json.loads((sdir / "meta.json").read_text(encoding="utf-8"))
    assert len(labels) == n_frames
    assert meta["frame_count"] == n_frames
    assert (sdir / "labels.mkv").exists()
    assert (sdir / "events.jsonl").exists()
    assert (sdir / "recording_alignment.json").exists()
    assert (sdir / "README.md").exists()


def test_blind_detectors_and_score_checker(tmp_path: Path) -> None:
    sdir = tmp_path / "session_02"
    events_path = sdir / "events.jsonl"
    client = EventClient(layer="L5", session_id="s02", fallback_jsonl=events_path)
    for i in range(10):
        client.emit(
            "output_frame",
            {"frame_idx": i, "pts_ns": i * 33_333_333, "source": "real" if i < 5 else "generated", "state": "IDLE"},
        )
    package_session(sdir, "s02", "mixed_switch", render_mkv=False)

    rng = np.random.default_rng(7)
    sensor_pattern = rng.normal(0.0, 5.0, size=(32, 32)).astype(np.float32)
    baseline = [np.clip(128.0 + sensor_pattern + rng.normal(0, 0.5, (32, 32)), 0, 255).astype(np.uint8) for _ in range(5)]
    prnu_ref = estimate_prnu_reference(baseline)

    real_frames = [np.clip(128.0 + sensor_pattern + rng.normal(0, 0.5, (32, 32)), 0, 255).astype(np.uint8) for _ in range(5)]
    gen_frames = [np.clip(128.0 + rng.normal(0, 1.0, (32, 32)), 0, 255).astype(np.uint8) for _ in range(5)]
    preds = score_prnu_correlation(real_frames + gen_frames, prnu_ref, threshold=0.2)
    metrics = score_session_labels(sdir / "labels.json", preds)
    assert metrics["f1"] >= 0.8

    steps = detect_av_sync_steps([2.0, 2.5, 2.1, 25.0, 24.8], step_threshold_ms=15.0)
    assert steps == [3]

