"""Layer 3 Production Input Backend: Linux /dev/input/event* evdev reader."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from logger.client import EventClient


class EvdevHotkeyListener:
    """Production raw keyboard reader over /dev/input/event*."""

    def __init__(
        self,
        device_path: str | Path,
        on_key: Callable[[str], None],
        events: Optional[EventClient] = None,
    ) -> None:
        self.device_path = Path(device_path)
        self.on_key = on_key
        self.events = events or EventClient(layer="L3")
        self._running = False

    def run_once(self, code_name: str, value: int = 1) -> None:
        """Process a single key event (value=1 press)."""
        if value == 1:
            self.events.emit("key_event", {"backend": "evdev", "key": code_name, "action": "press"})
            self.on_key(code_name)

    def run_loop(self) -> None:
        import evdev  # type: ignore

        dev = evdev.InputDevice(str(self.device_path))
        self._running = True
        for event in dev.read_loop():
            if not self._running:
                break
            if event.type == evdev.ecodes.EV_KEY and event.value == 1:
                key_name = evdev.ecodes.KEY.get(event.code, str(event.code))
                if isinstance(key_name, list):
                    key_name = key_name[0]
                self.run_once(str(key_name), value=1)

    def stop(self) -> None:
        self._running = False

