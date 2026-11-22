"""Synthetic acceptance harness for the reflex tier.

A target follows a known path; every frame is rendered as a detection with pixel noise, fed through
the real tracker, the real motion fitter, the real intercept solver and the real scheduler. A tap
counts as a hit if the *true* target is within the hit radius at the moment the input lands —
including timing jitter. Nothing is mocked except the screen and the clock.
"""
from __future__ import annotations

import dataclasses
import math
import random
from dataclasses import dataclass, field

from ..device.input import TouchInjector, TouchPoint
from ..perception.detector import Detection
from ..perception.tracker import Tracker
from .reflex import ReflexController
from .scheduler import GestureScheduler


class SinusoidTarget:
    """Oscillator: the hard case for a constant-velocity tracker."""

    label = "sinusoid"

    def __init__(self, cx: float, cy: float, amplitude: float, period_s: float) -> None:
        self.cx = float(cx)
        self.cy = float(cy)
        self.amplitude = float(amplitude)
        self.period_s = float(period_s)

    def position_at(self, t_ms: float) -> tuple[float, float]:
        phase = 2.0 * math.pi * (t_ms / 1000.0) / self.period_s
        return (self.cx + self.amplitude * math.sin(phase), self.cy)

    def velocity_at(self, t_ms: float) -> tuple[float, float]:
        omega = 2.0 * math.pi / self.period_s
        phase = omega * (t_ms / 1000.0)
        return (self.amplitude * omega * math.cos(phase), 0.0)


class LinearTarget:
    """Straight-line mover: the easy case, and the one a naive tap still mostly hits."""

    label = "linear"

    def __init__(self, x0: float, y0: float, vx: float, vy: float = 0.0) -> None:
        self.x0 = float(x0)
        self.y0 = float(y0)
        self.vx = float(vx)
        self.vy = float(vy)

    def position_at(self, t_ms: float) -> tuple[float, float]:
        dt = t_ms / 1000.0
        return (self.x0 + self.vx * dt, self.y0 + self.vy * dt)

    def velocity_at(self, t_ms: float) -> tuple[float, float]:
        return (self.vx, self.vy)


class RecordingTransport:
    def __init__(self) -> None:
        self.batches: list[list[TouchPoint]] = []

    def send_touches(self, points, display: int = 0) -> None:
        self.batches.append(list(points))


@dataclass(frozen=True)
class SimulationConfig:
    duration_s: float = 10.0
    fps: float = 30.0
    latency_ms: float = 45.0
    jitter_ms: float = 8.0
    noise_px: float = 2.0
    hit_radius_px: float = 20.0
    hold_ms: float = 45.0
    min_interval_ms: float = 160.0
    seed: int = 7
    compensate: bool = True
    screen: tuple[float, float] = (1080.0, 600.0)
    tracker_alpha: float = 0.6
    tracker_beta: float = 0.25
    # Some trackers report a smoothed position that trails the true one, and that lag belongs in the
    # aiming budget. This one does not: its predict step uses the converged velocity, which cancels
    # the alpha-beta ramp lag (measured below, ~0.0 px). Set this if you swap the tracker.
    filter_lag_ms: float = 0.0


@dataclass(frozen=True)
class TapRecord:
    t_exec_ms: float
    t_land_ms: float
    x: float
    y: float
    true_x: float
    true_y: float
    error_px: float
    hit: bool
    model: str


@dataclass
class SimulationResult:
    target: str
    config: SimulationConfig
    frames: int
    taps: list[TapRecord]
    decisions: int
    controller_stats: dict[str, object]
    scheduler_stats: dict[str, int]
    filter_lag_ms: float
    tracker_lag_px: float

    @property
    def hit_count(self) -> int:
        return sum(1 for tap in self.taps if tap.hit)

    @property
    def tap_count(self) -> int:
        return len(self.taps)

    @property
    def hit_rate(self) -> float:
        return self.hit_count / self.tap_count if self.tap_count else 0.0

    @property
    def mean_error_px(self) -> float:
        return sum(tap.error_px for tap in self.taps) / self.tap_count if self.tap_count else 0.0

    @property
    def p90_error_px(self) -> float:
        if not self.taps:
            return 0.0
        errors = sorted(tap.error_px for tap in self.taps)
        index = min(len(errors) - 1, int(round(0.9 * (len(errors) - 1))))
        return errors[index]

    def summary(self) -> str:
        return (
            f"{self.target:9s} taps={self.tap_count:3d} hits={self.hit_count:3d} "
            f"rate={self.hit_rate * 100:5.1f}% mean_err={self.mean_error_px:5.1f}px "
            f"p90={self.p90_error_px:5.1f}px lag={self.filter_lag_ms:4.1f}ms "
            f"track_lag={self.tracker_lag_px:4.1f}px "
            f"models={self.controller_stats['model_counts']}"
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "target": self.target,
            "frames": self.frames,
            "taps": self.tap_count,
            "hits": self.hit_count,
            "hit_rate": round(self.hit_rate, 4),
            "mean_error_px": round(self.mean_error_px, 2),
            "p90_error_px": round(self.p90_error_px, 2),
            "filter_lag_ms": self.filter_lag_ms,
            "tracker_lag_px": round(self.tracker_lag_px, 2),
            "models": self.controller_stats["model_counts"],
            "scheduler": self.scheduler_stats,
            "latency_ms": self.config.latency_ms,
            "fps": self.config.fps,
            "compensated": self.config.compensate,
        }


