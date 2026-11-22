"""Reflex loop: tracks in, scheduled taps out.

Per frame: pick the most threatening confirmed track, fit its motion, solve for the intercept, and
hand the scheduler an absolute execution time. The controller keeps no timers of its own — the
scheduler owns *when*, the solver owns *where*.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from .intercept import InterceptSolution, solve_intercept
from .motion import TrackHistory, fit_motion
from .scheduler import GestureScheduler


@dataclass
class ReflexStats:
    frames: int = 0
    decisions: int = 0
    scheduled: int = 0
    no_target: int = 0
    warmup: int = 0
    cooldown: int = 0
    stationary: int = 0
    infeasible: int = 0
    onset_trims: int = 0
    onset_ignored: int = 0
    stale_latency_uses: int = 0
    model_counts: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "frames": self.frames,
            "decisions": self.decisions,
            "scheduled": self.scheduled,
            "no_target": self.no_target,
            "warmup": self.warmup,
            "cooldown": self.cooldown,
            "stationary": self.stationary,
            "infeasible": self.infeasible,
            "onset_trims": self.onset_trims,
            "onset_ignored": self.onset_ignored,
            "stale_latency_uses": self.stale_latency_uses,
            "model_counts": dict(self.model_counts),
        }


@dataclass(frozen=True)
class ReflexDecision:
    target_id: int
    model: str
    model_rms_px: float
    solution: InterceptSolution
    action_id: int


class ReflexController:
    def __init__(
        self,
        scheduler: GestureScheduler,
        *,
        latency_ms: float = 45.0,
        hit_radius_px: float = 20.0,
        screen_size: tuple[float, float] = (1080.0, 2400.0),
        min_speed_px_s: float = 40.0,
        min_interval_ms: float = 160.0,
        hold_ms: float = 70.0,
        min_samples: int = 6,
        timing_sigma_ms: float = 12.0,
        horizon_ms: float = 900.0,
        filter_lag_ms: float = 0.0,
        latency_model=None,
        history: TrackHistory | None = None,
    ) -> None:
        if latency_ms < 0:
            raise ValueError("latency_ms must be >= 0")
        if filter_lag_ms < 0:
            raise ValueError("filter_lag_ms must be >= 0")
        self.scheduler = scheduler
        self.latency_ms = float(latency_ms)
        # A tracker that reports a smoothed position trailing the true one needs that lag in the
        # aiming budget. The alpha-beta tracker in this repo measures ~0 px of lag, because its
        # predict step cancels the ramp offset — so this defaults to 0 and must be *measured* (not
        # derived) for any other tracker.
        self.filter_lag_ms = float(filter_lag_ms)
        self.latency_model = latency_model
        self.hit_radius_px = float(hit_radius_px)
        self.screen_size = (float(screen_size[0]), float(screen_size[1]))
        self.min_speed_px_s = float(min_speed_px_s)
        self.min_interval_ms = float(min_interval_ms)
        self.hold_ms = float(hold_ms)
        self.min_samples = max(2, int(min_samples))
        self.timing_sigma_ms = float(timing_sigma_ms)
        self.horizon_ms = float(horizon_ms)
        self.history = history if history is not None else TrackHistory()
        self.stats = ReflexStats()
        self._last_scheduled: dict[int, float] = {}
        self.last_latency = None

    def reset(self) -> None:
        self.history.clear()
        self._last_scheduled.clear()

    def latency_at(self, now_ms: float) -> float:
        """Consult the measured model (FR-4.7); fall back to the configured constant."""
        if self.latency_model is None:
            return self.latency_ms
        estimate = self.latency_model.estimate(now_ms)
        self.last_latency = estimate
        if estimate.stale:
            self.stats.stale_latency_uses += 1
        return estimate.total_ms

    def _select(self, tracks):
        best = None
        best_score = 0.0
        for track in tracks:
            if not getattr(track, "confirmed", False):
                continue
            score = float(track.speed) * max(float(track.radius), 1.0)
            if score > best_score:
                best, best_score = track, score
        return best

    def update(self, now_ms: float, tracks, since_ms: float | None = None) -> ReflexDecision | None:
        """Fit and schedule. ``since_ms`` restricts the fit to samples after an event onset."""
        self.stats.frames += 1
        self.history.ingest(tracks, now_ms)

        target = self._select(tracks)
        if target is None:
            self.stats.no_target += 1
            return None

        last = self._last_scheduled.get(target.id)
        if last is not None and now_ms - last < self.min_interval_ms:
            self.stats.cooldown += 1
            return None

        samples = self.history.samples(target.id)
        if since_ms is not None:
            trimmed = [sample for sample in samples if sample.t_ms >= since_ms]
            if len(trimmed) >= self.min_samples:
                samples = trimmed
                self.stats.onset_trims += 1
            else:
                # A busy scene produces an "event" every frame; trimming to it would starve the fit.
                self.stats.onset_ignored += 1
        if len(samples) < self.min_samples:
            self.stats.warmup += 1
            return None

        model, rms, kind = fit_motion(samples)
        vx, vy = model.velocity_at(now_ms)
        if math.hypot(vx, vy) < self.min_speed_px_s:
            self.stats.stationary += 1
            return None

        solution = solve_intercept(
            model,
            now_ms=now_ms,
            latency_ms=self.latency_at(now_ms) + self.filter_lag_ms,
            hit_radius_px=self.hit_radius_px,
            screen_width=self.screen_size[0],
            screen_height=self.screen_size[1],
            horizon_ms=self.horizon_ms,
            timing_sigma_ms=self.timing_sigma_ms,
            model_rms_px=max(rms, 1.0),
        )
        if not solution.feasible or solution.t_exec_ms < now_ms - 1.0:
            self.stats.infeasible += 1
            return None

        action_id = self.scheduler.schedule_tap(
            solution.x,
            solution.y,
            solution.t_exec_ms,
            hold_ms=self.hold_ms,
            reason=solution.reason,
            tag=str(target.id),
        )
        if action_id is None:
            self.stats.infeasible += 1
            return None

        self._last_scheduled[target.id] = now_ms
        self.stats.scheduled += 1
        self.stats.decisions += 1
        self.stats.model_counts[kind] = self.stats.model_counts.get(kind, 0) + 1
        return ReflexDecision(
            target_id=target.id,
            model=kind,
            model_rms_px=rms,
            solution=solution,
            action_id=action_id,
        )
