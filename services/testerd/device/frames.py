"""Frame representation and the capture ring buffer.

The emulator delivers pixels "from left to right and bottom up", so every frame is flipped
vertically once, at ingest. Nothing downstream should have to think about it again.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Frame:
    """One captured frame, already flipped to top-down orientation."""

    index: int
    seq: int
    timestamp_us: int
    width: int
    height: int
    channels: int
    pixels: np.ndarray
    received_monotonic: float
    received_epoch_ms: float = 0.0

    @property
    def timestamp_ms(self) -> float:
        """Emulator frame timestamp in milliseconds (Unix epoch, from `Image.timestampUs`)."""
        return self.timestamp_us / 1000.0

    @property
    def shape(self) -> tuple[int, int, int]:
        return (self.height, self.width, self.channels)

    def gray(self) -> np.ndarray:
        """Return an 8-bit luminance view for cheap comparisons and blank-frame checks."""
        if self.channels == 1:
            return self.pixels
        rgb = self.pixels[..., :3].astype(np.float32)
        return (0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]).astype(np.uint8)


def pixels_from_raw(
    raw: bytes,
    width: int,
    height: int,
    channels: int,
    *,
    flip: bool = True,
) -> np.ndarray:
    """Convert a raw RGBA/RGB buffer into an `(h, w, c)` uint8 array.

    The emulator documents its pixel order as bottom-up, so `flip=True` is the default.
    """
    if width <= 0 or height <= 0:
        raise ValueError(f"invalid frame size {width}x{height}")
    if channels not in (3, 4):
        raise ValueError(f"unsupported channel count {channels}")

    expected = width * height * channels
    if len(raw) != expected:
        raise ValueError(
            f"raw buffer is {len(raw)} bytes, expected {expected} for "
            f"{width}x{height}x{channels}"
        )

    arr = np.frombuffer(raw, dtype=np.uint8).reshape(height, width, channels)
    if flip:
        arr = arr[::-1]
    return np.ascontiguousarray(arr)


@dataclass
class BufferStats:
    received: int = 0
    overwritten: int = 0
    seq_gaps: int = 0
    seq_missing: int = 0
    empty_frames: int = 0
    decode_errors: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "received": self.received,
            "overwritten": self.overwritten,
            "seq_gaps": self.seq_gaps,
            "seq_missing": self.seq_missing,
            "empty_frames": self.empty_frames,
            "decode_errors": self.decode_errors,
        }


class FrameRingBuffer:
    """Bounded, thread-safe frame store with a sequence-gap counter.

    Single writer (capture thread), many readers. A condition variable lets consumers wait
    for the next frame instead of polling.
    """

    def __init__(self, capacity: int = 240) -> None:
        if capacity <= 0:
            raise ValueError("capacity must be positive")
        self.capacity = capacity
        self._frames: deque[Frame] = deque(maxlen=capacity)
        self._cond = threading.Condition(threading.Lock())
        self._next_index = 0
        self._last_seq: int | None = None
        self.stats = BufferStats()

    def push(
        self,
        *,
        seq: int,
        timestamp_us: int,
        width: int,
        height: int,
        channels: int,
        pixels: np.ndarray,
        received_monotonic: float | None = None,
        received_epoch_ms: float | None = None,
    ) -> Frame:
        if received_monotonic is None:
            received_monotonic = time.monotonic()
        if received_epoch_ms is None:
            received_epoch_ms = time.time() * 1000.0

        with self._cond:
            if self._last_seq is not None and seq > self._last_seq + 1:
                self.stats.seq_gaps += 1
                self.stats.seq_missing += seq - self._last_seq - 1
            self._last_seq = seq

            if len(self._frames) == self.capacity:
                self.stats.overwritten += 1

            frame = Frame(
                index=self._next_index,
                seq=seq,
                timestamp_us=timestamp_us,
                width=width,
                height=height,
                channels=channels,
                pixels=pixels,
                received_monotonic=received_monotonic,
                received_epoch_ms=received_epoch_ms,
            )
            self._next_index += 1
            self.stats.received += 1
            self._frames.append(frame)
            self._cond.notify_all()
            return frame

    def get(self, index: int) -> Frame | None:
        """Return the buffered frame with this index, if it is still in the window."""
        with self._cond:
            for frame in self._frames:
                if frame.index == index:
                    return frame
        return None

    def frames(self) -> tuple[Frame, ...]:
        """A snapshot of the buffer, oldest first."""
        with self._cond:
            return tuple(self._frames)

    def latest(self) -> Frame | None:
        with self._cond:
            return self._frames[-1] if self._frames else None

    def wait_for_new(self, after_index: int | None = None, timeout: float = 1.0) -> Frame | None:
        """Block until a frame newer than `after_index` exists (or timeout)."""
        deadline = time.monotonic() + timeout
        with self._cond:
            while True:
                if self._frames:
                    newest = self._frames[-1]
                    if after_index is None or newest.index > after_index:
                        return newest
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self._cond.wait(remaining)

    def snapshot(self, count: int | None = None) -> list[Frame]:
        with self._cond:
            if count is None:
                return list(self._frames)
            return list(self._frames)[-count:]

    def __len__(self) -> int:
        with self._cond:
            return len(self._frames)
