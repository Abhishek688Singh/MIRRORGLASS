"""Layer 3 Dev-Only Input Backend: pynput keyboard listener."""

from __future__ import annotations

from typing import Callable, Optional

from logger.client import EventClient


class PynputHotkeyListener:
    """Development-only hotkey listener using pynput."""

    def __init__(self, on_key: Callable[[str], None], events: Optional[EventClient] = None) -> None:
        self.on_key = on_key
        self.events = events or EventClient(layer="L3")
        self._listener = None

    def start(self) -> None:
        from pynput import keyboard  # type: ignore

        def _on_press(key: object) -> None:
            name = getattr(key, "char", None) or str(key)
            self.events.emit("key_event", {"backend": "pynput", "key": name, "action": "press"})
            self.on_key(name)

        self._listener = keyboard.Listener(on_press=_on_press)
        self._listener.start()

    def stop(self) -> None:
        if self._listener is not None:
            self._listener.stop()
            self._listener = None

