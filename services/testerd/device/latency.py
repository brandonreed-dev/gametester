"""Latency probes.

Two measurements, deliberately separated because they answer different questions:

* **gRPC RTT** — how long a unary call takes end to end. This is the floor for actuation.
* **Visual onset** — how long after sending a tap the screen actually changes. This is what the
  intercept solver needs, and it includes dispatch inside the guest and the next rendered frame.

Visual onset is measured against frame timestamps through the `ClockModel`, so it does not depend
on when the host happened to dequeue the frame.
"""
from __future__ import annotations

import statistics
import time
from dataclasses import dataclass, field

import numpy as np

from .capture import FrameStream
from .clock import ClockModel
from .frames import Frame, FrameRingBuffer
from .grpc_client import EmulatorClient
from .input import TouchInjector


@dataclass
class LatencyStats:
    samples_ms: list[float] = field(default_factory=list)

    def add(self, value_ms: float) -> None:
        self.samples_ms.append(float(value_ms))

    @property
    def count(self) -> int:
        return len(self.samples_ms)

    def percentile(self, q: float) -> float:
        if not self.samples_ms:
            return float("nan")
        return float(np.percentile(self.samples_ms, q))

    def summary(self) -> dict[str, float]:
        return {
            "count": float(self.count),
            "p50_ms": round(self.percentile(50), 2),
            "p95_ms": round(self.percentile(95), 2),
            "mean_ms": round(statistics.fmean(self.samples_ms), 2) if self.samples_ms else float("nan"),
            "min_ms": round(min(self.samples_ms), 2) if self.samples_ms else float("nan"),
            "max_ms": round(max(self.samples_ms), 2) if self.samples_ms else float("nan"),
        }


def grpc_rtt(client: EmulatorClient, samples: int = 20) -> LatencyStats:
    stats = LatencyStats()
    for _ in range(samples):
        started = time.perf_counter()
        client.status()
        stats.add((time.perf_counter() - started) * 1000.0)
    return stats


class VisualOnsetProbe:
    """Measures tap → visible change latency on a screen known to react to taps."""

    def __init__(
        self,
        client: EmulatorClient,
        buffer: FrameRingBuffer,
        clock: ClockModel,
        *,
        delta_threshold: float = 1.0,
        window_s: float = 2.0,
    ) -> None:
        self.client = client
        self.buffer = buffer
        self.clock = clock
        self.delta_threshold = delta_threshold
        self.window_s = window_s

    def measure(self, x: float, y: float, samples: int = 10, hold_ms: float = 50.0) -> LatencyStats:
        stats = LatencyStats()
        injector = TouchInjector(self.client)
        try:
            for _ in range(samples):
                baseline = self.buffer.wait_for_new(timeout=1.0)
                if baseline is None:
                    break
                onset = self._tap_and_find_onset(injector, baseline, x, y, hold_ms)
                if onset is not None:
                    stats.add(onset)
                time.sleep(0.15)
        finally:
            injector.release_all()
        return stats

    def _tap_and_find_onset(
        self,
        injector: TouchInjector,
        baseline: Frame,
        x: float,
        y: float,
        hold_ms: float,
    ) -> float | None:
        base_gray = baseline.gray().astype(np.float32)
        sent_epoch_ms = time.time() * 1000.0
        injector.tap(x, y, hold_ms=hold_ms)

        deadline = time.monotonic() + self.window_s
        last_index = baseline.index
        while time.monotonic() < deadline:
            frame = self.buffer.wait_for_new(last_index, timeout=0.2)
            if frame is None:
                continue
            last_index = frame.index
            if frame.shape != baseline.shape:
                continue
            delta = float(np.abs(frame.gray().astype(np.float32) - base_gray).mean())
            if delta >= self.delta_threshold:
                if frame.timestamp_us:
                    host_ms = self.clock.guest_frame_to_host_ms(frame.timestamp_ms)
                else:
                    host_ms = frame.received_epoch_ms
                return host_ms - sent_epoch_ms
        return None
