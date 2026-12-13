"""Layer 2 PlaybackEngine: 720p30 H.264 clip corpus player with crossfade & event logging."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np

from layer2_player.motion import MotionAugmentor, ProfileMode
from logger.client import EventClient

VALID_STATES = (
    "IDLE",
    "BLINK",
    "HEAD_LEFT",
    "HEAD_RIGHT",
    "HAND_RAISE",
    "SPEAK_NEUTRAL",
    "SPEAK_EMPHATIC",
)


@dataclass
class ClipSource:
    clip_id: str
    state: str
    frames: list[np.ndarray]
    fps: float = 30.0


def load_clip_frames(path: Path, fallback_shape: tuple[int, int, int] = (720, 1280, 3)) -> list[np.ndarray]:
    """Load video frames via PyAV; raises if file missing."""
    import av  # type: ignore

    frames: list[np.ndarray] = []
    with av.open(str(path)) as container:
        for frame in container.decode(video=0):
            frames.append(frame.to_ndarray(format="bgr24"))
    if not frames:
        raise ValueError(f"Clip {path} decoded 0 frames")
    return frames


class PlaybackEngine:
    """Plays looping state clips with PTS-indexed lookup and smooth crossfades."""

    def __init__(
        self,
        clips_dir: str | Path = "clips",
        profile_mode: ProfileMode = "plain",
        event_client: Optional[EventClient] = None,
        fps: float = 30.0,
        synthetic_shape: tuple[int, int, int] = (720, 1280, 3),
    ) -> None:
        self.clips_dir = Path(clips_dir)
        self.fps = fps
        self.synthetic_shape = synthetic_shape
        self.augmentor = MotionAugmentor(mode=profile_mode)
        self.events = event_client or EventClient(layer="L2")
        self._clips: dict[str, ClipSource] = {}
        self._state = "IDLE"
        self._prev_state: Optional[str] = None
        self._crossfade_total_frames = 0
        self._crossfade_pos = 0
        self._loop_counts: dict[str, int] = {}

    def register_clip(self, state: str, clip_id: str, frames: list[np.ndarray]) -> None:
        if state not in VALID_STATES:
            raise ValueError(f"Unknown clip state: {state}")
        self._clips[state] = ClipSource(clip_id=clip_id, state=state, frames=frames, fps=self.fps)
        self._loop_counts.setdefault(state, 0)

    def load_corpus(self) -> int:
        """Load MP4 clips from clips_dir named <state>_*.mp4 (e.g. idle_01.mp4)."""
        loaded = 0
        if not self.clips_dir.exists():
            return 0
        for p in sorted(self.clips_dir.glob("*.mp4")):
            stem = p.stem.upper()
            matched_state = next((s for s in VALID_STATES if stem.startswith(s)), None)
            if matched_state is not None and matched_state not in self._clips:
                frames = load_clip_frames(p, self.synthetic_shape)
                self.register_clip(matched_state, p.name, frames)
                loaded += 1
        return loaded

    def _get_or_make_frames(self, state: str) -> ClipSource:
        if state in self._clips:
            return self._clips[state]
        # Deterministic synthetic fallback for unit tests / offline CI without MP4 corpus
        h, w, c = self.synthetic_shape
        n = 30
        base_val = (VALID_STATES.index(state) * 30 + 40) % 220 if state in VALID_STATES else 100
        frames = [np.full((h, w, c), (base_val + i) % 255, dtype=np.uint8) for i in range(n)]
        clip = ClipSource(clip_id=f"synthetic_{state.lower()}", state=state, frames=frames, fps=self.fps)
        self._clips[state] = clip
        self._loop_counts.setdefault(state, 0)
        return clip

    def set_state(self, state: str) -> None:
        if state not in VALID_STATES:
            raise ValueError(f"Invalid state: {state}")
        if state != self._state:
            prev = self._state
            self._state = state
            clip = self._get_or_make_frames(state)
            self.events.emit("state_change", {"from": prev, "to": state})
            self.events.emit("clip_id", {"state": state, "clip_id": clip.clip_id})

    def transition_to(self, state: str, crossfade_ms: int = 150) -> None:
        if state not in VALID_STATES:
            raise ValueError(f"Invalid state: {state}")
        if state == self._state:
            return
        self._prev_state = self._state
        self._state = state
        self._crossfade_total_frames = max(0, int(round((crossfade_ms / 1000.0) * self.fps)))
        self._crossfade_pos = 0
        clip = self._get_or_make_frames(state)
        self.events.emit("state_change", {"from": self._prev_state, "to": state})
        self.events.emit("clip_id", {"state": state, "clip_id": clip.clip_id})
        if self._crossfade_total_frames > 0:
            self.events.emit("crossfade_start", {"from": self._prev_state, "to": state, "frames": self._crossfade_total_frames})

    def get_frame(self, pts_ns: int) -> np.ndarray:
        t_sec = pts_ns / 1e9
        frame_idx = int(round(t_sec * self.fps))
        clip = self._get_or_make_frames(self._state)
        n = len(clip.frames)
        if self._state in ("IDLE", "SPEAK_NEUTRAL", "SPEAK_EMPHATIC") and n > 2:
            period = 2 * n - 2
            pos = frame_idx % period
            idx = pos if pos < n else period - pos
        else:
            idx = frame_idx % n
        if frame_idx > 0 and idx == 0:
            self._loop_counts[self._state] = self._loop_counts.get(self._state, 0) + 1
            self.events.emit("loop_iteration", {"state": self._state, "clip_id": clip.clip_id, "iteration": self._loop_counts[self._state]})

        frame = clip.frames[idx]
        if self._crossfade_total_frames > 0 and self._prev_state is not None:
            prev_clip = self._get_or_make_frames(self._prev_state)
            prev_frame = prev_clip.frames[frame_idx % len(prev_clip.frames)]
            alpha = min(1.0, (self._crossfade_pos + 1) / self._crossfade_total_frames)
            frame = ((1.0 - alpha) * prev_frame.astype(np.float32) + alpha * frame.astype(np.float32)).astype(np.uint8)
            self._crossfade_pos += 1
            if self._crossfade_pos >= self._crossfade_total_frames:
                self.events.emit("crossfade_end", {"to": self._state})
                self._crossfade_total_frames = 0
                self._prev_state = None

        aug, _blink = self.augmentor.apply(frame, t_sec)
        return aug

