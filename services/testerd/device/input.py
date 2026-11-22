"""Touch injection with a release guarantee.

The emulator registers a touch identifier until it receives `pressure = 0` for it, and
`Touch.expiration` is a 120 s slot lifetime rather than a schedule. A leaked identifier looks
like a finger stuck on the screen forever, so every path here releases what it pressed —
including exceptions and context-manager exit.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

import numpy as np

PRESSURE_DOWN = 1024
PRESSURE_UP = 0
MAX_POINTERS = 10
DEFAULT_STEPS_HZ = 60


@dataclass(frozen=True)
class TouchPoint:
    identifier: int
    x: float
    y: float
    pressure: int = PRESSURE_DOWN
    major: int = 5
    minor: int = 5


class TouchTransport(Protocol):
    def send_touches(self, points: Sequence[TouchPoint], display: int = 0) -> None: ...


def resample_path(path: Sequence[tuple[float, float]], count: int) -> list[tuple[float, float]]:
    """Resample a polyline to `count` points evenly spaced by arc length."""
    if count < 2:
        raise ValueError("count must be >= 2")
    points = np.asarray(path, dtype=np.float64)
    if points.ndim != 2 or points.shape[1] != 2 or len(points) == 0:
        raise ValueError("path must be a non-empty sequence of (x, y)")

    if len(points) == 1:
        return [(float(points[0, 0]), float(points[0, 1]))] * count

    segment_lengths = np.linalg.norm(np.diff(points, axis=0), axis=1)
    cumulative = np.concatenate(([0.0], np.cumsum(segment_lengths)))
    total = float(cumulative[-1])
    if total <= 0.0:
        return [(float(points[0, 0]), float(points[0, 1]))] * count

    targets = np.linspace(0.0, total, count)
    xs = np.interp(targets, cumulative, points[:, 0])
    ys = np.interp(targets, cumulative, points[:, 1])
    return [(float(x), float(y)) for x, y in zip(xs, ys)]


class TouchInjector:
    """Allocates pointer ids, sends gestures, and never leaves a pointer down."""

    def __init__(
        self,
        transport: TouchTransport,
        *,
        max_apm: int = 300,
        pressure_down: int = PRESSURE_DOWN,
        sleep=time.sleep,
        monotonic=time.monotonic,
    ) -> None:
        self._transport = transport
        self._max_apm = max(1, int(max_apm))
        self._pressure_down = int(pressure_down)
        self._sleep = sleep
        self._monotonic = monotonic
        self._active: dict[int, TouchPoint] = {}
        self._lock = threading.Lock()
        self._recent_taps: deque[float] = deque(maxlen=max(8, self._max_apm))

    # -- pointer bookkeeping -----------------------------------------------------------
    def _allocate(self) -> int:
        with self._lock:
            for pointer_id in range(MAX_POINTERS):
                if pointer_id not in self._active:
                    return pointer_id
        raise RuntimeError("all touch pointers are in use")

    @property
    def active_pointers(self) -> dict[int, TouchPoint]:
        with self._lock:
            return dict(self._active)

    def _press(self, point: TouchPoint) -> None:
        with self._lock:
            if point.identifier in self._active:
                raise RuntimeError(f"pointer {point.identifier} is already pressed")
            self._active[point.identifier] = point
        self._transport.send_touches([point])

    def _release(self, pointer_id: int) -> None:
        with self._lock:
            point = self._active.pop(pointer_id, None)
        if point is None:
            return
        self._transport.send_touches(
            [TouchPoint(pointer_id, point.x, point.y, PRESSURE_UP, point.major, point.minor)]
        )

    # -- rate limiting ------------------------------------------------------------------
    def _observe_tap(self) -> None:
        now = self._monotonic()
        self._recent_taps.append(now)
        window_start = now - 60.0
        while self._recent_taps and self._recent_taps[0] < window_start:
            self._recent_taps.popleft()
        if len(self._recent_taps) <= self._max_apm:
            return
        wait_s = self._recent_taps[0] + 60.0 - now
        if wait_s > 0:
            self._sleep(wait_s)

    # -- gestures ----------------------------------------------------------------------
    def tap(self, x: float, y: float, hold_ms: float = 60.0, pointer_id: int | None = None) -> None:
        """Press, hold for `hold_ms`, release. Always releases, even if the send throws."""
        if hold_ms < 0:
            raise ValueError("hold_ms must be >= 0")
        self._observe_tap()

        pid = self._allocate() if pointer_id is None else int(pointer_id)
        try:
            self._press(TouchPoint(pid, x, y, self._pressure_down))
            if hold_ms:
                self._sleep(hold_ms / 1000.0)
        finally:
            self._release(pid)

    def press(self, x: float, y: float, pointer_id: int | None = None) -> int:
        """Press and hold until `release` is called. Returns the pointer id."""
        pid = self._allocate() if pointer_id is None else int(pointer_id)
        self._press(TouchPoint(pid, x, y, self._pressure_down))
        return pid

    def move(self, pointer_id: int, x: float, y: float) -> None:
        with self._lock:
            point = self._active.get(pointer_id)
        if point is None:
            raise RuntimeError(f"pointer {pointer_id} is not pressed")
        updated = TouchPoint(pointer_id, x, y, point.pressure, point.major, point.minor)
        with self._lock:
            self._active[pointer_id] = updated
        self._transport.send_touches([updated])

    def release(self, pointer_id: int) -> None:
        self._release(pointer_id)

    def release_all(self) -> None:
        with self._lock:
            pointer_ids = list(self._active)
        for pointer_id in pointer_ids:
            self._release(pointer_id)

    def swipe(
        self,
        path: Sequence[tuple[float, float]],
        duration_ms: float = 300.0,
        *,
        pointer_id: int | None = None,
        steps_hz: int = DEFAULT_STEPS_HZ,
    ) -> None:
        """Drag along `path` over `duration_ms`, sampled at `steps_hz`."""
        if duration_ms <= 0:
            raise ValueError("duration_ms must be > 0")
        if len(path) < 2:
            raise ValueError("swipe needs at least two points")

        steps = max(2, int(duration_ms / 1000.0 * steps_hz))
        samples = resample_path(path, steps)

        pid = self._allocate() if pointer_id is None else int(pointer_id)
        interval = duration_ms / 1000.0 / (steps - 1)

        try:
            self._press(TouchPoint(pid, samples[0][0], samples[0][1], self._pressure_down))
            for x, y in samples[1:]:
                self._sleep(interval)
                self.move(pid, x, y)
        finally:
            self._release(pid)

    # -- teardown ----------------------------------------------------------------------
    def close(self) -> None:
        self.release_all()

    def __enter__(self) -> "TouchInjector":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
