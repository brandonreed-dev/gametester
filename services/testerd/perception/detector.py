"""Classical motion detection.

Why motion first: it needs no training data, runs in a few milliseconds, and is exactly what the
reflex tier needs to answer "did something appear, where, and how fast is it moving?". A learned
detector can be swapped in behind the same interface once the telemetry-labelled dataset exists.

The implementation deliberately avoids OpenCV and SciPy: background subtraction in numpy, then
connected components on a coarse cell grid (thousands of cells, not hundreds of thousands of
pixels). Blob centroids are refined from the pixel mask inside each bounding box.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np

from ..device.frames import Frame


@dataclass(frozen=True)
class Detection:
    x: float
    y: float
    width: float
    height: float
    area: int
    confidence: float = 1.0
    label: str = "motion"
    clipped: bool = False

    @property
    def center_x(self) -> float:
        return self.x + self.width / 2.0

    @property
    def center_y(self) -> float:
        return self.y + self.height / 2.0

    @property
    def radius(self) -> float:
        return max(2.0, max(self.width, self.height) / 2.0)


class MotionDetector:
    """Background-subtraction detector producing one detection per moving blob."""

    def __init__(
        self,
        cell_size: int = 8,
        difference_threshold: float = 14.0,
        min_cells: int = 2,
        background_alpha: float = 0.05,
        settle_after_frames: int = 30,
        max_blobs: int = 32,
    ) -> None:
        if cell_size < 2:
            raise ValueError("cell_size must be >= 2")
        if not 0.0 <= background_alpha <= 1.0:
            raise ValueError("background_alpha must be in [0, 1]")
        if settle_after_frames < 0:
            raise ValueError("settle_after_frames must be >= 0")

        self.cell_size = cell_size
        self.difference_threshold = difference_threshold
        self.min_cells = min_cells
        self.background_alpha = background_alpha
        self.settle_after_frames = settle_after_frames
        self.max_blobs = max_blobs
        self._background: np.ndarray | None = None
        self._coverage_frames: np.ndarray | None = None

    def reset(self) -> None:
        self._background = None
        self._coverage_frames = None

    def detect(self, frame: Frame) -> list[Detection]:
        gray = frame.gray().astype(np.float32)

        if self._background is None or self._background.shape != gray.shape:
            self._background = gray.copy()
            self._coverage_frames = np.zeros(gray.shape, dtype=np.int16)
            return []

        difference = np.abs(gray - self._background)
        mask = difference > self.difference_threshold

        # Three update regimes:
        #   * uncovered pixels               -> normal adaptation (the scene behind them is static)
        #   * covered, recently              -> no update at all (a moving object leaves no trail)
        #   * covered for settle_after_frames -> snap to the current frame (a genuinely static
        #                                        overlay, or an object present at startup, becomes
        #                                        background instead of being reported forever)
        # Without the middle regime, even a slow drift leaves a trail that spawns a second track and
        # biases every velocity estimate.
        self._coverage_frames[mask] += 1
        np.minimum(self._coverage_frames, 1000, out=self._coverage_frames)
        self._coverage_frames[~mask] = 0

        alpha = np.where(mask, 0.0, self.background_alpha)
        self._background += alpha * (gray - self._background)

        settled = mask & (self._coverage_frames > self.settle_after_frames)
        if settled.any():
            self._background[settled] = gray[settled]

        if not mask.any():
            return []

        return self._blobs(mask)

    # -- internals ---------------------------------------------------------------------

    def _blobs(self, mask: np.ndarray) -> list[Detection]:
        height, width = mask.shape
        cell = self.cell_size
        grid_h = (height + cell - 1) // cell
        grid_w = (width + cell - 1) // cell

        padded = np.zeros((grid_h * cell, grid_w * cell), dtype=np.float32)
        padded[:height, :width] = mask
        counts = padded.reshape(grid_h, cell, grid_w, cell).sum(axis=(1, 3))
        active = counts >= self.min_cells

        detections: list[Detection] = []
        seen = np.zeros_like(active, dtype=bool)
        for start_y in range(grid_h):
            for start_x in range(grid_w):
                if not active[start_y, start_x] or seen[start_y, start_x]:
                    continue

                cells = self._flood(active, seen, start_x, start_y)
                min_x = min(c[0] for c in cells) * cell
                min_y = min(c[1] for c in cells) * cell
                max_x = min(width, (max(c[0] for c in cells) + 1) * cell)
                max_y = min(height, (max(c[1] for c in cells) + 1) * cell)

                sub = mask[min_y:max_y, min_x:max_x]
                ys, xs = np.nonzero(sub)
                if len(xs) == 0:
                    continue

                area = int(len(xs))
                clipped = min_x <= 0 or min_y <= 0 or max_x >= width or max_y >= height
                detections.append(
                    Detection(
                        x=float(min_x + xs.min()),
                        y=float(min_y + ys.min()),
                        width=float(xs.max() - xs.min() + 1),
                        height=float(ys.max() - ys.min() + 1),
                        area=area,
                        confidence=min(1.0, area / 64.0),
                        clipped=clipped,
                    )
                )

        detections.sort(key=lambda d: d.area, reverse=True)
        return detections[: self.max_blobs]

    @staticmethod
    def _flood(active: np.ndarray, seen: np.ndarray, start_x: int, start_y: int) -> list[tuple[int, int]]:
        grid_h, grid_w = active.shape
        queue = deque([(start_x, start_y)])
        seen[start_y, start_x] = True
        cells: list[tuple[int, int]] = []

        while queue:
            x, y = queue.popleft()
            cells.append((x, y))
            for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if 0 <= nx < grid_w and 0 <= ny < grid_h and active[ny, nx] and not seen[ny, nx]:
                    seen[ny, nx] = True
                    queue.append((nx, ny))

        return cells
