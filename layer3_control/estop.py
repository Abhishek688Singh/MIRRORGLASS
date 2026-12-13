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


class UsbRelayEStopListener:
    """Optional USB serial/HID E-Stop listener (/dev/ttyUSB*, /dev/hidraw*) with <100 ms poll."""

    def __init__(self, device_path: str, estop: EStopController, poll_interval_s: float = 0.01) -> None:
        self.device_path = device_path
        self.estop = estop
        self.poll_interval_s = poll_interval_s
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> bool:
        from pathlib import Path

        if not Path(self.device_path).exists():
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return True

    def _run(self) -> None:
        try:
            with open(self.device_path, "rb", buffering=0) as dev:
                while not self._stop.is_set():
                    data = dev.read(1)
                    if data and data[0] != 0:
                        self.estop.trigger(source=f"usb_relay:{self.device_path}")
                        break
                    time.sleep(self.poll_interval_s)
        except OSError:
            return

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=0.5)

