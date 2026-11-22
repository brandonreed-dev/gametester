"""Reflex policy: the per-frame decision (FR-4.2, FR-4.3, FR-4.5).

Order matters, and it is the point of this module:

1. **Urgency first, on the newest frame.** A threat that reaches the guard within the interrupt
   window emits an immediate action and *aborts the tick* — no fitting, no history walk, no second
   opinion. That is how the reaction stays inside one frame.
2. **Recency, then prediction.** Otherwise find the most recent event onset and fit from there, so a
   direction change three frames ago is not averaged away by thirty frames of history.
3. **Defer.** If there is no onset within the hot window or the walk runs out of budget, hand the
   decision to the semantic tier instead of guessing.

The policy owns no state beyond cooldowns and counters: the gate, walker, controller and scheduler
are injected.
"""
from __future__ import annotations

from dataclasses import dataclass

from .intercept import InterceptSolution, solve_intercept
from .motion import ConstantVelocityModel
from .scheduler import PRIORITY_URGENT
from .urgency import UrgencyDecision, UrgencyGate


@dataclass(frozen=True)
class TickDecision:
    kind: str  # interrupt | predictive | idle | defer
    now_ms: float
    urgent: bool
    reason: str
    target_id: int | None = None
    action_id: int | None = None
    tti_ms: float | None = None
    solution: InterceptSolution | None = None
    onset_t_ms: float | None = None
    onset_index: int | None = None

    @property
    def acted(self) -> bool:
        return self.action_id is not None


@dataclass
class PolicyStats:
    ticks: int = 0
    interrupts: int = 0
    interrupt_cooldowns: int = 0
    velocity_pending: int = 0
    predictive: int = 0
    idle: int = 0
    deferred: int = 0
    onset_walks: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "ticks": self.ticks,
            "interrupts": self.interrupts,
            "interrupt_cooldowns": self.interrupt_cooldowns,
            "velocity_pending": self.velocity_pending,
            "predictive": self.predictive,
            "idle": self.idle,
            "deferred": self.deferred,
            "onset_walks": self.onset_walks,
        }


class ReflexPolicy:
    def __init__(
        self,
        gate: UrgencyGate,
        controller,
        *,
        scheduler=None,
        walker=None,
        interrupt_cooldown_ms: float = 150.0,
        interrupt_hold_ms: float = 45.0,
        defer_without_onset: bool = True,
        blind_interrupt_max_latency_ms: float = 60.0,
    ) -> None:
        self.gate = gate
        self.controller = controller
        self.scheduler = scheduler if scheduler is not None else controller.scheduler
        self.walker = walker
        self.interrupt_cooldown_ms = float(interrupt_cooldown_ms)
        self.interrupt_hold_ms = float(interrupt_hold_ms)
        self.defer_without_onset = bool(defer_without_onset)
        # A velocity-unknown threat can only be shot blind. The error is speed * latency, so above
        # this latency the shot is wasted: abort the tick, let the next frame's TTI path lead properly.
        self.blind_interrupt_max_latency_ms = float(blind_interrupt_max_latency_ms)
        self.stats = PolicyStats()
        self._last_interrupt: dict[int, float] = {}

    def reset(self) -> None:
        self._last_interrupt.clear()

    def _find(self, tracks, track_id: int):
        for track in tracks:
            if int(track.id) == track_id and getattr(track, "confirmed", False):
                return track
        return None

    def _interrupt(self, now_ms: float, tracks, urgency: UrgencyDecision) -> TickDecision:
        threat = urgency.threat
        assert threat is not None
        target = self._find(tracks, threat.track_id)
        if target is None:
            self.stats.idle += 1
            return TickDecision("idle", now_ms, True, "target_lost", tti_ms=threat.tti_ms)

        last = self._last_interrupt.get(threat.track_id)
        if last is not None and now_ms - last < self.interrupt_cooldown_ms:
            self.stats.interrupt_cooldowns += 1
            return TickDecision(
                "interrupt", now_ms, True, "cooldown", threat.track_id, None, threat.tti_ms
            )

        latency = self.controller.latency_at(now_ms) + self.controller.filter_lag_ms
        if threat.tti_ms is None and latency > self.blind_interrupt_max_latency_ms:
            self.stats.velocity_pending += 1
            return TickDecision(
                "interrupt", now_ms, True, "velocity_pending", threat.track_id, None, None
            )

        model = ConstantVelocityModel(
            t0_ms=now_ms,
            x0=float(target.x),
            y0=float(target.y),
            vx=float(target.vx),
            vy=float(target.vy),
        )
        solution = solve_intercept(
            model,
            now_ms=now_ms,
            latency_ms=latency,
            hit_radius_px=self.controller.hit_radius_px,
            screen_width=self.controller.screen_size[0],
            screen_height=self.controller.screen_size[1],
            horizon_ms=self.controller.horizon_ms,
            timing_sigma_ms=self.controller.timing_sigma_ms,
            model_rms_px=1.0,
        )
        if solution.feasible and solution.reason == "lead":
            x, y = solution.x, solution.y
        else:
            # An interrupt does not wait for a slow phase; it aims at the lead point and fires.
            x, y = model.position_at(now_ms + latency)
        x = min(max(x, 0.0), self.controller.screen_size[0] - 1.0)
        y = min(max(y, 0.0), self.controller.screen_size[1] - 1.0)

        action_id = self.scheduler.schedule_tap(
            x,
            y,
            now_ms,
            hold_ms=self.interrupt_hold_ms,
            priority=PRIORITY_URGENT,
            reason="interrupt",
            tag=str(threat.track_id),
        )
        if action_id is None:
            self.stats.idle += 1
            return TickDecision("idle", now_ms, True, "queue_full", threat.track_id, None, threat.tti_ms)

        self._last_interrupt[threat.track_id] = now_ms
        self.stats.interrupts += 1
        return TickDecision(
            "interrupt", now_ms, True, "tti", threat.track_id, action_id, threat.tti_ms, solution
        )

    def tick(self, now_ms: float, tracks, frames=None) -> TickDecision:
        self.stats.ticks += 1

        urgency = self.gate.evaluate(tracks)
        if urgency.urgent:
            return self._interrupt(now_ms, tracks, urgency)

        onset = None
        if frames is not None and self.walker is not None:
            self.stats.onset_walks += 1
            result = self.walker.find_onset(frames)
            if result.reason == "budget_exhausted" or (
                self.defer_without_onset and result.reason == "no_change"
            ):
                self.stats.deferred += 1
                return TickDecision("defer", now_ms, False, result.reason)
            if result.found:
                onset = result

        decision = self.controller.update(
            now_ms, tracks, since_ms=onset.t_ms if onset is not None else None
        )
        if decision is None:
            self.stats.idle += 1
            return TickDecision(
                "idle",
                now_ms,
                False,
                "no_decision",
                onset_t_ms=onset.t_ms if onset else None,
                onset_index=onset.index if onset else None,
            )

        self.stats.predictive += 1
        return TickDecision(
            "predictive",
            now_ms,
            False,
            decision.solution.reason,
            decision.target_id,
            decision.action_id,
            solution=decision.solution,
            onset_t_ms=onset.t_ms if onset else None,
            onset_index=onset.index if onset else None,
        )
