"""Layer 3 Hotkey Router & Interactive Terminal Listener.

Default keybindings:
  1 / KEY_1 : Switch to REAL camera (IDLE)
  2 / KEY_2 : Switch to GENERATED feed (SPEAKING / SPEAK_NEUTRAL)
  b / KEY_B : Trigger BLINK gesture (generated)
  l / KEY_L : Trigger HEAD_LEFT gesture (generated)
  r / KEY_R : Trigger HEAD_RIGHT gesture (generated)
  h / KEY_H : Trigger HAND_RAISE gesture (generated)
  q / x     : Trigger E-Stop (< 100 ms halt)
"""

from __future__ import annotations

import select
import sys
import threading
from dataclasses import dataclass
from typing import Callable, Optional

from layer2_player.player import PlaybackEngine
from layer3_control.estop import EStopController
from layer3_control.fsm import ControllerFSM
from logger.client import EventClient

KEY_TO_ACTION: dict[str, tuple[str, str, Optional[str]]] = {
    "1": ("real", "IDLE", "IDLE"),
    "KEY_1": ("real", "IDLE", "IDLE"),
    "2": ("generated", "SPEAKING", "SPEAK_NEUTRAL"),
    "KEY_2": ("generated", "SPEAKING", "SPEAK_NEUTRAL"),
    "b": ("generated", "GESTURE_BLINK", "BLINK"),
    "KEY_B": ("generated", "GESTURE_BLINK", "BLINK"),
    "l": ("generated", "GESTURE_HEAD_LEFT", "HEAD_LEFT"),
    "KEY_L": ("generated", "GESTURE_HEAD_LEFT", "HEAD_LEFT"),
    "r": ("generated", "GESTURE_HEAD_RIGHT", "HEAD_RIGHT"),
    "KEY_R": ("generated", "GESTURE_HEAD_RIGHT", "HEAD_RIGHT"),
    "h": ("generated", "GESTURE_HAND_RAISE", "HAND_RAISE"),
    "KEY_H": ("generated", "GESTURE_HAND_RAISE", "HAND_RAISE"),
}

ESTOP_KEYS = {"q", "x", "KEY_Q", "KEY_X", "KEY_ESC"}


@dataclass
class HotkeyState:
    use_generated: bool = False
    manual_override: bool = False


class HotkeyRouter:
    """Thread-safe router translating key presses into L3 FSM + L2 Player + E-Stop."""

    def __init__(
        self,
        fsm: ControllerFSM,
        player: PlaybackEngine,
        estop: EStopController,
        events: Optional[EventClient] = None,
    ) -> None:
        self.fsm = fsm
        self.player = player
        self.estop = estop
        self.events = events or EventClient(layer="L3")
        self.state = HotkeyState()
        self._lock = threading.Lock()

    def handle_key(self, key: str) -> str:
        norm = key.strip()
        if norm in ESTOP_KEYS:
            self.events.emit("key_event", {"backend": "hotkey", "key": norm, "action": "estop"})
            self.estop.trigger(source=f"hotkey:{norm}")
            return "estop"

        action = KEY_TO_ACTION.get(norm) or KEY_TO_ACTION.get(norm.lower())
        if action is None:
            return "ignored"

        source_mode, fsm_target, player_state = action
        with self._lock:
            self.state.manual_override = True
            self.state.use_generated = source_mode == "generated"
            self.events.emit("key_event", {"backend": "hotkey", "key": norm, "action": fsm_target})
            self.fsm.transition(fsm_target, trigger=f"hotkey:{norm}")
            if player_state is not None:
                self.player.transition_to(player_state, crossfade_ms=150)
        return fsm_target


class TerminalHotkeyListener:
    """Non-blocking single-key stdin listener using termios/cbreak when attached to a TTY."""

    def __init__(self, on_key: Callable[[str], None]) -> None:
        self.on_key = on_key
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._old_settings = None

    def start(self) -> bool:
        if not sys.stdin.isatty():
            return False
        import termios
        import tty

        fd = sys.stdin.fileno()
        self._old_settings = termios.tcgetattr(fd)
        tty.setcbreak(fd)
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return True

    def _loop(self) -> None:
        fd = sys.stdin.fileno()
        while not self._stop.is_set():
            r, _, _ = select.select([fd], [], [], 0.05)
            if r:
                ch = sys.stdin.read(1)
                if ch:
                    self.on_key(ch)

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=0.5)
        if self._old_settings is not None:
            import termios

            termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, self._old_settings)
            self._old_settings = None

