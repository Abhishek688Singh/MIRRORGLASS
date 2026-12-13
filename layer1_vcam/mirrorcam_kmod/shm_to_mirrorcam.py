"""Userspace SHM -> mirrorcam.ko YUYV feeder (replaces Phase 1a v4l2loopback scaffold)."""

from __future__ import annotations

import argparse
import os
import time
from pathlib import Path

import numpy as np

from common.shm_ring import DEFAULT_SHM_PATH, ShmRingBuffer


def bgra_to_yuyv(bgra: np.ndarray) -> bytes:
    """Convert HxWx4 BGRA frame (BT.709) to packed YUYV 4:2:2 bytes."""
    h, w, _ = bgra.shape
    b = bgra[:, :, 0].astype(np.float32)
    g = bgra[:, :, 1].astype(np.float32)
    r = bgra[:, :, 2].astype(np.float32)

    y = np.clip(16.0 + 0.182586 * r + 0.614231 * g + 0.062007 * b, 16.0, 235.0).astype(np.uint8)
    r2 = 0.5 * (r[:, 0::2] + r[:, 1::2])
    g2 = 0.5 * (g[:, 0::2] + g[:, 1::2])
    b2 = 0.5 * (b[:, 0::2] + b[:, 1::2])
    u = np.clip(128.0 - 0.100644 * r2 - 0.338572 * g2 + 0.439216 * b2, 16.0, 240.0).astype(np.uint8)
    v = np.clip(128.0 + 0.439216 * r2 - 0.398942 * g2 - 0.040274 * b2, 16.0, 240.0).astype(np.uint8)

    yuyv = np.empty((h, w // 2, 4), dtype=np.uint8)
    yuyv[:, :, 0] = y[:, 0::2]
    yuyv[:, :, 1] = u
    yuyv[:, :, 2] = y[:, 1::2]
    yuyv[:, :, 3] = v
    return yuyv.tobytes()


def run_feeder(
    shm_path: Path = DEFAULT_SHM_PATH,
    device: str = "/dev/video10",
    max_frames: int = 0,
) -> int:
    frames_sent = 0
    fd = os.open(device, os.O_WRONLY)
    try:
        with ShmRingBuffer(shm_path, create=False) as ring:
            while max_frames == 0 or frames_sent < max_frames:
                item = ring.pop_frame()
                if item is None:
                    time.sleep(0.002)
                    continue
                meta, payload = item
                arr = np.frombuffer(payload, dtype=np.uint8).reshape((meta.height, meta.width, 4))
                yuyv = bgra_to_yuyv(arr)
                os.write(fd, yuyv)
                frames_sent += 1
    finally:
        os.close(fd)
    return frames_sent


def main() -> int:
    parser = argparse.ArgumentParser(description="SHM -> mirrorcam.ko YUYV feeder")
    parser.add_argument("--shm", default=str(DEFAULT_SHM_PATH))
    parser.add_argument("--device", default="/dev/video10")
    parser.add_argument("--max-frames", type=int, default=0)
    args = parser.parse_args()
    run_feeder(Path(args.shm), args.device, args.max_frames)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

