"""Layer 3 Emergency Stop (E-Stop, D13): USB relay primary + software key backup (< 100 ms halt)."""

from __future__ import annotations

import threading
import time
from typing import Callable, Optional

from layer3_control.fsm import ControllerFSM
from logger.client import EventClient


class EStopController:
    """Halts capture and compositing within 100 ms when triggered."""

    def __init__(
        self,
        fsm: ControllerFSM,
        on_halt: Optional[Callable[[], None]] = None,
        events: Optional[EventClient] = None,
    ) -> None:
        self.fsm = fsm
        self.on_halt = on_halt
        self.events = events or EventClient(layer="L3")
        self.halted = threading.Event()
        self.trigger_latency_ms: Optional[float] = None

    def trigger(self, source: str = "software_key") -> float:
        t0 = time.monotonic_ns()
        self.halted.set()
        self.fsm.force_halt(trigger=f"estop:{source}")
        if self.on_halt is not None:
            self.on_halt()
        elapsed_ms = (time.monotonic_ns() - t0) / 1e6
        self.trigger_latency_ms = elapsed_ms
        self.events.emit(
            "estop_triggered",
            {"source": source, "halt_latency_ms": elapsed_ms, "within_100ms": elapsed_ms < 100.0},
        )
        return elapsed_ms

    def reset(self) -> None:
        self.halted.clear()
        self.fsm.transition("IDLE", trigger="estop_reset")

