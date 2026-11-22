"""Recency-first onset walk (FR-4.3).

Walking backwards from the newest frame, the first frame pair whose difference exceeds a threshold is
the most recent event. Everything older is a different situation and must not bias the motion fit —
which is why this exists next to the tracker: a target that reversed direction 3 frames ago should be
fitted from 3 frames, not 30.

The comparison is a 32×32 block-mean difference over a 2× strided luminance sample: ~0.27 ms for a
480×270 frame, so a 12-frame walk stays inside the reflex budget. A single strongly changed cell is
enough: events are local.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

import numpy as np

GRID = 32
STRIDE = 2
_LUMA = np.array([0.299, 0.587, 0.114], dtype=np.float32)


@dataclass(frozen=True)
class OnsetResult:
    found: bool
    index: int | None  # newest-first index of the first frame that shows the change
    t_ms: float | None
    compared: int
    elapsed_ms: float
    reason: str  # found | no_change | budget_exhausted | too_few_frames

    @property
    def deferred(self) -> bool:
        return not self.found


def _cells(frame, grid: int = GRID) -> np.ndarray:
    pixels = frame.pixels
    if pixels.ndim == 3 and pixels.shape[2] >= 3:
        sampled = pixels[STRIDE::STRIDE, STRIDE::STRIDE, :3].astype(np.float32)
        gray = sampled @ _LUMA
    elif pixels.ndim == 3:
        gray = pixels[STRIDE::STRIDE, STRIDE::STRIDE, 0].astype(np.float32)
    else:
        gray = pixels[::STRIDE, ::STRIDE].astype(np.float32)

    height = gray.shape[0] // grid * grid
    width = gray.shape[1] // grid * grid
    if height == 0 or width == 0:
        raise ValueError("frame is smaller than the comparison grid")
    block = gray[:height, :width]
    return block.reshape(grid, height // grid, grid, width // grid).mean(axis=(1, 3))


def _difference(a: np.ndarray, b: np.ndarray) -> float:
    if a.shape != b.shape:
        raise ValueError("frames must share dimensions")
    return float(np.abs(a - b).max())


class RecencyWalker:
    def __init__(
        self,
        *,
        threshold: float = 20.0,
        max_frames: int = 12,
        max_budget_ms: float = 8.0,
        grid: int = GRID,
        clock=time.perf_counter,
    ) -> None:
        if threshold <= 0:
            raise ValueError("threshold must be > 0")
        self.threshold = float(threshold)
        self.max_frames = max(2, int(max_frames))
        self.max_budget_ms = float(max_budget_ms)
        self.grid = int(grid)
        self._clock = clock

    def find_onset(self, frames) -> OnsetResult:
        """`frames` may arrive in any order; the newest is chosen by `timestamp_ms`."""
        ordered = sorted(frames, key=lambda frame: frame.timestamp_ms, reverse=True)[: self.max_frames]
        if len(ordered) < 2:
            return OnsetResult(False, None, None, 0, 0.0, "too_few_frames")

        start = self._clock()
        newest_cells = _cells(ordered[0], self.grid)
        previous = newest_cells
        compared = 0

        for offset in range(1, len(ordered)):
            elapsed_ms = (self._clock() - start) * 1000.0
            if elapsed_ms > self.max_budget_ms:
                return OnsetResult(False, None, None, compared, elapsed_ms, "budget_exhausted")

            current = _cells(ordered[offset], self.grid)
            difference = _difference(current, previous)
            compared += 1
            if difference >= self.threshold:
                elapsed_ms = (self._clock() - start) * 1000.0
                # `previous` is the newer frame: it is the first to show the change.
                onset_index = offset - 1
                return OnsetResult(
                    True,
                    onset_index,
                    ordered[onset_index].timestamp_ms,
                    compared,
                    elapsed_ms,
                    "found",
                )
            previous = current

        elapsed_ms = (self._clock() - start) * 1000.0
        return OnsetResult(False, None, None, compared, elapsed_ms, "no_change")
