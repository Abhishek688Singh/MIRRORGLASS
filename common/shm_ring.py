"""Python wrapper for MIRRORGLASS SPSC Shared Memory Ring Buffer (D19).

Binary layout matches common/shm_ring.hpp:
- RingHeader (64 bytes): <IIIIIIQQQ16s
- SlotHeader (64 bytes): <QQIIIIII24s
- Slot data: MAX_FRAME_BYTES (1920 * 1080 * 4 = 8294400 bytes)
"""

from __future__ import annotations

import mmap
import os
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

SHM_MAGIC = 0x4D43414D  # 'MCAM'
SHM_VERSION = 1
DEFAULT_RING_CAPACITY = 8
MAX_FRAME_WIDTH = 1920
MAX_FRAME_HEIGHT = 1080
MAX_FRAME_CHANNELS = 4
MAX_FRAME_BYTES = MAX_FRAME_WIDTH * MAX_FRAME_HEIGHT * MAX_FRAME_CHANNELS

RING_HEADER_FMT = "<IIIIIIQQQ16s"
RING_HEADER_SIZE = struct.calcsize(RING_HEADER_FMT)  # 64
SLOT_HEADER_FMT = "<QQIIIIII24s"
SLOT_HEADER_SIZE = struct.calcsize(SLOT_HEADER_FMT)  # 64
SLOT_SIZE = SLOT_HEADER_SIZE + MAX_FRAME_BYTES

DEFAULT_SHM_PATH = Path("/dev/shm/mirrorcam_frames")


@dataclass(frozen=True)
class FrameMeta:
    seq: int
    pts_ns: int
    source: int
    width: int
    height: int
    stride: int
    payload_bytes: int
    flags: int = 0


class ShmRingBuffer:
    """SPSC ring buffer backed by /dev/shm file (ABI-compatible with C++ ShmRingBuffer)."""

    def __init__(
        self,
        shm_path: str | Path = DEFAULT_SHM_PATH,
        create: bool = False,
        capacity: int = DEFAULT_RING_CAPACITY,
        width: int = 1280,
        height: int = 720,
    ) -> None:
        if capacity <= 0 or (capacity & (capacity - 1)) != 0:
            raise ValueError("Ring capacity must be a power of 2")

        self.path = Path(shm_path)
        self.capacity = capacity
        if create:
            total_size = RING_HEADER_SIZE + capacity * SLOT_SIZE
            self._fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o660)
            os.ftruncate(self._fd, total_size)
        else:
            self._fd = os.open(self.path, os.O_RDWR)
            hdr_bytes = os.pread(self._fd, RING_HEADER_SIZE, 0)
            if len(hdr_bytes) < RING_HEADER_SIZE:
                os.close(self._fd)
                self._fd = -1
                raise ValueError("SHM file too small for RingHeader")
            magic, version, cap, *_ = struct.unpack(RING_HEADER_FMT, hdr_bytes)
            if magic != SHM_MAGIC or version != SHM_VERSION:
                os.close(self._fd)
                self._fd = -1
                raise ValueError(f"Invalid SHM magic/version: {hex(magic)} v{version}")
            self.capacity = cap
            total_size = RING_HEADER_SIZE + cap * SLOT_SIZE

        self._mm = mmap.mmap(self._fd, total_size, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)

        if create:
            hdr = struct.pack(
                RING_HEADER_FMT,
                SHM_MAGIC,
                SHM_VERSION,
                capacity,
                width,
                height,
                width * MAX_FRAME_CHANNELS,
                0,
                0,
                0,
                b"\x00" * 16,
            )
            self._mm[0:RING_HEADER_SIZE] = hdr

    def _read_header(self) -> tuple[int, ...]:
        return struct.unpack(RING_HEADER_FMT, self._mm[0:RING_HEADER_SIZE])

    @property
    def write_seq(self) -> int:
        return struct.unpack_from("<Q", self._mm, 24)[0]

    @write_seq.setter
    def write_seq(self, val: int) -> None:
        struct.pack_into("<Q", self._mm, 24, val)

    @property
    def read_seq(self) -> int:
        return struct.unpack_from("<Q", self._mm, 32)[0]

    @read_seq.setter
    def read_seq(self, val: int) -> None:
        struct.pack_into("<Q", self._mm, 32, val)

    @property
    def overrun_count(self) -> int:
        return struct.unpack_from("<Q", self._mm, 40)[0]

    @overrun_count.setter
    def overrun_count(self, val: int) -> None:
        struct.pack_into("<Q", self._mm, 40, val)

    def push_frame(
        self,
        data: bytes | bytearray | memoryview,
        width: int,
        height: int,
        stride: int,
        pts_ns: int,
        source: int = 0,
        flags: int = 0,
    ) -> bool:
        payload_bytes = stride * height
        if payload_bytes > MAX_FRAME_BYTES or len(data) < payload_bytes:
            return False

        w = self.write_seq
        r = self.read_seq
        if w - r >= self.capacity:
            self.overrun_count = self.overrun_count + 1
            self.read_seq = w - self.capacity + 1

        slot_idx = w & (self.capacity - 1)
        slot_offset = RING_HEADER_SIZE + slot_idx * SLOT_SIZE
        slot_hdr = struct.pack(
            SLOT_HEADER_FMT,
            w,
            pts_ns,
            source,
            width,
            height,
            stride,
            payload_bytes,
            flags,
            b"\x00" * 24,
        )
        self._mm[slot_offset : slot_offset + SLOT_HEADER_SIZE] = slot_hdr
        data_start = slot_offset + SLOT_HEADER_SIZE
        self._mm[data_start : data_start + payload_bytes] = data[:payload_bytes]
        self.write_seq = w + 1
        return True

    def pop_frame(self) -> Optional[tuple[FrameMeta, bytes]]:
        r = self.read_seq
        w = self.write_seq
        if r >= w:
            return None
        if w - r > self.capacity:
            r = w - self.capacity

        slot_idx = r & (self.capacity - 1)
        slot_offset = RING_HEADER_SIZE + slot_idx * SLOT_SIZE
        seq, pts_ns, source, width, height, stride, payload_bytes, flags, _ = struct.unpack(
            SLOT_HEADER_FMT, self._mm[slot_offset : slot_offset + SLOT_HEADER_SIZE]
        )
        data_start = slot_offset + SLOT_HEADER_SIZE
        payload = bytes(self._mm[data_start : data_start + payload_bytes])
        self.read_seq = r + 1
        return (
            FrameMeta(
                seq=seq,
                pts_ns=pts_ns,
                source=source,
                width=width,
                height=height,
                stride=stride,
                payload_bytes=payload_bytes,
                flags=flags,
            ),
            payload,
        )

    def close(self) -> None:
        if getattr(self, "_mm", None) is not None:
            self._mm.close()
            self._mm = None  # type: ignore[assignment]
        if getattr(self, "_fd", -1) >= 0:
            os.close(self._fd)
            self._fd = -1

    def __enter__(self) -> "ShmRingBuffer":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    @staticmethod
    def unlink(shm_path: str | Path = DEFAULT_SHM_PATH) -> None:
        p = Path(shm_path)
        if p.exists():
            p.unlink()

