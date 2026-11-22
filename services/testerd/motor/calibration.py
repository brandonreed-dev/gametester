"""Scheme calibration (FR-13.6).

A joystick's dead zone and response curve are properties of the *game*, not of the profile, so they
are measured: press the stick at known deflections, read the game's response from input echo (or from
player velocity), and fit the two parameters that map deflection to movement.

Model, fitted jointly so the knee is located without a fragile threshold:

    response(m) = 0                                            if m <= deadzone
                = ((m - deadzone) / (1 - deadzone)) ** gamma   otherwise

The dead zone is recovered by grid search on `deadzone`, with `gamma` solved in closed form for each
candidate (log-log least squares through the origin). Minimum hold is a bisection on "did it
register at all". Everything is counted against a simulated time budget: the probe is a callable, so
this runs against a device or a simulator with the same code.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from statistics import median
from typing import Protocol

from .schemes import StickConfig


class StickProbe(Protocol):
    def __call__(self, deflection: float, hold_ms: float) -> float: ...


@dataclass(frozen=True)
class StickCalibration:
    deadzone: float | None
    response_gamma: float | None
    min_hold_ms: float | None
    samples: int
    elapsed_ms: float
    curve_r2: float
    ok: bool
    reason: str = "ok"

    def to_stick_config(self, base: StickConfig) -> StickConfig:
        return replace(
            base,
            deadzone=self.deadzone if self.deadzone is not None else base.deadzone,
            response_gamma=(
                self.response_gamma if self.response_gamma is not None else base.response_gamma
            ),
            min_hold_ms=(
                self.min_hold_ms if self.min_hold_ms is not None else base.min_hold_ms
            ),
        )


class _BudgetExceeded(Exception):
    pass


def _linspace(start: float, stop: float, count: int) -> list[float]:
    if count < 2:
        return [float(start)]
    step = (stop - start) / (count - 1)
    return [start + step * index for index in range(count)]


class StickCalibrator:
    def __init__(
        self,
        probe: StickProbe,
        *,
        probe_cost_ms: float = 70.0,
        hold_ms: float = 70.0,
        budget_ms: float = 10_000.0,
        repeats: int = 2,
        deadzone_step: float = 0.002,
        max_deflection: float = 1.0,
        response_floor: float = 0.004,
        max_hold_ms: float = 160.0,
    ) -> None:
        self._probe = probe
        self.probe_cost_ms = float(probe_cost_ms)
        self.hold_ms = float(hold_ms)
        self.budget_ms = float(budget_ms)
        self.repeats = max(1, int(repeats))
        self.deadzone_step = float(deadzone_step)
        self.max_deflection = float(max_deflection)
        self.response_floor = float(response_floor)
        self.max_hold_ms = float(max_hold_ms)
        self.samples = 0
        self.elapsed_ms = 0.0
        # 0.05 steps up to 0.5 (the knee lives there), then two spread points.
        self.magnitudes = _linspace(0.0, 0.5, 11) + [0.7, 1.0]

    def _measure(self, deflection: float, hold_ms: float | None = None) -> float:
        duration = self.hold_ms if hold_ms is None else float(hold_ms)
        readings = []
        for _ in range(self.repeats):
            self.elapsed_ms += self.probe_cost_ms + duration
            if self.elapsed_ms > self.budget_ms:
                raise _BudgetExceeded()
            value = float(self._probe(deflection, duration))
            readings.append(min(1.0, max(0.0, value)))
            self.samples += 1
        return median(readings)

    def _fit(self, measurements: list[tuple[float, float]]) -> tuple[float, float, float] | None:
        best_sse = math.inf
        best: tuple[float, float] | None = None
        steps = int(round(0.5 / self.deadzone_step))

        for index in range(steps + 1):
            deadzone = index * self.deadzone_step
            pairs = []
            for magnitude, response in measurements:
                if magnitude <= deadzone + 1e-6 or response <= self.response_floor:
                    continue
                unit = (magnitude - deadzone) / (1.0 - deadzone)
                if unit <= 1e-4:
                    continue
                pairs.append((math.log(unit), math.log(response)))
            if len(pairs) < 3:
                continue

            sxx = sum(x * x for x, _ in pairs)
            sxy = sum(x * y for x, y in pairs)
            if sxx <= 1e-12:
                continue
            gamma = sxy / sxx
            if not 0.3 <= gamma <= 4.0:
                continue

            sse = 0.0
            for magnitude, response in measurements:
                predicted = (
                    0.0
                    if magnitude <= deadzone
                    else ((magnitude - deadzone) / (1.0 - deadzone)) ** gamma
                )
                sse += (predicted - response) ** 2

            if sse < best_sse:
                best_sse = sse
                best = (deadzone, gamma)

        if best is None:
            return None

        mean = sum(response for _, response in measurements) / len(measurements)
        sst = sum((response - mean) ** 2 for _, response in measurements)
        r2 = 1.0 - best_sse / sst if sst > 1e-12 else 1.0
        return best[0], best[1], max(0.0, min(1.0, r2))

    def _find_min_hold(self, full_response: float) -> float | None:
        """`full_response` was measured at `max_hold_ms`, which therefore registers."""
        threshold = max(0.01, full_response * 0.05)
        if self._measure(self.max_deflection, 0.0) > threshold:
            return 0.0
        low, high = 0.0, self.max_hold_ms
        for _ in range(7):
            middle = (low + high) / 2.0
            if self._measure(self.max_deflection, middle) > threshold:
                high = middle
            else:
                low = middle
        return (low + high) / 2.0

    def calibrate(self) -> StickCalibration:
        try:
            # Order matters: the curve cannot be measured with a press the game ignores.
            full = self._measure(self.max_deflection, self.max_hold_ms)
            if full <= self.response_floor:
                return StickCalibration(
                    None, None, None, self.samples, self.elapsed_ms, 0.0, False, "no_response"
                )

            min_hold = self._find_min_hold(full)
            scan_hold = max(self.hold_ms, (min_hold or 0.0) + 15.0)
            measurements = [
                (magnitude, self._measure(magnitude, scan_hold)) for magnitude in self.magnitudes
            ]
            fitted = self._fit(measurements)
            if fitted is None:
                return StickCalibration(
                    None, None, min_hold, self.samples, self.elapsed_ms, 0.0, False, "no_response"
                )
            deadzone, gamma, r2 = fitted

            ok = min_hold is not None and r2 >= 0.9
            reason = "ok" if ok else ("min_hold_not_found" if min_hold is None else "poor_fit")
            return StickCalibration(
                deadzone, gamma, min_hold, self.samples, self.elapsed_ms, r2, ok, reason
            )
        except _BudgetExceeded:
            return StickCalibration(
                None, None, None, self.samples, self.elapsed_ms, 0.0, False, "budget_exceeded"
            )


def simulated_stick_probe(
    deadzone: float = 0.18,
    gamma: float = 1.6,
    min_hold_ms: float = 45.0,
    *,
    noise: float = 0.0,
    seed: int = 0,
):
    """A ground-truth stick: used by tests and `testerd sim-calibrate`."""
    import random

    rng = random.Random(seed)

    def probe(deflection: float, hold_ms: float) -> float:
        if hold_ms + 1e-9 < min_hold_ms:
            return 0.0
        if deflection <= deadzone:
            return 0.0
        unit = (deflection - deadzone) / (1.0 - deadzone)
        response = unit**gamma
        if noise:
            response += rng.uniform(-noise, noise)
        return min(1.0, max(0.0, response))

    return probe
