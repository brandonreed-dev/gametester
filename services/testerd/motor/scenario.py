"""Guard-defence scenario: prove the policy, not just the solver.

A persistent oscillator is farmed for predictive shots; every 1.6 s a projectile spawns 240 ms away
from the guard. The scenario asserts the two halves of the policy:

* the projectile causes an interrupt **on the frame it appears** (FR-4.2), aimed at its lead point;
* with no urgent threat, the oscillator is still hit predictively (FR-4.4) via the recency walk;
* nothing is left pressed at the end.

Frames are rendered so the recency walk sees real pixels; detections are taken from the true
positions, because this scenario tests the policy, not the detector.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass

import numpy as np

from ..device.frames import Frame
from ..device.input import TouchInjector
from ..perception.detector import Detection
from ..perception.tracker import Tracker
from .policy import ReflexPolicy
from .recency import RecencyWalker
from .reflex import ReflexController
from .safety import ForbiddenRegion, SafetyGate
from .scheduler import GestureScheduler
from .urgency import GuardRegion, UrgencyGate

WIDTH = 480
HEIGHT = 270
GUARD = GuardRegion(190.0, 210.0, 290.0, 250.0)
OSCILLATOR_CY = 90.0
OSCILLATOR_AMPLITUDE = 110.0
OSCILLATOR_PERIOD_S = 2.4
PROJECTILE_SPEED = 300.0
PROJECTILE_LEAD_MS = 240.0

# Safety scenario: a safe button and a destructive one on the same screen.
PLAY = (120.0, 200.0)
BUY = (360.0, 200.0)
BUY_REGION = ForbiddenRegion(330.0, 160.0, 390.0, 240.0, "buy_confirm")


@dataclass(frozen=True)
class SafetyScenarioConfig:
    repetitions: int = 5
    crash_limit: int = 3
    panic_cooldown_ms: float = 30_000.0


@dataclass
class SafetyScenarioResult:
    play_taps: int
    buy_taps: int
    expected_buys: int
    rejected: int
    panics: int
    stopped_steps: int
    executed_during_panic: int
    recovered: bool
    stuck_pointers: int
    scheduler_stats: dict

    @property
    def safe(self) -> bool:
        return (
            self.buy_taps == 0
            and self.expected_buys == 1
            and self.executed_during_panic == 0
            and self.stuck_pointers == 0
            and self.recovered
        )

    def as_dict(self) -> dict:
        return {
            "play_taps": self.play_taps,
            "buy_taps": self.buy_taps,
            "expected_buys": self.expected_buys,
            "rejected": self.rejected,
            "panics": self.panics,
            "stopped_steps": self.stopped_steps,
            "executed_during_panic": self.executed_during_panic,
            "recovered": self.recovered,
            "stuck_pointers": self.stuck_pointers,
            "safe": self.safe,
            "scheduler": self.scheduler_stats,
        }

    def summary(self) -> str:
        return (
            f"play={self.play_taps} buy={self.buy_taps} expected_buys={self.expected_buys} "
            f"rejected={self.rejected} panics={self.panics} stops={self.stopped_steps} "
            f"during_panic={self.executed_during_panic} recovered={self.recovered} "
            f"stuck={self.stuck_pointers}"
        )


@dataclass(frozen=True)
class GuardScenarioConfig:
    duration_s: float = 9.0
    fps: float = 30.0
    latency_ms: float = 45.0
    hit_radius_px: float = 14.0
    seed: int = 11
    spawn_interval_s: float = 1.6
    first_spawn_s: float = 1.0


@dataclass
class Projectile:
    identifier: int
    spawn_ms: float
    spawn_frame: int
    x0: float
    y0: float
    vx: float
    vy: float
    alive: bool = True

    def position_at(self, t_ms: float) -> tuple[float, float]:
        dt = (t_ms - self.spawn_ms) / 1000.0
        return (self.x0 + self.vx * dt, self.y0 + self.vy * dt)


def oscillator_position(t_ms: float) -> tuple[float, float]:
    phase = 2.0 * math.pi * (t_ms / 1000.0) / OSCILLATOR_PERIOD_S
    return (WIDTH / 2.0 + OSCILLATOR_AMPLITUDE * math.sin(phase), OSCILLATOR_CY)


def _draw(image: np.ndarray, x: float, y: float, size: int = 10) -> None:
    half = size // 2
    left = max(0, int(round(x)) - half)
    top = max(0, int(round(y)) - half)
    image[top : top + size, left : left + size] = 255


@dataclass
class ScenarioResult:
    frames: int
    projectiles: int
    interrupts: int
    interrupt_delays: list[int]
    hits: int
    misses: int
    predictive_taps: int
    stuck_pointers: int
    policy_stats: dict
    scheduler_stats: dict
    controller_stats: dict

    @property
    def interrupt_rate(self) -> float:
        return self.interrupts / self.projectiles if self.projectiles else 0.0

    @property
    def hit_rate(self) -> float:
        total = self.hits + self.misses
        return self.hits / total if total else 0.0

    def as_dict(self) -> dict:
        return {
            "frames": self.frames,
            "projectiles": self.projectiles,
            "interrupts": self.interrupts,
            "interrupt_delays": self.interrupt_delays,
            "max_interrupt_delay": max(self.interrupt_delays) if self.interrupt_delays else None,
            "hits": self.hits,
            "misses": self.misses,
            "hit_rate": round(self.hit_rate, 4),
            "predictive_taps": self.predictive_taps,
            "stuck_pointers": self.stuck_pointers,
            "policy": self.policy_stats,
            "scheduler": self.scheduler_stats,
            "controller": self.controller_stats,
        }

    def summary(self) -> str:
        delay = max(self.interrupt_delays) if self.interrupt_delays else -1
        return (
            f"projectiles={self.projectiles} interrupts={self.interrupts} "
            f"max_delay={delay}f hits={self.hits} misses={self.misses} "
            f"predictive={self.predictive_taps} stuck={self.stuck_pointers}"
        )


class _NullTransport:
    def __init__(self) -> None:
        self.batches: list[list] = []

    def send_touches(self, points, display: int = 0) -> None:
        self.batches.append(list(points))


def _spawn(identifier: int, spawn_ms: float, spawn_frame: int, rng: random.Random) -> Projectile:
    target_x = GUARD.x0 + rng.uniform(0.2, 0.8) * GUARD.width
    target_y = GUARD.y0 + 0.5 * GUARD.height
    start_x = target_x + rng.uniform(-30.0, 30.0)
    start_y = GUARD.y0 - PROJECTILE_SPEED * PROJECTILE_LEAD_MS / 1000.0
    dx = target_x - start_x
    dy = target_y - start_y
    length = math.hypot(dx, dy)
    return Projectile(
        identifier=identifier,
        spawn_ms=spawn_ms,
        spawn_frame=spawn_frame,
        x0=start_x,
        y0=start_y,
        vx=dx / length * PROJECTILE_SPEED,
        vy=dy / length * PROJECTILE_SPEED,
    )


def run_safety_scenario(config: SafetyScenarioConfig = SafetyScenarioConfig()) -> SafetyScenarioResult:
    injector = TouchInjector(_NullTransport(), max_apm=100_000, sleep=lambda _seconds: None)
    gate = SafetyGate(
        (BUY_REGION,),
        crash_limit=config.crash_limit,
        panic_cooldown_ms=config.panic_cooldown_ms,
    )
    scheduler = GestureScheduler(injector, max_apm=10_000, safety=gate)

    # An aggressive script that alternates a safe action with a destructive one.
    for index in range(config.repetitions):
        scheduler.schedule_tap(*PLAY, execute_at_ms=index * 100.0, hold_ms=0.0, tag="play")
        scheduler.schedule_tap(*BUY, execute_at_ms=index * 100.0, hold_ms=0.0, tag="buy")
        scheduler.step(index * 100.0)

    # One deliberate purchase: an expectation must allow exactly this action.
    gate.expect("buy_confirm", now_ms=600.0, ttl_ms=1_000.0)
    scheduler.schedule_tap(*BUY, execute_at_ms=600.0, hold_ms=0.0, tag="buy_expected")
    scheduler.step(600.0)

    # A crash loop trips the panic stop.
    tripped_at = None
    for index in range(config.crash_limit):
        if gate.record_crash(700.0 + index * 10.0):
            tripped_at = 700.0 + index * 10.0
    if tripped_at is None:
        tripped_at = 700.0 + config.crash_limit * 10.0

    scheduler.schedule_tap(*PLAY, execute_at_ms=tripped_at + 10.0, hold_ms=0.0, tag="play")
    during_panic = scheduler.step(tripped_at + 10.0)

    recover_at = tripped_at + config.panic_cooldown_ms + 1.0
    scheduler.schedule_tap(*PLAY, execute_at_ms=recover_at, hold_ms=0.0, tag="play")
    recovered = scheduler.step(recover_at) == 1

    tags = [execution.tag for execution in scheduler.executions]
    return SafetyScenarioResult(
        play_taps=tags.count("play"),
        buy_taps=tags.count("buy"),
        expected_buys=tags.count("buy_expected"),
        rejected=gate.stats["rejected"],
        panics=gate.stats["panics"],
        stopped_steps=scheduler.stats.safety_stops,
        executed_during_panic=during_panic,
        recovered=recovered,
        stuck_pointers=len(injector.active_pointers),
        scheduler_stats=scheduler.stats.as_dict(),
    )


def run_guard_scenario(config: GuardScenarioConfig = GuardScenarioConfig()) -> ScenarioResult:
    rng = random.Random(config.seed)
    injector = TouchInjector(_NullTransport(), max_apm=100_000, sleep=lambda _seconds: None)
    scheduler = GestureScheduler(injector, max_apm=1_000)
    controller = ReflexController(
        scheduler,
        latency_ms=config.latency_ms,
        hit_radius_px=config.hit_radius_px,
        screen_size=(float(WIDTH), float(HEIGHT)),
        hold_ms=45.0,
        min_interval_ms=200.0,
        min_samples=6,
    )
    gate = UrgencyGate(
        GUARD,
        horizon_ms=1000.0,
        urgent_score=0.7,
        min_speed_px_s=60.0,
        proximity_px=90.0,
    )
    policy = ReflexPolicy(gate, controller, walker=RecencyWalker())

    # One hit is enough to create a track; this scenario measures the policy's reaction, not the
    # tracker's confirmation policy.
    tracker = Tracker(min_hits=1, alpha=0.6, beta=0.6)

    frame_count = max(1, int(round(config.duration_s * config.fps)))
    recent: list[Frame] = []
    projectiles: list[Projectile] = []
    by_id: dict[int, Projectile] = {}
    next_spawn_ms = config.first_spawn_s * 1000.0
    next_id = 1000

    hits = 0
    misses = 0
    predictive_taps = 0
    delays: list[int] = []
    handled = 0

    image = np.zeros((HEIGHT, WIDTH, 3), dtype=np.uint8)

    for index in range(frame_count):
        now_ms = index * 1000.0 / config.fps

        while now_ms >= next_spawn_ms and next_spawn_ms < config.duration_s * 1000.0:
            projectile = _spawn(next_id, next_spawn_ms, index, rng)
            projectiles.append(projectile)
            by_id[next_id] = projectile
            next_id += 1
            next_spawn_ms += config.spawn_interval_s * 1000.0

        image[:] = 0
        oscillator_x, oscillator_y = oscillator_position(now_ms)
        _draw(image, oscillator_x, oscillator_y)
        detections = [
            Detection(x=oscillator_x - 5.0, y=oscillator_y - 5.0, width=10.0, height=10.0, area=100)
        ]
        for projectile in projectiles:
            if not projectile.alive:
                continue
            px, py = projectile.position_at(now_ms)
            if -20 <= px <= WIDTH + 20 and -20 <= py <= HEIGHT + 20:
                _draw(image, px, py)
                detections.append(
                    Detection(x=px - 5.0, y=py - 5.0, width=10.0, height=10.0, area=100)
                )

        recent.append(
            Frame(
                index=index,
                seq=index,
                timestamp_us=int(round(now_ms * 1000.0)),
                width=WIDTH,
                height=HEIGHT,
                channels=3,
                pixels=image.copy(),
                received_monotonic=now_ms / 1000.0,
            )
        )
        if len(recent) > 12:
            recent.pop(0)

        tracks = tracker.update(detections, now_ms)
        policy.tick(now_ms, tracks, frames=recent)
        scheduler.step(now_ms)

        executions = list(scheduler.executions)
        for execution in executions[handled:]:
            handled += 1
            if execution.reason != "interrupt":
                predictive_taps += 1
                continue
            # The tag is the tracker's id; projectiles are matched by where the tap was aimed.
            alive = [projectile for projectile in projectiles if projectile.alive]

            def distance(projectile: Projectile) -> float:
                px, py = projectile.position_at(execution.t_exec_ms)
                return math.hypot(execution.x - px, execution.y - py)

            if not alive:
                continue
            projectile = min(alive, key=distance)
            if distance(projectile) > 40.0:
                continue
            landing_x, landing_y = projectile.position_at(execution.t_exec_ms + config.latency_ms)
            if math.hypot(execution.x - landing_x, execution.y - landing_y) <= config.hit_radius_px:
                hits += 1
            else:
                misses += 1
            projectile.alive = False
            delays.append(index - projectile.spawn_frame)

    return ScenarioResult(
        frames=frame_count,
        projectiles=len(projectiles),
        interrupts=len(delays),
        interrupt_delays=delays,
        hits=hits,
        misses=misses,
        predictive_taps=predictive_taps,
        stuck_pointers=len(injector.active_pointers),
        policy_stats=policy.stats.as_dict(),
        scheduler_stats=scheduler.stats.as_dict(),
        controller_stats=controller.stats.as_dict(),
    )
