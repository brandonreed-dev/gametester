"""Latency model (FR-4.7): measured, timestamped, and stale-aware.

`L` is the number that decides where every predictive tap lands, so it is never a constant. A
measurement older than `max_age_ms` is not trusted: the model returns a **conservative** lead
(wider) and says so, so the caller can recalibrate. An unmeasured model returns the floor.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class LatencyEstimate:
    total_ms: float
    stale: bool
    source: str  # measured | conservative | unmeasured
    age_ms: float | None = None
    components: dict[str, float] = field(default_factory=dict)


class LatencyModel:
    def __init__(
        self,
        *,
        max_age_ms: float = 60_000.0,
        conservative_scale: float = 1.5,
        conservative_floor_ms: float = 25.0,
    ) -> None:
        if max_age_ms <= 0:
            raise ValueError("max_age_ms must be > 0")
        if conservative_scale < 1.0:
            raise ValueError("conservative_scale must be >= 1")
        self.max_age_ms = float(max_age_ms)
        self.conservative_scale = float(conservative_scale)
        self.conservative_floor_ms = float(conservative_floor_ms)
        self._total_ms: float | None = None
        self._measured_at_ms: float | None = None
        self._components: dict[str, float] = {}

    @property
    def measured(self) -> bool:
        return self._total_ms is not None

    def record(self, total_ms: float, now_ms: float, components: dict[str, float] | None = None) -> None:
        if total_ms < 0:
            raise ValueError("latency must be >= 0")
        self._total_ms = float(total_ms)
        self._measured_at_ms = float(now_ms)
        self._components = {str(k): float(v) for k, v in (components or {}).items()}

    def calibrate(self, probe, now_ms: float, components: dict[str, float] | None = None) -> LatencyEstimate:
        """Run a probe that returns milliseconds, record it, and return the fresh estimate."""
        self.record(float(probe()), now_ms, components)
        return self.estimate(now_ms)

    def estimate(self, now_ms: float) -> LatencyEstimate:
        if self._total_ms is None or self._measured_at_ms is None:
            return LatencyEstimate(self.conservative_floor_ms, True, "unmeasured", None, {})

        age_ms = max(0.0, now_ms - self._measured_at_ms)
        if age_ms > self.max_age_ms:
            # Over-lead rather than under-lead: a late tap is a miss, an early tap is a miss too,
            # but the target is usually still approachable when we aim ahead.
            conservative = self._total_ms * self.conservative_scale
            return LatencyEstimate(
                max(conservative, self._total_ms + 5.0),
                True,
                "conservative",
                age_ms,
                dict(self._components),
            )

        return LatencyEstimate(self._total_ms, False, "measured", age_ms, dict(self._components))
