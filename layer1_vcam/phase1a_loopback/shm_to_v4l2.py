"""Phase 1a Temporary Scaffold: SHM ring buffer -> pyvirtualcam bridge.

Reads BGRA frames from /dev/shm/mirrorcam_frames and forwards them to a
v4l2loopback device via pyvirtualcam until mirrorcam.ko replaces it in Phase 2.
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

from common.shm_ring import DEFAULT_SHM_PATH, ShmRingBuffer
from logger.client import EventClient


def run_bridge(
    shm_path: Path = DEFAULT_SHM_PATH,
    device: str = "/dev/video10",
    width: int = 1280,
    height: int = 720,
    fps: int = 30,
    max_frames: int = 0,
) -> int:
    try:
        import numpy as np
        import pyvirtualcam
    except ImportError as exc:
        raise RuntimeError("Phase 1a scaffold requires numpy and pyvirtualcam") from exc

    logger = EventClient(layer="L1", session_id="phase1a_scaffold")
    logger.emit(
        "device_registration",
        {"driver": "v4l2loopback_scaffold", "device": device, "width": width, "height": height, "fps": fps},
    )

    frames_sent = 0
    with ShmRingBuffer(shm_path, create=False) as ring:
        with pyvirtualcam.Camera(width=width, height=height, fps=fps, device=device) as cam:
            while max_frames == 0 or frames_sent < max_frames:
                item = ring.pop_frame()
                if item is None:
                    time.sleep(0.002)
                    continue
                meta, payload = item
                arr = np.frombuffer(payload, dtype=np.uint8).reshape((meta.height, meta.width, 4))
                # BGRA -> RGB
                rgb = arr[:, :, [2, 1, 0]]
                cam.send(rgb)
                cam.sleep_until_next_frame()
                frames_sent += 1
    return frames_sent


def main() -> int:
    parser = argparse.ArgumentParser(description="Phase 1a SHM to v4l2loopback bridge")
    parser.add_argument("--shm", default=str(DEFAULT_SHM_PATH))
    parser.add_argument("--device", default="/dev/video10")
    parser.add_argument("--width", type=int, default=1280)
    parser.add_argument("--height", type=int, default=720)
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--max-frames", type=int, default=0)
    args = parser.parse_args()
    run_bridge(Path(args.shm), args.device, args.width, args.height, args.fps, args.max_frames)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

