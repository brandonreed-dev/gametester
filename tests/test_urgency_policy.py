"""Urgency gate, recency-first walk and the per-frame policy."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from testerd.device.input import TouchInjector
from testerd.motor.policy import ReflexPolicy
from testerd.motor.scheduler import GestureScheduler
from testerd.motor.urgency import GuardRegion, UrgencyGate, time_to_enter

GUARD = GuardRegion(500.0, 380.0, 600.0, 440.0)


class RecordingTransport:
    def __init__(self) -> None:
        self.batches: list[list] = []

    def send_touches(self, points, display: int = 0) -> None:
        self.batches.append(list(points))


class FakeController:
    def __init__(self, scheduler) -> None:
        self.scheduler = scheduler
        self.latency_ms = 45.0
        self.filter_lag_ms = 0.0
        self.hit_radius_px = 14.0
        self.screen_size = (1080.0, 2400.0)
        self.horizon_ms = 900.0
        self.timing_sigma_ms = 12.0
        self.calls: list[tuple[float, float | None]] = []
        self.result = None

    def update(self, now_ms, tracks, since_ms=None):
        self.calls.append((now_ms, since_ms))
        return self.result

    def latency_at(self, now_ms):
        return self.latency_ms


def track(track_id=1, x=100.0, y=400.0, vx=0.0, vy=0.0, confirmed=True):
    return SimpleNamespace(
        id=track_id,
        x=x,
        y=y,
        vx=vx,
        vy=vy,
        speed=(vx * vx + vy * vy) ** 0.5,
        radius=8.0,
        confirmed=confirmed,
    )


def make_policy(**kwargs):
    transport = RecordingTransport()
    injector = TouchInjector(transport, max_apm=100_000, sleep=lambda _seconds: None)
    scheduler = GestureScheduler(injector, max_apm=1_000)
    controller = FakeController(scheduler)
    policy = ReflexPolicy(kwargs.pop("gate", UrgencyGate(GUARD)), controller, **kwargs)
    return policy, controller, scheduler, injector, transport


# -- geometry ------------------------------------------------------------------------------

def test_time_to_enter_is_exact_for_a_ray():
    assert time_to_enter(0.0, 400.0, 1000.0, 0.0, GUARD) == pytest.approx(0.5)
    assert time_to_enter(550.0, 400.0, 0.0, 100.0, GUARD) == 0.0
    assert time_to_enter(0.0, 400.0, -1000.0, 0.0, GUARD) is None
    assert time_to_enter(0.0, 0.0, 1000.0, 0.0, GUARD) is None


def test_time_to_enter_handles_parallel_and_diagonal_motion():
    # Travelling parallel to the guard but outside it: never enters.
    assert time_to_enter(0.0, 100.0, 1000.0, 0.0, GUARD) is None
    # Both axes must be inside: x arrives at 0.5 s, y at 0.4 s.
    assert time_to_enter(400.0, 300.0, 200.0, 200.0, GUARD) == pytest.approx(0.5)


# -- gate ----------------------------------------------------------------------------------

def test_gate_is_not_urgent_beyond_the_window():
    gate = UrgencyGate(GUARD)
    decision = gate.evaluate([track(x=0.0, vx=1000.0)])  # 500 ms away
    assert not decision.urgent
    assert decision.threat is not None
    assert decision.threat.tti_ms == pytest.approx(500.0)
    assert decision.threat.score == pytest.approx(0.5)


def test_gate_is_urgent_inside_the_window():
    gate = UrgencyGate(GUARD)
    decision = gate.evaluate([track(x=300.0, vx=1000.0)])  # 200 ms away
    assert decision.urgent
    assert decision.track_id == 1
    assert decision.threat.score == pytest.approx(0.8)


def test_gate_ignores_slow_and_unconfirmed_tracks():
    gate = UrgencyGate(GUARD)
    assert not gate.evaluate([track(x=300.0, vx=10.0)]).urgent
    assert not gate.evaluate([track(x=300.0, vx=1000.0, confirmed=False)]).urgent


def test_gate_picks_the_soonest_threat():
    gate = UrgencyGate(GUARD)
    decision = gate.evaluate(
        [
            track(track_id=1, x=0.0, vx=1000.0),    # 500 ms
            track(track_id=2, x=400.0, vx=1000.0),  # 100 ms
        ]
    )
    assert decision.urgent
    assert decision.track_id == 2


def test_gate_proximity_covers_unknown_velocity():
    near = track(x=540.0, y=400.0, vx=0.0, vy=0.0)
    assert not UrgencyGate(GUARD).evaluate([near]).urgent
    decision = UrgencyGate(GUARD, proximity_px=90.0).evaluate([near])
    assert decision.urgent
    assert decision.threat.reason == "proximity_unknown_velocity"


# -- policy --------------------------------------------------------------------------------

def test_policy_interrupts_and_aborts_the_tick():
    policy, controller, scheduler, _, _ = make_policy()
    projectile = track(track_id=3, x=300.0, y=400.0, vx=1000.0)

    decision = policy.tick(100.0, [projectile])

    assert decision.kind == "interrupt"
    assert decision.urgent and decision.acted
    assert decision.target_id == 3
    assert controller.calls == []  # the tick was cut short
    assert scheduler.pending_count == 1
    assert scheduler.pending[0].priority >= 10


def test_interrupt_aims_at_the_lead_point():
    policy, _, scheduler, _, _ = make_policy()
    projectile = track(x=300.0, y=400.0, vx=1000.0)

    policy.tick(0.0, [projectile])

    pending = scheduler.pending[0]
    assert pending.x == pytest.approx(300.0 + 1000.0 * 0.045)
    assert pending.y == pytest.approx(400.0)


def test_interrupts_are_rate_limited_per_target():
    policy, _, scheduler, _, _ = make_policy()
    projectile = track(track_id=4, x=300.0, y=400.0, vx=1000.0)

    first = policy.tick(0.0, [projectile])
    second = policy.tick(33.0, [projectile])

    assert first.acted
    assert not second.acted
    assert second.reason == "cooldown"
    assert scheduler.pending_count == 1


def test_policy_defers_when_the_walker_finds_no_onset():
    class NoChangeWalker:
        def find_onset(self, frames):
            return SimpleNamespace(found=False, index=None, t_ms=None, reason="no_change")

    policy, controller, _, _, _ = make_policy(walker=NoChangeWalker())
    decision = policy.tick(100.0, [track()], frames=[object()])

    assert decision.kind == "defer"
    assert decision.reason == "no_change"
    assert controller.calls == []


def test_policy_passes_the_onset_to_the_controller():
    class Walker:
        def find_onset(self, frames):
            return SimpleNamespace(found=True, index=2, t_ms=1234.0, reason="found")

    policy, controller, _, _, _ = make_policy(walker=Walker())
    controller.result = SimpleNamespace(
        solution=SimpleNamespace(reason="lead"), target_id=9, action_id=44
    )
    decision = policy.tick(1300.0, [track()], frames=[object()])

    assert decision.kind == "predictive"
    assert decision.target_id == 9
    assert decision.onset_t_ms == 1234.0
    assert controller.calls == [(1300.0, 1234.0)]


def test_policy_reports_idle_when_the_controller_declines():
    policy, controller, _, _, _ = make_policy()
    decision = policy.tick(100.0, [track()])
    assert decision.kind == "idle"
    assert not decision.acted
    assert controller.calls == [(100.0, None)]


def test_blind_interrupt_is_skipped_when_latency_makes_it_unreliable():
    gate = UrgencyGate(GUARD, proximity_px=90.0)
    policy, _, scheduler, _, _ = make_policy(gate=gate)
    policy.controller.latency_ms = 120.0
    near = track(x=540.0, y=400.0, vx=0.0, vy=0.0)  # proximity, velocity not yet estimated

    decision = policy.tick(0.0, [near])

    assert decision.kind == "interrupt"
    assert decision.reason == "velocity_pending"
    assert not decision.acted
    assert scheduler.pending_count == 0
    assert policy.stats.velocity_pending == 1


def test_blind_interrupt_fires_when_latency_is_short():
    gate = UrgencyGate(GUARD, proximity_px=90.0)
    policy, _, scheduler, _, _ = make_policy(gate=gate)
    near = track(x=540.0, y=400.0, vx=0.0, vy=0.0)

    decision = policy.tick(0.0, [near])

    assert decision.reason == "tti"
    assert decision.acted
    assert scheduler.pending_count == 1
