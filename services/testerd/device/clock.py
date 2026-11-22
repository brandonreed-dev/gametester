"""Host↔guest clock alignment.

Two independent series are tracked because they use different guest clocks:

* **frame series** — `Image.timestampUs` is Unix-epoch microseconds, compared against the host's
  epoch clock at receive. Transport adds delay but never subtracts it, so the **minimum** observed
  offset over a window is the best estimate.
* **input series** — the game echoes `event.getEventTime()`, which is on the guest's *uptime* clock.
  Compared against the host send time, again with a min filter.

A p95 minus p05 spread is reported as the jitter/uncertainty of each estimate. A timing number
without an uncertainty is treated as a bug by the reporting layer.
"""
from __future__ import annotations

import threading
from collections import deque

import numpy as np


def _unwrap(series: deque[tuple[float, float]], window_s: float) -> None:
    if not series:
        return
    cutoff = series[-1][0] - window_s * 1000.0
    while series and series[0][0] < cutoff:
        series.popleft()


def _min_envelope_slope_ms_per_s(series: deque[tuple[float, float]]) -> float:
    """Slope of the lower envelope, in ms of offset per second.

    Transport jitter only ever increases the observed offset, so we bucket by second, take the
    minimum in each bucket, and fit a line to those minima. A naive fit over every sample would be
    biased upward by every slow frame.
    """
    if len(series) < 4:
        return 0.0
    buckets: dict[int, list[float]] = {}
    for host_ms, offset in series:
        buckets.setdefault(int(host_ms // 1000), []).append(offset)
    if len(buckets) < 2:
        return 0.0

    points = [(bucket * 1000.0, min(values)) for bucket, values in sorted(buckets.items())]
    # Centre the timestamps first. With epoch-scale values (~1.7e12) the normal-equation
    # denominator suffers catastrophic cancellation and collapses to zero.
    t0 = points[0][0]
    points = [(t - t0, o) for t, o in points]
    n = float(len(points))
    sx = sum(t for t, _ in points)
    sy = sum(o for _, o in points)
    sxx = sum(t * t for t, _ in points)
    sxy = sum(t * o for t, o in points)
    denom = n * sxx - sx * sx
    if denom == 0.0:
        return 0.0
    return (n * sxy - sx * sy) / denom * 1000.0


class ClockModel:
    """Thread-safe estimator of host↔guest offset and drift."""

    def __init__(self, window_s: float = 300.0, max_samples: int = 5000) -> None:
        self.window_s = window_s
        self._frame: deque[tuple[float, float]] = deque(maxlen=max_samples)
        self._input: deque[tuple[float, float]] = deque(maxlen=max_samples)
        self._lock = threading.Lock()

    # -- ingestion ---------------------------------------------------------------------
    def add_frame_sample(self, host_receive_epoch_ms: float, frame_epoch_ms: float) -> None:
        with self._lock:
            self._frame.append((host_receive_epoch_ms, host_receive_epoch_ms - frame_epoch_ms))
            _unwrap(self._frame, self.window_s)

    def add_input_sample(self, host_send_ms: float, guest_event_ms: float) -> None:
        with self._lock:
            self._input.append((host_send_ms, host_send_ms - guest_event_ms))
            _unwrap(self._input, self.window_s)

    # -- estimates ---------------------------------------------------------------------
    def _offset_and_spread(self, series: deque[tuple[float, float]]) -> tuple[float, float]:
        with self._lock:
            values = [offset for _, offset in series]
        if not values:
            return 0.0, 0.0
        arr = np.asarray(values, dtype=np.float64)
        return float(arr.min()), float(np.percentile(arr, 95) - np.percentile(arr, 5))

    def frame_offset_ms(self) -> float:
        """Best estimate of `host_epoch_ms - guest_epoch_ms`."""
        return self._offset_and_spread(self._frame)[0]

    def frame_uncertainty_ms(self) -> float:
        return self._offset_and_spread(self._frame)[1]

    def input_offset_ms(self) -> float:
        """Best estimate of `host_send_ms - guest_uptime_ms`."""
        return self._offset_and_spread(self._input)[0]

    def input_uncertainty_ms(self) -> float:
        return self._offset_and_spread(self._input)[1]

    def frame_drift_ms_per_s(self) -> float:
        with self._lock:
            return _min_envelope_slope_ms_per_s(self._frame)

    def input_drift_ms_per_s(self) -> float:
        with self._lock:
            return _min_envelope_slope_ms_per_s(self._input)

    # -- conversions -------------------------------------------------------------------
    def guest_frame_to_host_ms(self, guest_frame_ms: float) -> float:
        """Convert an `Image.timestampUs` value to the host epoch clock."""
        return guest_frame_ms + self.frame_offset_ms()

    def host_to_guest_frame_ms(self, host_epoch_ms: float) -> float:
        return host_epoch_ms - self.frame_offset_ms()

    def guest_event_to_host_ms(self, guest_event_ms: float) -> float:
        """Convert a guest uptime timestamp (input echo) to the host clock."""
        return guest_event_ms + self.input_offset_ms()

    def summary(self) -> dict[str, float]:
        return {
            "frame_offset_ms": round(self.frame_offset_ms(), 3),
            "frame_drift_ms_per_s": round(self.frame_drift_ms_per_s(), 6),
            "frame_uncertainty_ms": round(self.frame_uncertainty_ms(), 3),
            "frame_samples": float(len(self._frame)),
            "input_offset_ms": round(self.input_offset_ms(), 3),
            "input_drift_ms_per_s": round(self.input_drift_ms_per_s(), 6),
            "input_uncertainty_ms": round(self.input_uncertainty_ms(), 3),
            "input_samples": float(len(self._input)),
        }
