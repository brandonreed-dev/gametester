"""Safety gate (FR-4.6): forbidden regions, expectations, panic stop."""
from __future__ import annotations

import pytest

from testerd.device.input import TouchInjector
from testerd.motor.safety import ForbiddenRegion, SafetyGate
from testerd.motor.scheduler import GestureScheduler

BUY = ForbiddenRegion(330.0, 160.0, 390.0, 240.0, "buy_confirm")
BUY_POINT = (360.0, 200.0)
SAFE_POINT = (120.0, 200.0)


class RecordingTransport:
    def __init__(self) -> None:
        self.batches: list[list] = []

    def send_touches(self, points, display: int = 0) -> None:
        self.batches.append(list(points))


def make_scheduler(gate: SafetyGate):
    injector = TouchInjector(RecordingTransport(), max_apm=100_000, sleep=lambda _seconds: None)
    return GestureScheduler(injector, max_apm=10_000, safety=gate), injector


# -- decisions ------------------------------------------------------------------------------

def test_forbidden_region_rejects_and_safe_point_allows():
    gate = SafetyGate((BUY,))
    denied = gate.check(*BUY_POINT, now_ms=0.0)
    assert not denied.allowed
    assert denied.reason == "forbidden_region"
    assert denied.label == "buy_confirm"
    assert gate.check(*SAFE_POINT, now_ms=0.0).allowed


def test_region_edges_are_inclusive():
    gate = SafetyGate((BUY,))
    assert not gate.check(330.0, 160.0, 0.0).allowed
    assert not gate.check(390.0, 240.0, 0.0).allowed
    assert gate.check(329.9, 200.0, 0.0).allowed


def test_expectation_allows_exactly_one_action():
    gate = SafetyGate((BUY,))
    gate.expect("buy_confirm", now_ms=1_000.0, ttl_ms=500.0)

    assert gate.check(*BUY_POINT, now_ms=1_100.0).allowed
    assert not gate.check(*BUY_POINT, now_ms=1_200.0).allowed
    assert gate.stats["expected"] == 1


def test_expectation_expires():
    gate = SafetyGate((BUY,))
    gate.expect("buy_confirm", now_ms=0.0, ttl_ms=100.0)
    assert not gate.check(*BUY_POINT, now_ms=101.0).allowed


def test_expecting_an_unknown_label_is_rejected():
    with pytest.raises(KeyError):
        SafetyGate((BUY,)).expect("nope", now_ms=0.0)


def test_peek_does_not_consume_the_expectation():
    gate = SafetyGate((BUY,))
    gate.expect("buy_confirm", now_ms=0.0, ttl_ms=1_000.0)
    assert gate.peek(*BUY_POINT, now_ms=10.0).allowed
    assert gate.peek(*BUY_POINT, now_ms=20.0).allowed
    assert gate.check(*BUY_POINT, now_ms=30.0).allowed


# -- panic ----------------------------------------------------------------------------------

def test_crash_limit_trips_the_panic_stop():
    gate = SafetyGate(crash_limit=3, panic_cooldown_ms=10_000.0)
    assert not gate.record_crash(0.0)
    assert not gate.record_crash(10.0)
    assert gate.record_crash(20.0)
    assert gate.tripped
    assert gate.is_stopped(30.0)
    assert gate.check(*SAFE_POINT, now_ms=30.0).reason == "panic"


def test_panic_stop_clears_after_its_cooldown():
    gate = SafetyGate(crash_limit=1, panic_cooldown_ms=5_000.0)
    gate.record_crash(0.0)
    assert gate.is_stopped(4_999.0)
    assert not gate.is_stopped(5_000.0)
    assert gate.check(*SAFE_POINT, now_ms=5_000.0).allowed


def test_crashes_outside_the_window_do_not_trip():
    gate = SafetyGate(crash_limit=3, crash_window_ms=1_000.0)
    gate.record_crash(0.0)
    gate.record_crash(500.0)
    assert not gate.record_crash(1_600.0)  # only the last one is inside the window
    assert not gate.tripped


def test_clear_panic_resets_immediately():
    gate = SafetyGate(crash_limit=1)
    gate.record_crash(0.0)
    gate.clear_panic()
    assert gate.check(*SAFE_POINT, now_ms=1.0).allowed


def test_drag_paths_are_checked_end_to_end():
    gate = SafetyGate((BUY,))
    decision = gate.check_path([(100.0, 200.0), (200.0, 200.0), (360.0, 200.0)], now_ms=0.0)
    assert not decision.allowed
    assert decision.label == "buy_confirm"


# -- scheduler integration ------------------------------------------------------------------

def test_scheduler_refuses_a_forbidden_tap():
    gate = SafetyGate((BUY,))
    scheduler, _ = make_scheduler(gate)

    assert scheduler.schedule_tap(*BUY_POINT, execute_at_ms=0.0, hold_ms=0.0) is None
    assert scheduler.stats.rejected_safety == 1
    assert scheduler.step(0.0) == 0


def test_scheduler_executes_an_expected_forbidden_tap():
    gate = SafetyGate((BUY,))
    scheduler, _ = make_scheduler(gate)
    gate.expect("buy_confirm", now_ms=0.0)

    action_id = scheduler.schedule_tap(*BUY_POINT, execute_at_ms=0.0, hold_ms=0.0)
    assert action_id is not None
    assert scheduler.step(0.0) == 1
    assert scheduler.executions[0].x == 360.0


def test_panic_after_scheduling_revokes_the_authorized_tap():
    gate = SafetyGate((BUY,), crash_limit=1)
    scheduler, _ = make_scheduler(gate)
    gate.expect("buy_confirm", now_ms=0.0)
    scheduler.schedule_tap(*BUY_POINT, execute_at_ms=100.0, hold_ms=0.0)

    gate.record_crash(50.0)
    assert scheduler.step(100.0) == 0
    assert scheduler.stats.safety_stops == 1


def test_panic_stop_releases_pressed_pointers():
    gate = SafetyGate(crash_limit=1)
    scheduler, injector = make_scheduler(gate)
    injector.press(10.0, 10.0)
    gate.record_crash(0.0)

    scheduler.step(10.0)
    assert injector.active_pointers == {}
