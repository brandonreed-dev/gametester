"""Safety gate (FR-4.6): forbidden regions, expectations, panic stop.

The scheduler already enforces the APM ceiling and the release guarantee. This gate answers the
other half: *may this action happen at all?*

* A **forbidden region** is a part of the screen where a tap is destructive — a purchase confirm, a
  delete button, an ad's close target. The run may only touch it with an **expectation**: a
  time-limited, single-use token that a goal deliberately issued. Intent has to be expressed;
  it cannot be inferred from a coordinate.
* A **panic stop** trips after `crash_limit` crashes inside a window and stops the run until the
  cooldown passes. Crashing into the same button repeatedly is how a fuzzer corrupts a save.

The gate is checked twice: when the action is scheduled and again when it executes. A panic that
happens between the two must still stop the tap.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass


@dataclass(frozen=True)
class ForbiddenRegion:
    x0: float
    y0: float
    x1: float
    y1: float
    label: str = "forbidden"

    def __post_init__(self) -> None:
        if self.x1 < self.x0 or self.y1 < self.y0:
            raise ValueError("ForbiddenRegion requires x0 <= x1 and y0 <= y1")

    def contains(self, x: float, y: float) -> bool:
        return self.x0 <= x <= self.x1 and self.y0 <= y <= self.y1


@dataclass(frozen=True)
class SafetyDecision:
    allowed: bool
    reason: str  # ok | expected | forbidden_region | panic | cooldown
    label: str | None = None


class SafetyGate:
    def __init__(
        self,
        regions: tuple[ForbiddenRegion, ...] = (),
        *,
        crash_limit: int = 3,
        crash_window_ms: float = 60_000.0,
        panic_cooldown_ms: float = 30_000.0,
    ) -> None:
        if crash_limit < 1:
            raise ValueError("crash_limit must be >= 1")
        self.regions = list(regions)
        self.crash_limit = int(crash_limit)
        self.crash_window_ms = float(crash_window_ms)
        self.panic_cooldown_ms = float(panic_cooldown_ms)
        self._expected: dict[str, float] = {}
        self._crashes: deque[float] = deque()
        self._tripped_at_ms: float | None = None
        self.stats = {"allowed": 0, "expected": 0, "rejected": 0, "panics": 0}

    # -- expectations -------------------------------------------------------------------
    def expect(self, label: str, now_ms: float, ttl_ms: float = 5_000.0) -> None:
        """Allow exactly one action inside the region with this label."""
        if not any(region.label == label for region in self.regions):
            raise KeyError(f"no forbidden region labelled {label!r}")
        self._expected[label] = now_ms + ttl_ms

    def expected_labels(self) -> list[str]:
        return list(self._expected)

    # -- panic --------------------------------------------------------------------------
    @property
    def tripped(self) -> bool:
        return self._tripped_at_ms is not None

    def is_stopped(self, now_ms: float) -> bool:
        """True while the panic stop is active; clears itself once the cooldown passes."""
        if self._tripped_at_ms is None:
            return False
        if now_ms - self._tripped_at_ms >= self.panic_cooldown_ms:
            self._tripped_at_ms = None
            return False
        return True

    def record_crash(self, now_ms: float) -> bool:
        """Returns True if this crash tripped the panic stop."""
        self._crashes.append(float(now_ms))
        while self._crashes and now_ms - self._crashes[0] > self.crash_window_ms:
            self._crashes.popleft()
        if len(self._crashes) >= self.crash_limit:
            self._crashes.clear()
            self._tripped_at_ms = float(now_ms)
            self.stats["panics"] += 1
            return True
        return False

    def clear_panic(self) -> None:
        self._tripped_at_ms = None
        self._crashes.clear()

    # -- decisions ----------------------------------------------------------------------
    def _evaluate(
        self, x: float, y: float, now_ms: float, tag: str, consume: bool
    ) -> SafetyDecision:
        if self.is_stopped(now_ms):
            if consume:
                self.stats["rejected"] += 1
            return SafetyDecision(False, "panic")

        for region in self.regions:
            if not region.contains(x, y):
                continue
            expiry = self._expected.get(region.label)
            if expiry is not None and expiry >= now_ms:
                if consume:
                    del self._expected[region.label]  # single use
                    self.stats["expected"] += 1
                return SafetyDecision(True, "expected", region.label)
            if consume:
                self.stats["rejected"] += 1
            return SafetyDecision(False, "forbidden_region", region.label)

        if consume:
            self.stats["allowed"] += 1
        return SafetyDecision(True, "ok")

    def check(self, x: float, y: float, now_ms: float, tag: str = "") -> SafetyDecision:
        """Authoritative check. Consumes an expectation if one covers this point."""
        return self._evaluate(x, y, now_ms, tag, consume=True)

    def peek(self, x: float, y: float, now_ms: float, tag: str = "") -> SafetyDecision:
        """Re-check at execution time without consuming the expectation the schedule used."""
        return self._evaluate(x, y, now_ms, tag, consume=False)

    def check_path(self, points, now_ms: float, tag: str = "") -> SafetyDecision:
        """A drag is only safe if its whole path is; check every sample."""
        for x, y in points:
            decision = self.check(x, y, now_ms, tag)
            if not decision.allowed:
                return decision
        return SafetyDecision(True, "ok")
