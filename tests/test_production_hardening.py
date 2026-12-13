from pathlib import Path

import numpy as np
import pytest

from common.paths import get_data_dir, get_runtime_dir, sanitize_session_id, validate_video_config
from layer1_vcam.mirrorcam_kmod.shm_to_mirrorcam import bgra_to_yuyv
from layer2_player.player import VALID_STATES
from layer3_control.mic_gate import WebRtcVadGate
from scripts.gui import GESTURE_CLIPS, bgr_to_ppm_bytes, clip_path_for_state


def test_sanitize_session_id() -> None:
    assert sanitize_session_id("../evil/name?1") == "evil_name_1"
    assert sanitize_session_id("...") == "session"
    assert sanitize_session_id("gui_123-ok") == "gui_123-ok"


def test_get_data_dir_override_and_readonly_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    custom = tmp_path / "custom_data"
    monkeypatch.setenv("MIRRORGLASS_DATA_DIR", str(custom))
    assert get_data_dir(tmp_path) == custom
    assert custom.exists()

    monkeypatch.delenv("MIRRORGLASS_DATA_DIR")
    ro = tmp_path / "readonly_opt"
    ro.mkdir()
    ro.chmod(0o555)
    xdg = tmp_path / "xdg_data"
    monkeypatch.setenv("XDG_DATA_HOME", str(xdg))
    try:
        resolved = get_data_dir(ro)
        assert resolved == xdg / "mirrorglass"
        assert resolved.exists()
    finally:
        ro.chmod(0o755)


def test_get_runtime_dir_is_private(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    rt = get_runtime_dir()
    assert rt == tmp_path / "mirrorglass"
    assert (rt.stat().st_mode & 0o777) == 0o700


def test_validate_video_config_rejects_same_device() -> None:
    with pytest.raises(ValueError, match="cannot be the same device"):
        validate_video_config("/dev/video0", "/dev/video0", synthetic=False, stream_vcam=True)

    # Allowed when synthetic=True or stream_vcam=False
    validate_video_config("/dev/video0", "/dev/video0", synthetic=True, stream_vcam=True)
    validate_video_config("/dev/video0", "/dev/video0", synthetic=False, stream_vcam=False)


def test_bgr_to_ppm_bytes_header_and_size() -> None:
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    ppm = bgr_to_ppm_bytes(frame)
    prefix = b"P6\n640 360\n255\n"
    assert ppm.startswith(prefix)
    assert len(ppm) == len(prefix) + 640 * 360 * 3


def test_gesture_clips_match_player_states(tmp_path: Path) -> None:
    for state, _label in GESTURE_CLIPS:
        assert state in VALID_STATES
        p = clip_path_for_state(tmp_path, state)
        assert p.name == f"{state.lower()}_01.mp4"
        assert p.stem.upper().startswith(state)


def test_bgra_to_yuyv_size_and_vad_gate() -> None:
    bgra = np.full((16, 32, 4), 128, dtype=np.uint8)
    yuyv = bgra_to_yuyv(bgra)
    assert len(yuyv) == 16 * 32 * 2

    vad = WebRtcVadGate()
    assert vad.is_speech(np.zeros(320, dtype=np.float32)) is False
    assert vad.is_speech(np.full(320, 0.2, dtype=np.float32)) is True

