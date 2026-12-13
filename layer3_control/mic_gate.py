"""Layer 3 Hybrid Speech Gate (D4): VAD + 20 Hz OS mute poller.

Rule: speaking = VAD_active OR (OS_unmuted AND VAD_active_within_300ms)
"""

from __future__ import annotations

import re
import subprocess
import time
from typing import Optional

from logger.client import EventClient


def parse_pactl_default_mute(pactl_output: str) -> bool:
    """Return True if OS mic is UNMUTED (Mute: no), False if muted or unknown."""
    m = re.search(r"Mute:\s*(yes|no)", pactl_output, re.IGNORECASE)
    if not m:
        return True
    return m.group(1).lower() == "no"


def query_os_mic_unmuted() -> bool:
    try:
        res = subprocess.run(["pactl", "list", "sources"], capture_output=True, text=True, check=False, timeout=0.5)
        if res.returncode != 0:
            return True
        return parse_pactl_default_mute(res.stdout)
    except (OSError, subprocess.SubprocessError):
        return True


class HybridSpeechGate:
    """Combines frame-level VAD with OS mute state and 300 ms hangover."""

    def __init__(
        self,
        hangover_ms: float = 300.0,
        events: Optional[EventClient] = None,
    ) -> None:
        self.hangover_ns = int(hangover_ms * 1e6)
        self.events = events or EventClient(layer="L3")
        self._last_vad_active_ns: Optional[int] = None
        self._last_state: Optional[bool] = None

    def update(self, vad_active: bool, os_unmuted: bool, now_ns: Optional[int] = None) -> bool:
        now = time.monotonic_ns() if now_ns is None else now_ns
        if vad_active:
            self._last_vad_active_ns = now

        recent_vad = (
            self._last_vad_active_ns is not None and (now - self._last_vad_active_ns) <= self.hangover_ns
        )
        resolved = bool(vad_active or (os_unmuted and recent_vad))

        if resolved != self._last_state:
            self._last_state = resolved
            self.events.emit(
                "mic_state",
                {
                    "vad_active": vad_active,
                    "os_unmuted": os_unmuted,
                    "resolved_speaking": resolved,
                },
            )
        return resolved

