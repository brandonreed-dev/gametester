"""Run data capture (FR-9.3 inputs): logs, metrics, state transitions, named frames.

The recorder is fed by the run loop (logcat collector, telemetry perf messages, state-graph
transitions, keyframe captures) and produces an immutable `RunData` snapshot for the checks and for
defect detection (`defects.intake`). Log lines keep their arrival time so a crash can be placed on the
run's timeline instead of at an unknown point in it.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


@dataclass
class RunData:
    log_lines: list[str] = field(default_factory=list)
    metrics: dict[str, list[float]] = field(default_factory=dict)
    state_timeline: list[tuple[float, str]] = field(default_factory=list)
    captures: dict[str, object] = field(default_factory=dict)
    goldens: dict[str, np.ndarray] = field(default_factory=dict)
    duration_ms: float = 0.0
    log_times_ms: list[float | None] = field(default_factory=list)


class RunRecorder:
    def __init__(self, max_log_lines: int = 5_000, max_metric_samples: int = 20_000) -> None:
        self.max_log_lines = max(1, int(max_log_lines))
        self.max_metric_samples = max(1, int(max_metric_samples))
        self._logs: list[str] = []
        self._log_times: list[float | None] = []
        self._metrics: dict[str, list[float]] = {}
        self._states: list[tuple[float, str]] = []
        self._captures: dict[str, object] = {}
        self._goldens: dict[str, np.ndarray] = {}
        self.dropped_logs = 0

    def log(self, line: str, t_ms: float | None = None) -> None:
        self._logs.append(str(line))
        self._log_times.append(float(t_ms) if t_ms is not None else None)
        if len(self._logs) > self.max_log_lines:
            self._logs.pop(0)
            self._log_times.pop(0)
            self.dropped_logs += 1

    def metric(self, name: str, value: float) -> None:
        series = self._metrics.setdefault(str(name), [])
        series.append(float(value))
        if len(series) > self.max_metric_samples:
            series.pop(0)

    def state(self, t_ms: float, label: str) -> None:
        """Record a transition. Repeated labels are not transitions."""
        if self._states and self._states[-1][1] == label:
            return
        self._states.append((float(t_ms), str(label)))

    def capture(self, name: str, frame) -> None:
        self._captures[str(name)] = frame

    def golden(self, name: str, pixels: np.ndarray) -> None:
        self._goldens[str(name)] = np.asarray(pixels)

    def to_data(self, duration_ms: float | None = None) -> RunData:
        if duration_ms is None:
            duration_ms = self._states[-1][0] if self._states else 0.0
        return RunData(
            log_lines=list(self._logs),
            metrics={name: list(values) for name, values in self._metrics.items()},
            state_timeline=list(self._states),
            captures=dict(self._captures),
            goldens=dict(self._goldens),
            duration_ms=float(duration_ms),
            log_times_ms=list(self._log_times),
        )
