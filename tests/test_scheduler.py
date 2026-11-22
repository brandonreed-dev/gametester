"""Gesture scheduler: deadlines, pointers, rate limits."""
from __future__ import annotations

import pytest

from testerd.device.input import TouchInjector
from testerd.motor.scheduler import PRIORITY_URGENT, GestureScheduler


class RecordingTransport:
    def __init__(self) -> None:
        self.batches: list[list] = []

    def send_touches(self, points, display: int = 0) -> None:
        self.batches.append(list(points))


class ExplodingTransport(RecordingTransport):
    def send_touches(self, points, display: int = 0) -> None:
        raise RuntimeError("transport is down")


def make_scheduler(transport=None, **kwargs):
    transport = transport or RecordingTransport()
    injector = TouchInjector(transport, max_apm=100_000, sleep=lambda _seconds: None)
    return GestureScheduler(injector, **kwargs), injector, transport


def test_tap_executes_at_its_deadline_not_before():
    scheduler, _, transport = make_scheduler()
    scheduler.schedule_tap(100.0, 200.0, execute_at_ms=100.0, hold_ms=0.0)

    assert scheduler.step(99.0) == 0
    assert scheduler.stats.executed == 0
    assert scheduler.step(100.0) == 1
    assert len(scheduler.executions) == 1
    execution = scheduler.executions[0]
    assert execution.t_exec_ms == 100.0
    assert execution.x == 100.0 and execution.y == 200.0
    assert len(transport.batches) == 2  # down + up


def test_a_pressed_pointer_is_not_reused():
    scheduler, injector, _ = make_scheduler()
    held = injector.press(1.0, 1.0)
    scheduler.schedule_tap(10.0, 10.0, 0.0, hold_ms=0.0)

    scheduler.step(0.0)
    assert scheduler.executions[0].pointer_id != held
    assert held in injector.active_pointers


def test_sequential_taps_reuse_the_lowest_free_pointer():
    scheduler, _, _ = make_scheduler()
    scheduler.schedule_tap(10.0, 10.0, 50.0, hold_ms=0.0)
    scheduler.schedule_tap(20.0, 20.0, 50.0, hold_ms=0.0)

    assert scheduler.step(50.0) == 2
    pointers = [execution.pointer_id for execution in scheduler.executions]
    assert pointers == [0, 0]
    assert scheduler.executions[1].slip_ms == 0.0


def test_pinned_pointer_is_never_allocated():
    scheduler, injector, _ = make_scheduler(pinned=(0,))
    scheduler.schedule_tap(10.0, 10.0, 50.0, hold_ms=0.0)

    scheduler.step(50.0)
    assert scheduler.executions[0].pointer_id != 0
    assert injector.active_pointers == {}


def test_late_tap_is_dropped_rather_than_queued():
    scheduler, _, _ = make_scheduler()
    scheduler.schedule_tap(10.0, 10.0, execute_at_ms=0.0, slip_ms=50.0)

    scheduler.step(100.0)
    assert scheduler.stats.missed == 1
    assert scheduler.stats.executed == 0
    assert scheduler.pending_count == 0


def test_slip_is_recorded_when_a_frame_runs_late():
    scheduler, _, _ = make_scheduler()
    scheduler.schedule_tap(10.0, 10.0, execute_at_ms=100.0, slip_ms=500.0)

    scheduler.step(133.0)
    assert scheduler.executions[0].t_exec_ms == 133.0
    assert scheduler.executions[0].slip_ms == pytest.approx(33.0)


def test_urgent_actions_preempt_normal_ones_due_at_the_same_time():
    scheduler, _, _ = make_scheduler()
    scheduler.schedule_tap(1.0, 1.0, 100.0, hold_ms=0.0, reason="normal")
    scheduler.schedule_tap(2.0, 2.0, 100.0, hold_ms=0.0, priority=PRIORITY_URGENT, reason="urgent")

    scheduler.step(100.0)
    assert [e.reason for e in scheduler.executions] == ["urgent", "normal"]


def test_apm_ceiling_delays_instead_of_dropping():
    scheduler, _, _ = make_scheduler(max_apm=2)
    for index in range(3):
        scheduler.schedule_tap(10.0, 10.0, 0.0, hold_ms=0.0, slip_ms=120_000.0)

    scheduler.step(100.0)
    assert scheduler.stats.executed == 2
    assert scheduler.stats.throttled == 1
    assert scheduler.pending_count == 1

    scheduler.step(61_000.0)
    assert scheduler.stats.executed == 3
    assert scheduler.pending_count == 0


def test_full_queue_drops_new_actions():
    scheduler, _, _ = make_scheduler(max_pending=1)
    assert scheduler.schedule_tap(1.0, 1.0, 0.0) is not None
    assert scheduler.schedule_tap(2.0, 2.0, 0.0) is None
    assert scheduler.stats.dropped == 1


def test_cancel_all_releases_a_pressed_pointer():
    scheduler, injector, _ = make_scheduler()
    pointer = injector.press(10.0, 20.0)
    assert pointer in injector.active_pointers

    scheduler.cancel_all()
    assert injector.active_pointers == {}


def test_transport_failure_does_not_leak_a_pointer():
    scheduler, injector, _ = make_scheduler(transport=ExplodingTransport())
    scheduler.schedule_tap(10.0, 10.0, 0.0, hold_ms=0.0)

    scheduler.step(0.0)
    assert scheduler.stats.failed == 1
    assert injector.active_pointers == {}
    assert scheduler.stats.executed == 0


def test_close_releases_everything():
    scheduler, injector, _ = make_scheduler()
    injector.press(1.0, 1.0)
    scheduler.schedule_tap(2.0, 2.0, 10_000.0)

    scheduler.close()
    assert injector.active_pointers == {}
    assert scheduler.pending_count == 0
