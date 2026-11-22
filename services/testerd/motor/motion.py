"""Motion models and track history.

The reflex tier needs to answer two questions from a handful of noisy positions: *where will this
be in ~50 ms* and *how fast is it moving*. Two models cover almost every game target:

* constant velocity — WLS over a short window, exact for projectiles and runners;
* periodic — a per-axis sinusoid, exact for orbiting/oscillating targets.

The fitter chooses between them by residual, so the caller does not have to know the genre.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Sample:
    t_ms: float
    x: float
    y: float


@dataclass(frozen=True)
class ConstantVelocityModel:
    t0_ms: float
    x0: float
    y0: float
    vx: float
    vy: float

    def position_at(self, t_ms: float) -> tuple[float, float]:
        dt = (t_ms - self.t0_ms) / 1000.0
        return (self.x0 + self.vx * dt, self.y0 + self.vy * dt)

    def velocity_at(self, t_ms: float) -> tuple[float, float]:
        return (self.vx, self.vy)

    @property
    def label(self) -> str:
        return "constant_velocity"


@dataclass(frozen=True)
class PeriodicModel:
    t0_ms: float
    frequency_hz: float
    cx: float
    ax: float
    bx: float
    cy: float
    ay: float
    by: float

    def _phase(self, t_ms: float) -> float:
        return 2.0 * math.pi * self.frequency_hz * (t_ms - self.t0_ms) / 1000.0

    def position_at(self, t_ms: float) -> tuple[float, float]:
        phase = self._phase(t_ms)
        cos_phase = math.cos(phase)
        sin_phase = math.sin(phase)
        return (
            self.cx + self.ax * cos_phase + self.bx * sin_phase,
            self.cy + self.ay * cos_phase + self.by * sin_phase,
        )

    def velocity_at(self, t_ms: float) -> tuple[float, float]:
        phase = self._phase(t_ms)
        cos_phase = math.cos(phase)
        sin_phase = math.sin(phase)
        omega = 2.0 * math.pi * self.frequency_hz
        return (
            (-self.ax * sin_phase + self.bx * cos_phase) * omega,
            (-self.ay * sin_phase + self.by * cos_phase) * omega,
        )

    @property
    def label(self) -> str:
        return "periodic"


class TrackHistory:
    """Bounded per-track position history, fed from tracker snapshots."""

    def __init__(self, max_age_ms: float = 1200.0, max_samples: int = 120) -> None:
        self.max_age_ms = max_age_ms
        self.max_samples = max_samples
        self._tracks: dict[int, deque[Sample]] = {}

    def ingest(self, tracks, now_ms: float) -> None:
        seen: set[int] = set()
        for track in tracks:
            if not getattr(track, "confirmed", False):
                continue
            seen.add(track.id)
            history = self._tracks.setdefault(track.id, deque(maxlen=self.max_samples))
            history.append(Sample(now_ms, float(track.x), float(track.y)))
            while history and now_ms - history[0].t_ms > self.max_age_ms:
                history.popleft()

        for track_id in list(self._tracks):
            if track_id not in seen:
                history = self._tracks[track_id]
                while history and now_ms - history[0].t_ms > self.max_age_ms:
                    history.popleft()
                if not history:
                    self._tracks.pop(track_id, None)

    def samples(self, track_id: int) -> list[Sample]:
        return list(self._tracks.get(track_id, ()))

    def ids(self) -> list[int]:
        return list(self._tracks)


def _weighted_linear(t: np.ndarray, values: np.ndarray, weights: np.ndarray) -> tuple[float, float]:
    sw = weights.sum()
    st = (weights * t).sum()
    sv = (weights * values).sum()
    stt = (weights * t * t).sum()
    stv = (weights * t * values).sum()
    denominator = sw * stt - st * st
    if abs(denominator) < 1e-9:
        return float(values[-1]), 0.0
    slope = (sw * stv - st * sv) / denominator
    intercept = (sv - slope * st) / sw
    return float(intercept), float(slope)


def fit_constant_velocity(samples: list[Sample]) -> tuple[ConstantVelocityModel, float]:
    if len(samples) < 2:
        last = samples[-1] if samples else Sample(0.0, 0.0, 0.0)
        return ConstantVelocityModel(last.t_ms, last.x, last.y, 0.0, 0.0), 0.0

    t = np.array([s.t_ms for s in samples], dtype=np.float64)
    t -= t[0]
    x = np.array([s.x for s in samples], dtype=np.float64)
    y = np.array([s.y for s in samples], dtype=np.float64)

    # Recent samples matter more: a target can change direction.
    weights = np.linspace(0.5, 1.0, len(samples))

    x0, vx_ms = _weighted_linear(t, x, weights)
    y0, vy_ms = _weighted_linear(t, y, weights)

    predicted_x = x0 + vx_ms * t
    predicted_y = y0 + vy_ms * t
    rms = float(np.sqrt(np.mean((predicted_x - x) ** 2 + (predicted_y - y) ** 2)))

    model = ConstantVelocityModel(
        t0_ms=samples[0].t_ms,
        x0=x0,
        y0=y0,
        vx=vx_ms * 1000.0,
        vy=vy_ms * 1000.0,
    )
    return model, rms


def _fit_at_frequency(t: np.ndarray, x: np.ndarray, y: np.ndarray, frequency_hz: float):
    omega = 2.0 * math.pi * frequency_hz
    design = np.column_stack([np.ones_like(t), np.cos(omega * t), np.sin(omega * t)])
    coef_x, *_ = np.linalg.lstsq(design, x, rcond=None)
    coef_y, *_ = np.linalg.lstsq(design, y, rcond=None)
    residual_x = design @ coef_x - x
    residual_y = design @ coef_y - y
    rms = float(np.sqrt(np.mean(residual_x**2 + residual_y**2)))
    return coef_x, coef_y, rms


def fit_periodic(
    samples: list[Sample],
    min_hz: float = 0.15,
    max_hz: float = 6.0,
    steps: int = 120,
    refine: int = 12,
) -> tuple[PeriodicModel, float] | None:
    if len(samples) < 8:
        return None

    t = np.array([s.t_ms for s in samples], dtype=np.float64)
    t0 = t[0]
    t = (t - t0) / 1000.0
    x = np.array([s.x for s in samples], dtype=np.float64)
    y = np.array([s.y for s in samples], dtype=np.float64)

    best_frequency = 0.0
    best_rms = float("inf")
    best_x = None
    best_y = None

    for frequency in np.linspace(min_hz, max_hz, steps):
        coef_x, coef_y, rms = _fit_at_frequency(t, x, y, float(frequency))
        if rms < best_rms:
            best_frequency, best_rms = float(frequency), rms
            best_x, best_y = coef_x, coef_y

    if best_x is None:
        return None

    # Coarse grid then shrinking search: frequency error is what wrecks a sinusoid's phase.
    step = (max_hz - min_hz) / max(1, steps)
    for _ in range(refine):
        step *= 0.5
        for candidate in (best_frequency - step, best_frequency + step):
            if candidate < min_hz or candidate > max_hz:
                continue
            coef_x, coef_y, rms = _fit_at_frequency(t, x, y, candidate)
            if rms < best_rms:
                best_frequency, best_rms = candidate, rms
                best_x, best_y = coef_x, coef_y

    model = PeriodicModel(
        t0_ms=float(t0),
        frequency_hz=best_frequency,
        cx=float(best_x[0]),
        ax=float(best_x[1]),
        bx=float(best_x[2]),
        cy=float(best_y[0]),
        ay=float(best_y[1]),
        by=float(best_y[2]),
    )
    return model, best_rms


def fit_motion(samples: list[Sample], periodic_margin: float = 0.6):
    """Returns (model, rms, kind). Prefers periodic only when it is clearly better."""
    if len(samples) < 2:
        model, rms = fit_constant_velocity(samples)
        return model, rms, model.label

    linear_model, linear_rms = fit_constant_velocity(samples)

    if len(samples) >= 8:
        periodic = fit_periodic(samples)
        if periodic is not None:
            periodic_model, periodic_rms = periodic
            if periodic_rms < linear_rms * periodic_margin:
                return periodic_model, periodic_rms, periodic_model.label

    return linear_model, linear_rms, linear_model.label
