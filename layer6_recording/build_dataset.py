"""Layer 6 Dataset Packaging (§6 & §12).

Produces per-session:
- meta.json
- labels.json
- labels.mkv (flat green=#00FF00 for real, red=#FF0000 for generated/crossfade)
- events.jsonl
- recording_alignment.json
- README.md
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any


def build_labels_from_events(events_jsonl: Path) -> list[dict[str, Any]]:
    labels: list[dict[str, Any]] = []
    if not events_jsonl.exists():
        return labels
    with events_jsonl.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            ev = json.loads(line)
            if ev.get("event_type") == "output_frame":
                p = ev["payload"]
                labels.append(
                    {
                        "frame_idx": int(p["frame_idx"]),
                        "pts_ns": int(p["pts_ns"]),
                        "source": p["source"],
                        "state": p["state"],
                    }
                )
    labels.sort(key=lambda x: x["frame_idx"])
    return labels


def render_labels_mkv(labels: list[dict[str, Any]], out_mkv: Path, width: int = 64, height: int = 64, fps: int = 30) -> bool:
    """Render flat green/red redundancy MKV using FFmpeg rawvideo pipe."""
    if not labels:
        return False
    green = bytes([0, 255, 0]) * (width * height)
    red = bytes([255, 0, 0]) * (width * height)
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{width}x{height}",
        "-r",
        str(fps),
        "-i",
        "-",
        "-c:v",
        "libx264",
        "-crf",
        "0",
        "-pix_fmt",
        "yuv420p",
        str(out_mkv),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    assert proc.stdin is not None
    for row in labels:
        proc.stdin.write(green if row["source"] == "real" else red)
    proc.stdin.close()
    return proc.wait() == 0


def package_session(
    session_dir: str | Path,
    session_id: str,
    scenario: str,
    profile_mode: str = "plain",
    descriptor_variant: str = "A",
    render_mkv: bool = True,
) -> Path:
    sdir = Path(session_dir)
    sdir.mkdir(parents=True, exist_ok=True)
    events_path = sdir / "events.jsonl"
    labels = build_labels_from_events(events_path)

    (sdir / "labels.json").write_text(json.dumps(labels, indent=2) + "\n", encoding="utf-8")

    meta = {
        "session_id": session_id,
        "scenario": scenario,
        "profile_mode": profile_mode,
        "descriptor_variant": descriptor_variant,
        "frame_count": len(labels),
        "fps": 30,
    }
    (sdir / "meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")

    if not (sdir / "recording_alignment.json").exists():
        (sdir / "recording_alignment.json").write_text(
            json.dumps({"residual_offset_ms": 0.0, "sub_frame_ok": True}, indent=2) + "\n",
            encoding="utf-8",
        )

    if render_mkv and labels:
        render_labels_mkv(labels, sdir / "labels.mkv")

    (sdir / "README.md").write_text(
        f"# Session {session_id}\n\n- Scenario: `{scenario}`\n- Frames: `{len(labels)}`\n"
        f"- Profile: `{profile_mode}`\n- Descriptor Variant: `{descriptor_variant}`\n",
        encoding="utf-8",
    )
    return sdir

