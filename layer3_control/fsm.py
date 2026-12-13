"""Layer 3 Explicit Finite State Machine (FSM) with transition-table validation."""

from __future__ import annotations

from typing import Optional

from logger.client import EventClient

FSM_STATES = (
    "IDLE",
    "GESTURE_BLINK",
    "GESTURE_HEAD_LEFT",
    "GESTURE_HEAD_RIGHT",
    "GESTURE_HAND_RAISE",
    "SPEAKING",
    "SWITCHING",
    "HALTED",
)

# Allowed transitions: state -> set of valid next states
TRANSITION_TABLE: dict[str, set[str]] = {
    "IDLE": {"GESTURE_BLINK", "GESTURE_HEAD_LEFT", "GESTURE_HEAD_RIGHT", "GESTURE_HAND_RAISE", "SPEAKING", "SWITCHING", "HALTED"},
    "GESTURE_BLINK": {"IDLE", "SPEAKING", "SWITCHING", "HALTED"},
    "GESTURE_HEAD_LEFT": {"IDLE", "SPEAKING", "SWITCHING", "HALTED"},
    "GESTURE_HEAD_RIGHT": {"IDLE", "SPEAKING", "SWITCHING", "HALTED"},
    "GESTURE_HAND_RAISE": {"IDLE", "SPEAKING", "SWITCHING", "HALTED"},
    "SPEAKING": {"IDLE", "GESTURE_BLINK", "GESTURE_HEAD_LEFT", "GESTURE_HEAD_RIGHT", "GESTURE_HAND_RAISE", "SWITCHING", "HALTED"},
    "SWITCHING": {"IDLE", "SPEAKING", "HALTED"},
    "HALTED": {"IDLE"},
}


class ControllerFSM:
    """Explicit state machine driving Layer 2/4/5 transitions."""

    def __init__(self, initial_state: str = "IDLE", events: Optional[EventClient] = None) -> None:
        if initial_state not in FSM_STATES:
            raise ValueError(f"Invalid initial state: {initial_state}")
        self.state = initial_state
        self.events = events or EventClient(layer="L3")

    def can_transition(self, target: str) -> bool:
        return target in TRANSITION_TABLE.get(self.state, set())

    def transition(self, target: str, trigger: str = "manual") -> bool:
        if target == self.state:
            return True
        if not self.can_transition(target):
            return False
        prev = self.state
        self.state = target
        self.events.emit(
            "fsm_transition",
            {"from_state": prev, "to_state": target, "trigger": trigger},
        )
        return True

    def force_halt(self, trigger: str = "estop") -> None:
        prev = self.state
        self.state = "HALTED"
        self.events.emit(
            "fsm_transition",
            {"from_state": prev, "to_state": "HALTED", "trigger": trigger},
        )