def default_sinusoid(screen: tuple[float, float] = (1080.0, 600.0)) -> SinusoidTarget:
    return SinusoidTarget(screen[0] / 2.0, screen[1] / 2.0, amplitude=150.0, period_s=2.0)


# The straight-line target runs at 300 px/s for 10 s: it needs a wide screen so it never leaves the
# playfield (a target that exits is infeasible to hit, which would test nothing).
LINEAR_SCREEN: tuple[float, float] = (4000.0, 600.0)


def default_linear(screen: tuple[float, float] = LINEAR_SCREEN) -> LinearTarget:
    return LinearTarget(120.0, screen[1] / 2.0, vx=300.0)


def run_simulation(target, config: SimulationConfig = SimulationConfig()) -> SimulationResult:
    tracker = Tracker(alpha=config.tracker_alpha, beta=config.tracker_beta)
    transport = RecordingTransport()
    injector = TouchInjector(transport, max_apm=100_000, sleep=lambda _seconds: None)
    scheduler = GestureScheduler(injector, max_apm=1_000)

    lag_ms = config.filter_lag_ms if config.compensate else 0.0
    controller = ReflexController(
        scheduler,
        latency_ms=config.latency_ms if config.compensate else 0.0,
        hit_radius_px=config.hit_radius_px,
        screen_size=config.screen,
        hold_ms=config.hold_ms,
        filter_lag_ms=lag_ms,
        min_interval_ms=config.min_interval_ms,
    )

    rng = random.Random(config.seed)
    frames = max(1, int(round(config.duration_s * config.fps)))
    decisions = []
    tracker_lag_samples: list[float] = []

    for frame in range(frames):
        now_ms = frame * 1000.0 / config.fps
        true_x, true_y = target.position_at(now_ms)
        noise_x = rng.uniform(-config.noise_px, config.noise_px)
        noise_y = rng.uniform(-config.noise_px, config.noise_px)
        detection = Detection(
            x=true_x + noise_x - 6.0,
            y=true_y + noise_y - 6.0,
            width=12.0,
            height=12.0,
            area=144,
        )
        tracks = tracker.update([detection], now_ms)
        decision = controller.update(now_ms, tracks)
        if decision is not None:
            decisions.append(decision)
        scheduler.step(now_ms)

        if frame >= 15 and tracks:
            tracker_lag_samples.append(math.hypot(tracks[0].x - true_x, tracks[0].y - true_y))

    model_by_action = {decision.action_id: decision.model for decision in decisions}
    jitter_rng = random.Random(config.seed ^ 0x5F3759DF)
    taps: list[TapRecord] = []

    for execution in scheduler.executions:
        jitter = jitter_rng.uniform(-config.jitter_ms, config.jitter_ms)
        landing_ms = execution.t_exec_ms + config.latency_ms + jitter
        true_x, true_y = target.position_at(landing_ms)
        error = math.hypot(execution.x - true_x, execution.y - true_y)
        taps.append(
            TapRecord(
                t_exec_ms=execution.t_exec_ms,
                t_land_ms=landing_ms,
                x=execution.x,
                y=execution.y,
                true_x=true_x,
                true_y=true_y,
                error_px=error,
                hit=error <= config.hit_radius_px,
                model=model_by_action.get(execution.action_id, execution.reason),
            )
        )

    return SimulationResult(
        target=target.label,
        config=config,
        frames=frames,
        taps=taps,
        decisions=len(decisions),
        controller_stats=controller.stats.as_dict(),
        scheduler_stats=scheduler.stats.as_dict(),
        filter_lag_ms=config.filter_lag_ms,
        tracker_lag_px=(
            sum(tracker_lag_samples) / len(tracker_lag_samples) if tracker_lag_samples else 0.0
        ),
    )


def run_acceptance(
    duration_s: float = 10.0,
    latency_ms: float = 45.0,
    target: str = "both",
    seed: int = 7,
    compensate: bool = True,
) -> list[SimulationResult]:
    config = SimulationConfig(
        duration_s=duration_s,
        latency_ms=latency_ms,
        seed=seed,
        compensate=compensate,
    )
    results: list[SimulationResult] = []
    if target in ("sinusoid", "both"):
        results.append(run_simulation(default_sinusoid(config.screen), config))
    if target in ("linear", "both"):
        linear_config = dataclasses.replace(config, screen=LINEAR_SCREEN)
        results.append(run_simulation(default_linear(LINEAR_SCREEN), linear_config))
    return results


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Reflex acceptance simulation")
    parser.add_argument("--seconds", type=float, default=10.0)
    parser.add_argument("--latency-ms", type=float, default=45.0)
    parser.add_argument("--target", choices=["sinusoid", "linear", "both"], default="both")
    parser.add_argument("--naive", action="store_true", help="disable latency compensation")
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args(argv)

    config = SimulationConfig(
        duration_s=args.seconds,
        latency_ms=args.latency_ms,
        seed=args.seed,
        compensate=not args.naive,
    )
    results: list[SimulationResult] = []
    if args.target in ("sinusoid", "both"):
        results.append(run_simulation(default_sinusoid(config.screen), config))
    if args.target in ("linear", "both"):
        linear_config = dataclasses.replace(config, screen=LINEAR_SCREEN)
        results.append(run_simulation(default_linear(LINEAR_SCREEN), linear_config))

    print(f"latency={config.latency_ms:.0f}ms  fps={config.fps:.0f}  "
          f"jitter=+/-{config.jitter_ms:.0f}ms  radius={config.hit_radius_px:.0f}px  "
          f"{'naive' if args.naive else 'compensated'}")
    for result in results:
        print("  " + result.summary())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
