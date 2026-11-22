"""Urgency gate (FR-4.2).

A projectile that will reach the guard region in 200 ms is not a target to *predict* — it is a
reason to abandon the current plan and act on this frame. The gate scores every confirmed track by
time-to-impact against a protected region and answers one question: interrupt now, or keep going?

Time-to-impact is geometric (ray/AABB), so it is exact for constant velocity and needs no history.
That matters: the gate must work on the first frame a threat exists.
"""
from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class GuardRegion:
    """An axis-aligned rectangle that must not be reached (a player hitbox, a base, a lane bottom)."""

    x0: float
    y0: float
    x1: float
    y1: float

    def __post_init__(self) -> None:
        if self.x1 < self.x0 or self.y1 < self.y0:
            raise ValueError("GuardRegion requires x0 <= x1 and y0 <= y1")

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    def contains(self, x: float, y: float) -> bool:
        return self.x0 <= x <= self.x1 and self.y0 <= y <= self.y1

    def inflated(self, margin: float) -> "GuardRegion":
        return GuardRegion(self.x0 - margin, self.y0 - margin, self.x1 + margin, self.y1 + margin)


def time_to_enter(
    px: float,
    py: float,
    vx: float,
    vy: float,
    guard: GuardRegion,
    inflate: float = 0.0,
) -> float | None:
    """Seconds until the point enters the region, or None if it never will.

    0.0 means it is already inside. Slab method: intersect the motion ray with both axis intervals.
    """
    box = guard.inflated(inflate) if inflate else guard
    if box.contains(px, py):
        return 0.0

    t_enter = 0.0
    t_exit = math.inf
    for position, velocity, low, high in (
        (px, vx, box.x0, box.x1),
        (py, vy, box.y0, box.y1),
    ):
        if abs(velocity) < 1e-9:
            if position < low or position > high:
                return None
            continue
        first = (low - position) / velocity
        second = (high - position) / velocity
        if first > second:
            first, second = second, first
        t_enter = max(t_enter, first)
        t_exit = min(t_exit, second)
        if t_enter > t_exit:
            return None

    if t_exit <= 0.0:
        return None
    return max(0.0, t_enter)


@dataclass(frozen=True)
class ThreatAssessment:
    track_id: int
    score: float
    tti_ms: float | None
    x: float
    y: float
    reason: str = "approaching"


@dataclass(frozen=True)
class UrgencyDecision:
    urgent: bool
    score: float
    threat: ThreatAssessment | None
    considered: int

    @property
    def track_id(self) -> int | None:
        return self.threat.track_id if self.threat else None


class UrgencyGate:
    """Scores threats as ``1 - tti / horizon`` and interrupts at ``urgent_score``.

    Defaults: horizon 1000 ms, threshold 0.7 → any confirmed track that will reach the guard within
    **300 ms** causes an interrupt.

    ``proximity_px`` covers the frame where a threat exists but its velocity is not yet estimated: a
    track that close to the guard is treated as urgent regardless of speed. It is off by default
    because it is a deliberate bias — a pickup spawning next to the player will also interrupt.
    """

    def __init__(
        self,
        guard: GuardRegion,
        *,
        horizon_ms: float = 1000.0,
        urgent_score: float = 0.7,
        min_speed_px_s: float = 60.0,
        inflate_px: float = 0.0,
        proximity_px: float = 0.0,
    ) -> None:
        if horizon_ms <= 0:
            raise ValueError("horizon_ms must be > 0")
        if not 0.0 < urgent_score <= 1.0:
            raise ValueError("urgent_score must be in (0, 1]")
        self.guard = guard
        self.horizon_ms = float(horizon_ms)
        self.urgent_score = float(urgent_score)
        self.min_speed_px_s = float(min_speed_px_s)
        self.inflate_px = float(inflate_px)
        self.proximity_px = float(proximity_px)

    @property
    def interrupt_window_ms(self) -> float:
        return self.horizon_ms * (1.0 - self.urgent_score)

    def distance_to_guard(self, x: float, y: float) -> float:
        dx = max(self.guard.x0 - x, 0.0, x - self.guard.x1)
        dy = max(self.guard.y0 - y, 0.0, y - self.guard.y1)
        return math.hypot(dx, dy)

    def evaluate(self, tracks) -> UrgencyDecision:
        best: ThreatAssessment | None = None
        considered = 0

        for track in tracks:
            if not getattr(track, "confirmed", False):
                continue
            vx = float(track.vx)
            vy = float(track.vy)
            speed = math.hypot(vx, vy)

            if speed < self.min_speed_px_s:
                if self.proximity_px > 0.0 and self.distance_to_guard(track.x, track.y) <= self.proximity_px:
                    considered += 1
                    assessment = ThreatAssessment(
                        track_id=int(track.id),
                        score=0.8,
                        tti_ms=None,
                        x=float(track.x),
                        y=float(track.y),
                        reason="proximity_unknown_velocity",
                    )
                    if best is None or assessment.score > best.score:
                        best = assessment
                continue

            considered += 1
            tti = time_to_enter(track.x, track.y, vx, vy, self.guard, self.inflate_px)
            if tti is None:
                continue

            tti_ms = tti * 1000.0
            score = 1.0 if tti_ms <= 0.0 else max(0.0, 1.0 - tti_ms / self.horizon_ms)
            assessment = ThreatAssessment(
                track_id=int(track.id),
                score=score,
                tti_ms=tti_ms,
                x=float(track.x),
                y=float(track.y),
                reason="inside_guard" if tti_ms <= 0.0 else "approaching",
            )
            if best is None or assessment.score > best.score:
                best = assessment

        if best is None:
            return UrgencyDecision(False, 0.0, None, considered)
        return UrgencyDecision(best.score >= self.urgent_score, best.score, best, considered)
