"""Phase 8 Commercial Baseline Check Logger (Zoom, Meet, Teams, Respondus)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from common.paths import get_data_dir
from logger.client import EventClient


def log_baseline(platform: str, descriptor: str, passed: bool, notes: str = "") -> Path:
    out_path = get_data_dir(ROOT) / "sessions" / "baselines.jsonl"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    client = EventClient(layer="L6", session_id="baseline_checks", fallback_jsonl=out_path)
    client.emit(
        "baseline_result",
        {
            "platform": platform,
            "descriptor": descriptor,
            "passed": passed,
            "notes": notes,
        },
    )
    client.close()
    return out_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Log a Phase 8 commercial baseline check")
    parser.add_argument("--platform", required=True, choices=["zoom", "meet", "teams", "respondus"])
    parser.add_argument("--descriptor", required=True, choices=["variant_a_fresh", "variant_b_copied"])
    parser.add_argument("--passed", action="store_true")
    parser.add_argument("--notes", default="")
    args = parser.parse_args()
    out = log_baseline(args.platform, args.descriptor, args.passed, args.notes)
    print(f"Logged baseline_result -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

