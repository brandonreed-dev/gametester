"""Motor paths and tap jitter (FR-7.3).

A tap lands where the human meant it plus Gaussian noise; a swipe follows a quadratic Bézier whose
control point is pushed sideways by `path_jitter_px` and whose end overshoots the target on fast flicks.
No path leaves the screen: a clamp is applied at the boundary, which is also what a real thumb does at
the edge of a screen.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass

from .timing import hold_ms, movement_ms


@dataclass(frozen=True)
class TouchSample:
    t_ms: float
    x: float
    y: float


@dataclass(frozen=True)
class Touch:
    kind: str  # tap | swipe
    down: tuple[float, float]
    up: tuple[float, float]
    moves: tuple[TouchSample, ...]
    hold_ms: float
    duration_ms: float
    overshoot_px: float = 0.0

    def as_dict(self) -> dict:
        return {
            "kind": self.kind,
            "down": [round(self.down[0], 2), round(self.down[1], 2)],
            "up": [round(self.up[0], 2), round(self.up[1], 2)],
            "moves": len(self.moves),
            "hold_ms": round(self.hold_ms, 2),
            "duration_ms": round(self.duration_ms, 2),
            "overshoot_px": round(self.overshoot_px, 2),
        }


def _clamp(value: float, high: float) -> float:
    return max(0.0, min(high, value))


def jittered_point(
    point: tuple[float, float],
    persona,
    rng: random.Random,
    *,
    width: float,
    height: float,
) -> tuple[float, float]:
    sigma = persona.tap_sigma_px
    return (
        _clamp(point[0] + (rng.gauss(0.0, sigma) if sigma > 0 else 0.0), width - 1),
        _clamp(point[1] + (rng.gauss(0.0, sigma) if sigma > 0 else 0.0), height - 1),
    )


def humanize_tap(
    target: tuple[float, float],
    persona,
    rng: random.Random,
    *,
    width: float,
    height: float,
    t0: float = 0.0,
) -> Touch:
    landing = jittered_point(target, persona, rng, width=width, height=height)
    hold = hold_ms(persona, rng)
    return Touch(
        kind="tap",
        down=landing,
        up=landing,
        moves=(),
        hold_ms=hold,
        duration_ms=hold,
    )


def humanize_swipe(
    start: tuple[float, float],
    end: tuple[float, float],
    persona,
    rng: random.Random,
    *,
    width: float,
    height: float,
    t0: float = 0.0,
    samples: int = 8,
) -> Touch:
    distance = math.dist(start, end)
    duration = movement_ms(persona, rng, distance_px=distance, width_px=48.0)
    dx, dy = end[0] - start[0], end[1] - start[1]
    length = math.hypot(dx, dy) or 1.0
    nx, ny = -dy / length, dx / length

    # Overshoot along the direction of travel, then settle back to the target.
    overshoot = abs(rng.gauss(0.0, persona.overshoot_px)) if persona.overshoot_px > 0 else 0.0
    if overshoot > 0:
        end_eff = (end[0] + dx / length * overshoot, end[1] + dy / length * overshoot)
    else:
        end_eff = end

    lateral = rng.gauss(0.0, persona.path_jitter_px) if persona.path_jitter_px > 0 else 0.0
    control = (
        (start[0] + end_eff[0]) / 2 + nx * lateral,
        (start[1] + end_eff[1]) / 2 + ny * lateral,
    )

    def bezier(s: float) -> tuple[float, float]:
        a = (1 - s) * (1 - s)
        b = 2 * (1 - s) * s
        c = s * s
        return (
            _clamp(a * start[0] + b * control[0] + c * end_eff[0], width - 1),
            _clamp(a * start[1] + b * control[1] + c * end_eff[1], height - 1),
        )

    moves = tuple(
        TouchSample(
            t0 + duration * index / samples,
            *bezier(index / samples),
        )
        for index in range(1, samples + 1)
    )
    return Touch(
        kind="swipe",
        down=(_clamp(start[0], width - 1), _clamp(start[1], height - 1)),
        up=(moves[-1].x, moves[-1].y),
        moves=moves,
        hold_ms=0.0,
        duration_ms=duration,
        overshoot_px=overshoot,
    )
