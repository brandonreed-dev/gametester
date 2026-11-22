"""Fit a persona from a recorded session (FR-7.6).

Input is what a real session gives us: where each tap was aimed, where it landed, and how long the gaps
between actions were. The fit is deliberately small — per-axis tap sigma from the residuals and a
log-normal reaction median from the interval median — because those are the two numbers the acceptance
criterion measures ("the fitted persona reproduces the source session's tap-accuracy distribution within
10 %").

A calibration that also invented Hick slopes or fatigue rates from a handful of taps would be fitting
noise; those stay at the base persona's values until a session is long enough to support them.
"""
from __future__ import annotations

import math
import statistics
from dataclasses import dataclass

from .model import Persona


class CalibrationError(ValueError):
    """The session is too small or malformed to fit."""


@dataclass(frozen=True)
class Calibration:
    persona: Persona
    samples: int
    residual_rms_px: float
    interval_median_ms: float | None

    def as_dict(self) -> dict:
        return {
            "samples": self.samples,
            "residual_rms_px": round(self.residual_rms_px, 3),
            "interval_median_ms": (
                round(self.interval_median_ms, 1) if self.interval_median_ms is not None else None
            ),
            "persona": self.persona.as_dict(),
        }


def fit_persona(
    taps: list[tuple[tuple[float, float], tuple[float, float]]],
    intervals_ms: list[float] | None = None,
    *,
    base: Persona | None = None,
    min_samples: int = 30,
) -> Calibration:
    if len(taps) < min_samples:
        raise CalibrationError(f"need at least {min_samples} taps, got {len(taps)}")

    squared = []
    for target, actual in taps:
        dx = float(actual[0]) - float(target[0])
        dy = float(actual[1]) - float(target[1])
        squared.append((dx * dx + dy * dy) / 2.0)
    sigma = math.sqrt(sum(squared) / len(squared))

    interval_median = None
    if intervals_ms:
        usable = [float(value) for value in intervals_ms if value > 0]
        if usable:
            interval_median = statistics.median(usable)

    persona = (base or Persona()).with_values(
        tap_sigma_px=sigma,
        reaction_median_ms=interval_median
        if interval_median is not None
        else (base or Persona()).reaction_median_ms,
    )
    return Calibration(
        persona=persona,
        samples=len(taps),
        residual_rms_px=sigma,
        interval_median_ms=interval_median,
    )
