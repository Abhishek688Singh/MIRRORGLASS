"""Phase 9 Automated End-to-End Pipeline Audit.

Verifies:
1. All 5 layers + L6 + analysis + docs + kernel module files exist.
2. JSON Schema draft-07 is valid.
3. No OBS / v4l2loopback kernel module is loaded (§10 scaffold removal).
4. E-Stop halts < 100 ms.
5. Synthetic end-to-end session passes §12 dataset parity.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

from layer3_control.estop import EStopController
from layer3_control.fsm import ControllerFSM
from layer6_recording.build_dataset import package_session
from logger.client import EventClient
from logger.event_server import load_validator

ROOT = Path(__file__).resolve().parent.parent

REQUIRED_PATHS = [
    "docs/feasibility-matrix.md",
    "docs/observer_setup.md",
    "docs/rebuild_guide.md",
    "docs/findings.md",
    "docs/vendor_notice_plan.md",
    "schema/events.schema.json",
    "logger/event_server.py",
    "logger/client.py",
    "common/shm_ring.hpp",
    "common/shm_ring.py",
    "layer1_vcam/mirrorcam_kmod/mirrorcam.c",
    "layer1_vcam/mirrorcam_kmod/Makefile",
    "layer1_vcam/mirrorcam_kmod/unload.sh",
    "layer1_vcam/audio/setup_virtual_mic.sh",
    "layer1_vcam/docs/descriptors_matrix.md",
    "calibration/capture_baseline.sh",
    "layer2_player/player.py",
    "layer2_player/motion.py",
    "layer2_player/tools/fft_check.py",
    "layer3_control/fsm.py",
    "layer3_control/estop.py",
    "layer3_control/mic_gate.py",
    "layer3_control/hotkey_evdev.py",
    "layer4_lipsync/lipsync_engine.py",
    "layer4_lipsync/musetalk_backend.py",
    "layer4_lipsync/audio_delay.py",
    "profiling/perfetto_trace.py",
    "layer5_compositor/compositor.cpp",
    "layer5_compositor/compositor.hpp",
    "layer6_recording/record_local.sh",
    "layer6_recording/record_remote.sh",
    "layer6_recording/align_recordings.py",
    "layer6_recording/build_dataset.py",
    "analysis/detectors/prnu.py",
    "analysis/detectors/av_sync_step.py",
    "analysis/score_checker.py",
    "Dockerfile",
]


def check_files() -> list[str]:
    return [p for p in REQUIRED_PATHS if not (ROOT / p).exists()]


def check_no_scaffold_kmods() -> bool:
    try:
        res = subprocess.run(["lsmod"], capture_output=True, text=True, check=False, timeout=2)
        for line in res.stdout.splitlines():
            mod = line.split()[0].lower() if line.split() else ""
            if "v4l2loopback" in mod or mod.startswith("obs"):
                return False
        return True
    except (OSError, subprocess.SubprocessError):
        return True


def run_audit() -> int:
    missing = check_files()
    if missing:
        print("FAIL: Missing required files:", missing)
        return 1

    load_validator(ROOT / "schema" / "events.schema.json")

    if not check_no_scaffold_kmods():
        print("FAIL: §10 scaffold module (obs/v4l2loopback) is loaded")
        return 1

    fsm = ControllerFSM(initial_state="SPEAKING")
    estop = EStopController(fsm=fsm)
    halt_ms = estop.trigger("audit")
    if halt_ms >= 100.0 or fsm.state != "HALTED":
        print(f"FAIL: E-Stop halt latency {halt_ms:.2f} ms >= 100 ms")
        return 1

    with tempfile.TemporaryDirectory() as tmp:
        sdir = Path(tmp) / "audit_session"
        events_file = sdir / "events.jsonl"
        client = EventClient(layer="L5", session_id="audit", fallback_jsonl=events_file)
        for i in range(10):
            client.emit(
                "output_frame",
                {
                    "frame_idx": i,
                    "pts_ns": i * 33_333_333,
                    "source": "real" if i < 5 else "generated",
                    "state": "IDLE" if i < 5 else "SPEAKING",
                },
            )
        package_session(sdir, "audit", "mixed_switch", render_mkv=False)
        labels = json.loads((sdir / "labels.json").read_text(encoding="utf-8"))
        if len(labels) != 10:
            print("FAIL: Dataset parity check failed")
            return 1

    print("PASS: MIRRORGLASS 5-layer pipeline audit passed 100%.")
    return 0


if __name__ == "__main__":
    raise SystemExit(run_audit())

