"""MIRRORGLASS Event Logger Server.

Listens on a Unix domain socket (/run/mirrorglass/events.sock by default),
validates incoming newline-delimited JSON events against schema/events.schema.json,
and appends valid events to events.jsonl.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import sys
import threading
from pathlib import Path
from typing import Optional

import jsonschema

DEFAULT_SOCK_PATH = "/run/mirrorglass/events.sock"
DEFAULT_SCHEMA_PATH = Path(__file__).resolve().parent.parent / "schema" / "events.schema.json"


def load_validator(schema_path: Path = DEFAULT_SCHEMA_PATH) -> jsonschema.Draft7Validator:
    with schema_path.open("r", encoding="utf-8") as f:
        schema = json.load(f)
    jsonschema.Draft7Validator.check_schema(schema)
    return jsonschema.Draft7Validator(schema)


class EventServer:
    """Append-only JSONL event server over AF_UNIX stream socket."""

    def __init__(
        self,
        sock_path: str | Path = DEFAULT_SOCK_PATH,
        output_path: str | Path = "events.jsonl",
        schema_path: Path = DEFAULT_SCHEMA_PATH,
        strict: bool = True,
    ) -> None:
        self.sock_path = Path(sock_path)
        self.output_path = Path(output_path)
        self.validator = load_validator(schema_path)
        self.strict = strict
        self._stop_event = threading.Event()
        self._write_lock = threading.Lock()
        self._server_sock: Optional[socket.socket] = None
        self._out_file = None
        self.accepted_count = 0
        self.rejected_count = 0

    def start(self) -> None:
        self.sock_path.parent.mkdir(parents=True, exist_ok=True)
        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        if self.sock_path.exists():
            self.sock_path.unlink()

        self._out_file = self.output_path.open("a", encoding="utf-8", buffering=1)
        self._server_sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._server_sock.bind(str(self.sock_path))
        self._server_sock.listen(64)
        self._server_sock.settimeout(0.2)

    def serve_forever(self) -> None:
        if self._server_sock is None:
            self.start()
        assert self._server_sock is not None
        threads: list[threading.Thread] = []
        while not self._stop_event.is_set():
            try:
                conn, _ = self._server_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            t = threading.Thread(target=self._handle_client, args=(conn,), daemon=True)
            t.start()
            threads.append(t)
        for t in threads:
            t.join(timeout=1.0)

    def _handle_client(self, conn: socket.socket) -> None:
        with conn, conn.makefile("r", encoding="utf-8") as reader:
            for line in reader:
                line = line.strip()
                if not line:
                    continue
                self.ingest_line(line)

    def ingest_line(self, line: str) -> bool:
        try:
            event = json.loads(line)
            self.validator.validate(event)
        except (json.JSONDecodeError, jsonschema.ValidationError) as exc:
            self.rejected_count += 1
            if self.strict:
                print(f"[event_server] rejected invalid event: {exc}", file=sys.stderr)
            return False

        serialized = json.dumps(event, separators=(",", ":"))
        with self._write_lock:
            if self._out_file is not None:
                self._out_file.write(serialized + "\n")
                self._out_file.flush()
            self.accepted_count += 1
        return True

    def stop(self) -> None:
        self._stop_event.set()
        if self._server_sock is not None:
            try:
                self._server_sock.close()
            except OSError:
                pass
            self._server_sock = None
        if self._out_file is not None:
            self._out_file.flush()
            self._out_file.close()
            self._out_file = None
        if self.sock_path.exists():
            try:
                self.sock_path.unlink()
            except OSError:
                pass


def main() -> int:
    parser = argparse.ArgumentParser(description="MIRRORGLASS Unix socket event logger")
    parser.add_argument("--sock", default=DEFAULT_SOCK_PATH, help="Unix socket path")
    parser.add_argument("--out", default="events.jsonl", help="Output JSONL path")
    parser.add_argument("--schema", default=str(DEFAULT_SCHEMA_PATH), help="Schema JSON path")
    args = parser.parse_args()

    srv = EventServer(sock_path=args.sock, output_path=args.out, schema_path=Path(args.schema))
    srv.start()

    def _handle_sig(_signum: int, _frame: object) -> None:
        srv.stop()

    signal.signal(signal.SIGINT, _handle_sig)
    signal.signal(signal.SIGTERM, _handle_sig)
    try:
        srv.serve_forever()
    finally:
        srv.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

