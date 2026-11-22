"""Latency-compensated intercept solving.

The tap must be aimed where the target *will be* when the input lands, not where it is. The total
latency ``L`` (capture → policy → dispatch → applied in-game) is measured, not assumed, so the aim
point is ``model.position_at(now + L)``.

If the target is moving too fast for the timing jitter to allow a reliable hit, the solver searches
the horizon for a slower phase — for an oscillating target that is its apex, where dwell time is
maximal — and schedules the tap there.
"""
from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class InterceptSolution:
    feasible: bool
    t_exec_ms: float
    t_land_ms: float
    x: float
    y: float
    hit_probability: float
    model: str
    lead_ms: float
    reason: str = ""

    @property
    def pred_x(self) -> float:
        return self.x

    @property
    def pred_y(self) -> float:
        return self.y


def hit_probability(radius_px: float, sigma_px: float) -> float:
    """Probability a circular-Gaussian aim error lands inside the target radius (Rayleigh)."""
    if radius_px <= 0.0:
        return 0.0
    if sigma_px <= 1e-6:
        return 1.0
    return 1.0 - math.exp(-(radius_px * radius_px) / (2.0 * sigma_px * sigma_px))


def _aim_sigma(speed_px_s: float, model_rms_px: float, timing_sigma_ms: float) -> float:
    timing_px = speed_px_s * timing_sigma_ms / 1000.0
    return math.sqrt(model_rms_px * model_rms_px + timing_px * timing_px)


def _is_on_screen(x: float, y: float, width: float, height: float) -> bool:
    return 0.0 <= x < width and 0.0 <= y < height


def solve_intercept(
    model,
    now_ms: float,
    latency_ms: float,
    hit_radius_px: float,
    screen_width: float,
    screen_height: float,
    horizon_ms: float = 900.0,
    step_ms: float = 10.0,
    timing_sigma_ms: float = 12.0,
    model_rms_px: float = 1.5,
    min_hit_probability: float = 0.35,
) -> InterceptSolution:
    """Solve for the tap time and point.

    Returns the earliest candidate that clears ``min_hit_probability``. Only a target whose *fastest*
    reachable phase is unreliable makes the solver wait for a slower one.
    """
    first_land = now_ms + latency_ms
    steps = max(1, int(round(horizon_ms / step_ms)))

    best = None  # (p, t_land, x, y, speed)

    for index in range(steps + 1):
        t_land = first_land + index * step_ms
        x, y = model.position_at(t_land)
        vx, vy = model.velocity_at(t_land)
        speed = math.hypot(vx, vy)
        sigma = _aim_sigma(speed, model_rms_px, timing_sigma_ms)
        p = hit_probability(hit_radius_px, sigma)

        if index == 0 and p >= min_hit_probability and _is_on_screen(x, y, screen_width, screen_height):
            return InterceptSolution(
                feasible=True,
                t_exec_ms=now_ms,
                t_land_ms=t_land,
                x=x,
                y=y,
                hit_probability=p,
                model=model.label,
                lead_ms=t_land - now_ms,
                reason="lead",
            )

        if not _is_on_screen(x, y, screen_width, screen_height):
            continue

        if best is None or p > best[0]:
            best = (p, t_land, x, y, speed)
            if p >= min_hit_probability:
                return InterceptSolution(
                    feasible=True,
                    t_exec_ms=t_land - latency_ms,
                    t_land_ms=t_land,
                    x=x,
                    y=y,
                    hit_probability=p,
                    model=model.label,
                    lead_ms=t_land - now_ms,
                    reason="wait_for_slow_phase",
                )

    if best is None:
        return InterceptSolution(
            feasible=False,
            t_exec_ms=now_ms,
            t_land_ms=first_land,
            x=0.0,
            y=0.0,
            hit_probability=0.0,
            model=model.label,
            lead_ms=latency_ms,
            reason="prediction_off_screen",
        )

    p, t_land, x, y, _speed = best
    return InterceptSolution(
        feasible=False,
        t_exec_ms=now_ms,
        t_land_ms=t_land,
        x=x,
        y=y,
        hit_probability=p,
        model=model.label,
        lead_ms=t_land - now_ms,
        reason="target_too_fast",
    )


def naive_solution(model, now_ms, hit_radius_px: float, screen_width: float, screen_height: float) -> InterceptSolution:
    """Aim at the current position — the no-latency-compensation baseline, for measurement."""
    x, y = model.position_at(now_ms)
    vx, vy = model.velocity_at(now_ms)
    speed = math.hypot(vx, vy)
    p = hit_probability(hit_radius_px, _aim_sigma(speed, 1.5, 12.0))
    return InterceptSolution(
        feasible=_is_on_screen(x, y, screen_width, screen_height),
        t_exec_ms=now_ms,
        t_land_ms=now_ms,
        x=x,
        y=y,
        hit_probability=p,
        model=model.label,
        lead_ms=0.0,
        reason="naive",
    )
