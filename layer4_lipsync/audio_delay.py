"""Layer 4 Virtual-Mic Audio Delay Line (D1).

Sets virtual-mic delay at session start (measured_total - target_offset) to keep
A/V offset < 40 ms and logs audio_delay_adjusted.
"""

from __future__ import annotations

from collections import deque
from typing import Optional

import numpy as np

from logger.client import EventClient


class AudioDelayLine:
    """Sample-accurate FIFO delay line for 16 kHz / 48 kHz mono/stereo audio."""

    def __init__(
        self,
        sample_rate: int = 16000,
        delay_ms: float = 0.0,
        events: Optional[EventClient] = None,
    ) -> None:
        self.sample_rate = sample_rate
        self.delay_ms = max(0.0, delay_ms)
        self.events = events or EventClient(layer="L4")
        self._delay_samples = int(round((self.delay_ms / 1000.0) * self.sample_rate))
        self._buf: deque[float] = deque([0.0] * self._delay_samples, maxlen=max(1, self._delay_samples + sample_rate * 2))

    def configure_for_session(self, measured_video_latency_ms: float, target_av_offset_ms: float = 0.0) -> float:
        new_delay_ms = max(0.0, measured_video_latency_ms - target_av_offset_ms)
        self.delay_ms = new_delay_ms
        self._delay_samples = int(round((new_delay_ms / 1000.0) * self.sample_rate))
        self._buf = deque([0.0] * self._delay_samples, maxlen=max(1, self._delay_samples + self.sample_rate * 2))
        self.events.emit(
            "audio_delay_adjusted",
            {
                "measured_video_latency_ms": measured_video_latency_ms,
                "target_av_offset_ms": target_av_offset_ms,
                "applied_delay_ms": new_delay_ms,
            },
        )
        return new_delay_ms

    def push_and_pop(self, samples: np.ndarray) -> np.ndarray:
        if self._delay_samples == 0:
            return samples
        out = np.empty_like(samples, dtype=np.float32)
        for i, s in enumerate(samples.astype(np.float32)):
            self._buf.append(float(s))
            out[i] = self._buf.popleft()
        return out

