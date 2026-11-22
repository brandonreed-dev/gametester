"""Temporal pyramid buffer: hot, warm and cold views over recent time.

The classifier needs three different resolutions of the same recent history:

* **hot**  — every frame for the last second, for reflex and kinematics;
* **warm** — 5 fps for ten seconds, for contact sheets and "what just changed";
* **cold** — 1 fps thumbnails for two minutes, for planning and post-hoc analysis.

Memory is bounded by construction: hot holds references to frames the capture ring already owns,
and cold stores downscaled copies, never originals.
"""
from __future__ import annotations

from collections import deque

import numpy as np
from PIL import Image

from ..device.frames import Frame


def downscale(frame: Frame, width: int) -> Frame:
    if width <= 0 or width >= frame.width:
        return frame

    height = max(1, int(round(frame.height * width / float(frame.width))))
    image = Image.fromarray(frame.pixels)
    resized = np.asarray(image.resize((width, height), Image.BILINEAR))
    channels = resized.shape[2] if resized.ndim == 3 else 1
    return Frame(
        index=frame.index,
        seq=frame.seq,
        timestamp_us=frame.timestamp_us,
        width=width,
        height=height,
        channels=channels,
        pixels=resized,
        received_monotonic=frame.received_monotonic,
        received_epoch_ms=frame.received_epoch_ms,
    )


class TemporalPyramid:
    def __init__(
        self,
        hot_s: float = 1.0,
        warm_s: float = 10.0,
        cold_s: float = 120.0,
        warm_hz: float = 5.0,
        cold_hz: float = 1.0,
        cold_width: int = 160,
        max_hot: int = 360,
    ) -> None:
        self.hot_s = hot_s
        self.warm_s = warm_s
        self.cold_s = cold_s
        self.warm_interval_s = 1.0 / max(0.1, warm_hz)
        self.cold_interval_s = 1.0 / max(0.1, cold_hz)
        self.cold_width = cold_width

        self._hot: deque[Frame] = deque(maxlen=max_hot)
        self._warm: deque[Frame] = deque()
        self._cold: deque[Frame] = deque()
        self._last_warm_s: float | None = None
        self._last_cold_s: float | None = None

    # -- ingestion ---------------------------------------------------------------------

    def add(self, frame: Frame, now_s: float | None = None) -> None:
        now = frame.received_monotonic if now_s is None else now_s
        self._hot.append(frame)
        self._prune_hot(now)

    def _prune_hot(self, now_s: float) -> None:
        while self._hot and now_s - self._hot[0].received_monotonic > self.hot_s:
            frame = self._hot.popleft()
            if self._last_warm_s is None or now_s - self._last_warm_s >= self.warm_interval_s:
                self._warm.append(frame)
                self._last_warm_s = now_s
                self._prune_warm(now_s)

    def _prune_warm(self, now_s: float) -> None:
        while self._warm and now_s - self._warm[0].received_monotonic > self.warm_s:
            frame = self._warm.popleft()
            if self._last_cold_s is None or now_s - self._last_cold_s >= self.cold_interval_s:
                self._cold.append(downscale(frame, self.cold_width))
                self._last_cold_s = now_s
                self._prune_cold(now_s)

    def _prune_cold(self, now_s: float) -> None:
        while self._cold and now_s - self._cold[0].received_monotonic > self.cold_s:
            self._cold.popleft()

    # -- queries -----------------------------------------------------------------------

    def hot(self) -> list[Frame]:
        return list(self._hot)

    def warm(self) -> list[Frame]:
        return list(self._warm)

    def cold(self) -> list[Frame]:
        return list(self._cold)

    def recent(self, seconds: float) -> list[Frame]:
        """Frames from every tier within the window, deduplicated by index and time-ordered."""
        if not self._hot:
            return []
        now = self._hot[-1].received_monotonic
        cutoff = now - seconds
        merged: dict[int, Frame] = {}
        for frame in list(self._hot) + list(self._warm) + list(self._cold):
            if frame.received_monotonic >= cutoff:
                merged.setdefault(frame.index, frame)
        return [merged[key] for key in sorted(merged)]

    def clear(self) -> None:
        self._hot.clear()
        self._warm.clear()
        self._cold.clear()
        self._last_warm_s = None
        self._last_cold_s = None

    def stats(self) -> dict[str, int]:
        return {"hot": len(self._hot), "warm": len(self._warm), "cold": len(self._cold)}
