"""Production path, runtime socket, and config validation helpers."""

from __future__ import annotations

import os
import re
import shutil
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def get_data_dir(root: Path = ROOT) -> Path:
    """Return a writable directory for sessions and user data.

    Uses MIRRORGLASS_DATA_DIR if set; otherwise uses `root` when writable
    (source checkout), or ~/.local/share/mirrorglass when installed system-wide.
    """
    override = os.environ.get("MIRRORGLASS_DATA_DIR")
    if override:
        p = Path(override).expanduser()
        p.mkdir(parents=True, exist_ok=True)
        return p
    if os.access(root, os.W_OK):
        return root
    xdg = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    p = xdg / "mirrorglass"
    p.mkdir(parents=True, exist_ok=True)
    return p


def get_runtime_dir() -> Path:
    """Return a private 0700 directory for Unix domain sockets."""
    xdg_rt = os.environ.get("XDG_RUNTIME_DIR")
    if xdg_rt and os.access(xdg_rt, os.W_OK):
        p = Path(xdg_rt) / "mirrorglass"
    else:
        p = Path(tempfile.gettempdir()) / f"mirrorglass_{os.getuid()}"
    p.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(p, 0o700)
    except OSError:
        pass
    return p


def sanitize_session_id(session_id: str) -> str:
    """Sanitize a session identifier for safe use in file and socket names."""
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", session_id.strip()).lstrip("._-")
    return cleaned or "session"


def validate_video_config(
    camera: str,
    vcam_device: str,
    synthetic: bool,
    stream_vcam: bool,
) -> None:
    """Validate ffmpeg availability and camera/vcam device configuration."""
    if shutil.which("ffmpeg") is None:
        raise RuntimeError("ffmpeg is not installed or not on PATH.")
    if not synthetic and not camera.strip():
        raise ValueError("Input camera device cannot be empty when Synthetic Input is off.")
    if not synthetic and stream_vcam and camera.strip() == vcam_device.strip():
        raise ValueError(
            f"Input camera and Zoom VCam output cannot be the same device ({camera})."
        )
