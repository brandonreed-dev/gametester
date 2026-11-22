"""Personas as data (FR-7.1): the distributions that make a human run human.

A persona is a bag of numbers, not a code path. `optimal` is the same shape with the noise removed, so
`human` and `optimal` runs are produced by the same code and differ only in their data — which is what
FR-7.5 needs when it reports the two modes separately.

Every field has a declared unit and a plausible range; a persona that asks for a negative reaction
time is rejected at load time rather than producing impossible behaviour three hours into a soak.
"""
from __future__ import annotations

from dataclasses import dataclass, replace


class PersonaError(ValueError):
    """The persona is not usable; the message names the field."""


def _number(data: dict, key: str, *, default: float, low: float, high: float) -> float:
    value = data.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PersonaError(f"{key}: expected a number")
    if not low <= float(value) <= high:
        raise PersonaError(f"{key}: {value} outside [{low}, {high}]")
    return float(value)


@dataclass(frozen=True)
class Persona:
    name: str = "default"

    # FR-7.1 / FR-7.2 — reaction time
    reaction_median_ms: float = 380.0
    reaction_sigma: float = 0.35  # log-normal sigma around the median
    hick_ms_per_bit: float = 60.0  # additional reaction per bit of choice
    fatigue_per_minute: float = 0.02  # median drift per minute of play

    # FR-7.3 — motor model
    tap_sigma_px: float = 6.0  # per-axis standard deviation of the landing point
    hold_median_ms: float = 80.0
    hold_sigma: float = 0.3  # log-normal sigma on hold duration
    fitts_a_ms: float = 120.0
    fitts_b_ms: float = 90.0  # per bit of index of difficulty
    path_jitter_px: float = 4.0  # perpendicular control-point noise
    overshoot_px: float = 10.0  # mean overshoot on fast flicks

    # FR-7.4 — session behaviour
    pause_after_transition_ms: float = 600.0
    pause_sigma: float = 0.4
    idle_probability: float = 0.02
    idle_median_ms: float = 4000.0
    retry_probability: float = 0.15
    rage_quit_failures: int = 5
    exploration_bias: float = 0.3

    # FR-13.x — rhythm and sensor schemes
    timing_sigma_ms: float = 35.0  # timing noise on a scheduled note
    tilt_noise_deg: float = 0.6
    tilt_smoothing: float = 0.8  # EMA weight on the previous sample, 0 = instant

    # FR-7.7 — guardrails live in the scheduler, but the persona declares its ceiling
    apm_cap: float = 240.0
    min_interval_ms: float = 40.0

    @classmethod
    def from_dict(cls, data: dict) -> "Persona":
        if not isinstance(data, dict):
            raise PersonaError("persona must be a mapping")
        name = str(data.get("name") or "default")
        return cls(
            name=name,
            reaction_median_ms=_number(data, "reaction_median_ms", default=380.0, low=50.0, high=3000.0),
            reaction_sigma=_number(data, "reaction_sigma", default=0.35, low=0.0, high=1.5),
            hick_ms_per_bit=_number(data, "hick_ms_per_bit", default=60.0, low=0.0, high=400.0),
            fatigue_per_minute=_number(
                data, "fatigue_per_minute", default=0.02, low=0.0, high=1.0
            ),
            tap_sigma_px=_number(data, "tap_sigma_px", default=6.0, low=0.0, high=80.0),
            hold_median_ms=_number(data, "hold_median_ms", default=80.0, low=10.0, high=2000.0),
            hold_sigma=_number(data, "hold_sigma", default=0.3, low=0.0, high=1.5),
            fitts_a_ms=_number(data, "fitts_a_ms", default=120.0, low=0.0, high=1000.0),
            fitts_b_ms=_number(data, "fitts_b_ms", default=90.0, low=0.0, high=600.0),
            path_jitter_px=_number(data, "path_jitter_px", default=4.0, low=0.0, high=60.0),
            overshoot_px=_number(data, "overshoot_px", default=10.0, low=0.0, high=120.0),
            pause_after_transition_ms=_number(
                data, "pause_after_transition_ms", default=600.0, low=0.0, high=20000.0
            ),
            pause_sigma=_number(data, "pause_sigma", default=0.4, low=0.0, high=1.5),
            idle_probability=_number(data, "idle_probability", default=0.02, low=0.0, high=1.0),
            idle_median_ms=_number(data, "idle_median_ms", default=4000.0, low=100.0, high=120000.0),
            retry_probability=_number(data, "retry_probability", default=0.15, low=0.0, high=1.0),
            rage_quit_failures=int(_number(data, "rage_quit_failures", default=5, low=1, high=100)),
            exploration_bias=_number(data, "exploration_bias", default=0.3, low=0.0, high=1.0),
            timing_sigma_ms=_number(data, "timing_sigma_ms", default=35.0, low=0.0, high=300.0),
            tilt_noise_deg=_number(data, "tilt_noise_deg", default=0.6, low=0.0, high=20.0),
            tilt_smoothing=_number(data, "tilt_smoothing", default=0.8, low=0.0, high=0.98),
            apm_cap=_number(data, "apm_cap", default=240.0, low=1.0, high=2000.0),
            min_interval_ms=_number(data, "min_interval_ms", default=40.0, low=0.0, high=1000.0),
        )

    @classmethod
    def optimal(cls) -> "Persona":
        """Zero noise, zero pauses: coverage runs should not wait for a human."""
        return cls(
            name="optimal",
            reaction_median_ms=0.0,
            reaction_sigma=0.0,
            hick_ms_per_bit=0.0,
            tap_sigma_px=0.0,
            hold_median_ms=16.0,
            hold_sigma=0.0,
            fitts_a_ms=0.0,
            fitts_b_ms=0.0,
            path_jitter_px=0.0,
            overshoot_px=0.0,
            pause_after_transition_ms=0.0,
            pause_sigma=0.0,
            idle_probability=0.0,
            retry_probability=0.0,
            timing_sigma_ms=0.0,
            tilt_noise_deg=0.0,
            tilt_smoothing=0.0,
            apm_cap=2000.0,
            min_interval_ms=0.0,
        )

    def with_values(self, **changes) -> "Persona":
        return replace(self, **changes)

    def as_dict(self) -> dict:
        return {field: getattr(self, field) for field in self.__dataclass_fields__}
