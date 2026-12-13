"""MIRRORGLASS Event Logger Client.

Emits schema-conformant events to the Unix domain socket event server,
with optional local JSONL fallback when running standalone/offline.
"""

from __future__ import annotations

import json
import socket
import time
from pathlib import Path
from typing import Any, Optional

DEFAULT_SOCK_PATH = "/run/mirrorglass/events.sock"


class EventClient:
    """Thread-safe / lightweight client for MIRRORGLASS structured events."""

    def __init__(
        self,
        layer: str,
        session_id: str = "default",
        sock_path: str | Path = DEFAULT_SOCK_PATH,
        fallback_jsonl: Optional[str | Path] = None,
    ) -> None:
        self.layer = layer
        self.session_id = session_id
        self.sock_path = Path(sock_path)
        self.fallback_jsonl = Path(fallback_jsonl) if fallback_jsonl else None
        self._sock: Optional[socket.socket] = None

    def connect(self) -> bool:
        if self._sock is not None:
            return True
        if not self.sock_path.exists():
            return False
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.connect(str(self.sock_path))
            self._sock = s
            return True
        except OSError:
            return False

    def emit(self, event_type: str, payload: dict[str, Any]) -> dict[str, Any]:
        event = {
            "schema_version": "1.0",
            "session_id": self.session_id,
            "ts_monotonic_ns": time.monotonic_ns(),
            "ts_realtime_ns": time.time_ns(),
            "layer": self.layer,
            "event_type": event_type,
            "payload": payload,
        }
        line = json.dumps(event, separators=(",", ":")) + "\n"
        sent = False
        if self.connect() and self._sock is not None:
            try:
                self._sock.sendall(line.encode("utf-8"))
                sent = True
            except OSError:
                self.close()
        if not sent and self.fallback_jsonl is not None:
            self.fallback_jsonl.parent.mkdir(parents=True, exist_ok=True)
            with self.fallback_jsonl.open("a", encoding="utf-8") as f:
                f.write(line)
        return event

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def __enter__(self) -> "EventClient":
        self.connect()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

