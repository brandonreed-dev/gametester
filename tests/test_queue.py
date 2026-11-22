"""Decision queue: parked across a swap, never dropped, tagged with the serving generation (FR-12.8)."""
from __future__ import annotations

import pytest

from testerd.runtime.fake import FakeClock, FakeRuntime
from testerd.runtime.queue import DecisionQueue
from testerd.runtime.scenario import (
    BOOTSTRAP,
    TARGET,
    queue_expectations_met,
    run_queue_scenario,
)
from testerd.runtime.swap import Slot, SwapPolicy


def make(*, human_mode: bool = False, broken=()):
    clock = FakeClock()
    runtime = FakeRuntime(clock, broken=broken)
    slot = Slot(
        runtime,
        SwapPolicy(health_timeout_s=3.0),
        clock=clock,
        sleeper=clock.sleep,
        human_mode=human_mode,
    )
    calls: list[tuple] = []

    def handler(request, payload, generation):
        calls.append((request, dict(payload), generation))
        if request == "boom":
            raise RuntimeError("model failed")
        return f"{request}@{generation}"

    queue = DecisionQueue(slot, handler, clock=clock)
    return clock, runtime, slot, queue, calls


def test_a_decision_is_served_at_once_when_the_slot_is_up():
    _, _, slot, queue, _ = make()
    queue.swap(BOOTSTRAP)
    ticket = queue.submit("ground", {"intent": "continue"})

    assert ticket.status == "served"
    assert ticket.served_generation == slot.generation == 1
    assert ticket.waited_ms == 0.0
    assert ticket.result == "ground@1"
    assert not ticket.parked


def test_a_decision_during_a_swap_waits_and_runs_on_the_new_model():
    _, _, slot, queue, _ = make()
    queue.swap(BOOTSTRAP)
    _, parked = queue.swap(TARGET, inflight=["ground"])

    ticket = parked[0]
    assert ticket.parked
    assert ticket.status == "served"
    assert ticket.served_generation == slot.generation == 2
    assert ticket.waited_ms == pytest.approx(1_000.0)
    assert ticket.result == "ground@2"


def test_parked_decisions_replay_in_order():
    _, _, _, queue, calls = make()
    queue.swap(BOOTSTRAP)
    queue.swap(TARGET, inflight=["first", "second", "third"])

    assert [request for request, _, _ in calls] == ["first", "second", "third"]


def test_stats_never_report_a_drop():
    _, _, _, queue, _ = make()
    queue.swap(BOOTSTRAP)
    queue.submit("a")
    queue.swap(TARGET, inflight=["b", "c"])

    stats = queue.stats()
    assert stats.dropped == 0
    assert stats.submitted == 3 == stats.served
    assert stats.deferred == 2
    assert stats.pending == 0


def test_a_failed_swap_still_answers_every_decision():
    _, runtime, slot, queue, _ = make(broken=("qwen3-vl-2b",))
    queue.swap(BOOTSTRAP)
    result, parked = queue.swap("qwen3-vl-2b", inflight=["ground"])

    assert result.status == "rolled_back"
    assert slot.generation == 1
    assert parked[0].served_generation == 1  # the model that is actually serving
    assert parked[0].waited_ms > 4_000.0


def test_a_dead_slot_leaves_decisions_pending_not_lost():
    _, runtime, slot, queue, _ = make()
    queue.swap(BOOTSTRAP)
    runtime.broken.update({"qwen3-vl-2b", BOOTSTRAP})
    result, _ = queue.swap("qwen3-vl-2b", inflight=["a", "b"])
    held = queue.submit("c")

    assert result.status == "failed" and not slot.serving
    assert held.status == "queued" and held.parked
    stats = queue.stats()
    assert stats.pending == 3
    assert [ticket.ticket_id for ticket in queue.pending()] == [1, 2, 3]
    assert stats.dropped == 0


def test_pump_serves_nothing_while_the_slot_is_down():
    _, runtime, slot, queue, _ = make()
    queue.swap(BOOTSTRAP)
    runtime.broken.update({"qwen3-vl-2b", BOOTSTRAP})
    queue.swap("qwen3-vl-2b", inflight=["a"])

    assert queue.pump() == []
    assert queue.stats().pending == 1


def test_a_failing_handler_is_recorded_and_does_not_wedge_the_queue():
    _, _, _, queue, _ = make()
    queue.swap(BOOTSTRAP)

    failed = queue.submit("boom")
    after = queue.submit("fine")

    assert failed.status == "failed"
    assert "RuntimeError" in failed.error
    assert after.status == "served"
    assert queue.stats().failed == 1


def test_a_refused_swap_does_not_strand_parked_decisions():
    _, _, slot, queue, _ = make(human_mode=True)
    queue.swap(BOOTSTRAP)
    result, parked = queue.swap(TARGET, mid_episode=True, inflight=["ground"])

    assert result.status == "refused"
    assert parked[0].status == "served"
    assert parked[0].served_generation == slot.generation == 1


@pytest.mark.parametrize("mode", ["swap", "broken", "down"])
def test_the_scenario_meets_its_expectations(mode):
    scenario = run_queue_scenario(mode)

    assert queue_expectations_met(scenario)
    assert scenario.stats.dropped == 0
    assert "dropped 0" in scenario.summary()


def test_an_unknown_mode_is_rejected():
    with pytest.raises(ValueError):
        run_queue_scenario("turbo")


def test_cli_exit_codes():
    from testerd.cli import main

    assert main(["sim-queue"]) == 0
    assert main(["sim-queue", "--broken"]) == 0
    assert main(["sim-queue", "--down"]) == 0
