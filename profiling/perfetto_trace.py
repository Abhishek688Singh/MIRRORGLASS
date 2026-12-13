"""Perfetto Tracing & GPU Telemetry Emitter (D21).

Correlates CPU stages (CLOCK_MONOTONIC) with 10 Hz nvidia-smi GPU samples
in Chrome/Perfetto JSON trace format.
"""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path
from typing import Any, Optional

from logger.client import EventClient


def sample_nvidia_smi() -> Optional[dict[str, float]]:
    """Query GPU utilization and memory via nvidia-smi if available."""
    try:
        res = subprocess.run(
            ["nvidia-smi", "--query-gpu=utilization.gpu,memory.used", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            check=False,
            timeout=1.0,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return None
        parts = [p.strip() for p in res.stdout.strip().splitlines()[0].split(",")]
        return {"gpu_util_pct": float(parts[0]), "mem_used_mib": float(parts[1])}
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


class PerfettoTracer:
    """Lightweight Perfetto / Chrome Trace Event JSON writer."""

    def __init__(self, events: Optional[EventClient] = None) -> None:
        self.events = events or EventClient(layer="L4")
        self.trace_events: list[dict[str, Any]] = []

    def record_span(self, name: str, cat: str, start_ns: int, end_ns: int, pid: int = 1, tid: int = 1) -> None:
        self.trace_events.append(
            {
                "name": name,
                "cat": cat,
                "ph": "X",
                "ts": start_ns / 1000.0,
                "dur": max(0.0, (end_ns - start_ns) / 1000.0),
                "pid": pid,
                "tid": tid,
            }
        )

    def record_gpu_sample(self) -> Optional[dict[str, float]]:
        sample = sample_nvidia_smi()
        if sample is not None:
            self.events.emit("gpu_sample", sample)
            self.trace_events.append(
                {
                    "name": "gpu_util",
                    "ph": "C",
                    "ts": time.monotonic_ns() / 1000.0,
                    "args": sample,
                }
            )
        return sample

    def export(self, out_path: str | Path) -> Path:
        p = Path(out_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"traceEvents": self.trace_events}, indent=2) + "\n", encoding="utf-8")
        return p

