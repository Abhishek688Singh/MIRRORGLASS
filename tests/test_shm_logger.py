"""Phase 0 tests: SPSC ring buffer parity, overrun recovery, and JSON Schema draft-07 validation."""

from __future__ import annotations

import json
import socket
import tempfile
import threading
import time
from pathlib import Path

import pytest

from common.shm_ring import DEFAULT_RING_CAPACITY, ShmRingBuffer
from logger.client import EventClient
from logger.event_server import EventServer, load_validator


def test_schema_validates_sample_events() -> None:
    validator = load_validator()
    sample = {
        "schema_version": "1.0",
        "session_id": "s01",
        "ts_monotonic_ns": 123456789,
        "ts_realtime_ns": 1700000000000000000,
        "layer": "L5",
        "event_type": "output_frame",
        "payload": {
            "frame_idx": 0,
            "pts_ns": 33333333,
            "source": "real",
            "state": "IDLE",
            "write_seq": 1,
        },
    }
    validator.validate(sample)


def test_schema_rejects_invalid_output_frame() -> None:
    validator = load_validator()
    bad = {
        "schema_version": "1.0",
        "ts_monotonic_ns": 100,
        "ts_realtime_ns": 200,
        "layer": "L5",
        "event_type": "output_frame",
        "payload": {"frame_idx": 0},  # missing pts_ns, source, state
    }
    with pytest.raises(Exception):
        validator.validate(bad)


def test_event_server_and_client_roundtrip(tmp_path: Path) -> None:
    sock_path = tmp_path / "events.sock"
    out_path = tmp_path / "events.jsonl"
    srv = EventServer(sock_path=sock_path, output_path=out_path)
    srv.start()
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    try:
        with EventClient(layer="L3", session_id="test_sess", sock_path=sock_path) as client:
            client.emit(
                "fsm_transition",
                {"from_state": "IDLE", "to_state": "SPEAKING", "trigger": "vad_active"},
            )
            client.emit(
                "mic_state",
                {"vad_active": True, "os_unmuted": True, "resolved_speaking": True},
            )
        # Wait briefly for server thread to flush
        deadline = time.monotonic() + 2.0
        while srv.accepted_count < 2 and time.monotonic() < deadline:
            time.sleep(0.02)
    finally:
        srv.stop()
        t.join(timeout=1.0)

    assert srv.accepted_count == 2
    assert srv.rejected_count == 0
    lines = out_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2
    ev0 = json.loads(lines[0])
    assert ev0["event_type"] == "fsm_transition"


def test_shm_ring_push_pop_and_overrun(tmp_path: Path) -> None:
    shm_file = tmp_path / "mirrorcam_test_ring"
    with ShmRingBuffer(shm_file, create=True, capacity=4, width=4, height=2) as prod:
        with ShmRingBuffer(shm_file, create=False) as cons:
            assert prod.capacity == 4
            assert cons.capacity == 4
            frame = bytes([0x5A]) * (4 * 4 * 2)
            assert prod.push_frame(frame, 4, 2, 16, pts_ns=1000, source=0)
            popped = cons.pop_frame()
            assert popped is not None
            meta, payload = popped
            assert meta.seq == 0
            assert meta.pts_ns == 1000
            assert payload == frame

            # Overrun: push 6 frames into capacity=4 without reading
            for i in range(6):
                f = bytes([i + 1]) * (4 * 4 * 2)
                assert prod.push_frame(f, 4, 2, 16, pts_ns=2000 + i, source=1)
            assert prod.overrun_count == 2
            popped2 = cons.pop_frame()
            assert popped2 is not None
            meta2, payload2 = popped2
            assert meta2.seq == 3
            assert payload2[0] == 3

