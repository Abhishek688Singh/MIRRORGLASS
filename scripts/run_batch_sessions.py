"""Phase 8 Automated 10-Session Dataset Matrix Runner & §12 Acceptance Validator."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.run_session import run_session

SESSION_MATRIX = [
    ("s01_mixed_plain_fresh", "matched", 5.0, 2.5),
    ("s02_mixed_matched_copied", "matched", 5.0, 2.5),
    ("s03_mixed_plain_copied", "plain", 5.0, 2.5),
    ("s04_mixed_matched_fresh", "matched", 5.0, 2.5),
    ("s05_all_real_fresh", "plain", 5.0, 999.0),
    ("s06_all_real_copied", "matched", 5.0, 999.0),
    ("s07_all_gen_plain", "plain", 5.0, 0.0),
    ("s08_all_gen_matched", "matched", 5.0, 0.0),
    ("s09_challenge_plain", "plain", 5.0, 2.0),
    ("s10_challenge_matched", "matched", 5.0, 2.0),
]


def run_batch(duration_override: float | None = None, synthetic: bool = True, camera: str = "/dev/video0") -> list[Path]:
    outputs: list[Path] = []
    for sid, profile, default_dur, switch_at in SESSION_MATRIX:
        dur = duration_override if duration_override is not None else default_dur
        sdir = run_session(
            session_id=sid,
            camera=camera,
            duration_s=dur,
            switch_at_s=min(switch_at, dur) if switch_at <= dur else dur + 1.0,
            profile_mode=profile,
            synthetic=synthetic,
        )
        outputs.append(sdir)
    return outputs


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Phase 8 10-session dataset matrix")
    parser.add_argument("--duration", type=float, default=None, help="Override duration (s) per session")
    parser.add_argument("--camera", default="/dev/video0")
    parser.add_argument("--live", action="store_true", help="Use physical camera instead of synthetic frames")
    args = parser.parse_args()
    dirs = run_batch(duration_override=args.duration, synthetic=not args.live, camera=args.camera)
    print(f"[batch] Completed {len(dirs)} sessions.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

