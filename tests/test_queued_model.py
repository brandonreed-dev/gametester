"""Queued grounding model: the tier's model call becomes a ticket (FR-12.8)."""
from __future__ import annotations

import pytest

from testerd.cognition.contract import GroundingContract
from testerd.cognition.probe import MARKER_NORM
from testerd.cognition.queued_model import DecisionUnavailable, QueuedGroundingModel
from testerd.cognition.semantic import SemanticTier
from testerd.runtime.fake import FakeClock, FakeRuntime
from testerd.runtime.swap import Slot, SwapPolicy

FRAME = type("Frame", (), {"width": 480, "height": 270})()


class RecordingModel:
    def __init__(self, answer=None, fail: bool = False):
        self.answer = answer or {
            "action": "tap",
            "target": {"x": 0.5, "y": 0.5, "label": "continue"},
            "confidence": 0.9,
        }
        self.fail = fail
        self.calls: list[tuple] = []

    def ground(self, frame, intent, repair=False):
        self.calls.append((frame, intent, repair))
        if self.fail:
            raise RuntimeError("model exploded")
        return dict(self.answer)


def make(*, model=None, human_mode: bool = False):
    clock = FakeClock()
    runtime = FakeRuntime(clock)
    slot = Slot(
        runtime,
        SwapPolicy(health_timeout_s=3.0),
        clock=clock,
        sleeper=clock.sleep,
        human_mode=human_mode,
    )
    adapter = QueuedGroundingModel(model or RecordingModel(), slot, clock=clock)
    return clock, runtime, slot, adapter


def contract():
    return GroundingContract.from_dict(
        {
            "id": "queued-test",
            "coord_normalisation": "model_declared",
            "safety": {"min_confidence": 0.55, "forbid_actions_on": []},
            "repair": {"retries": 1},
        }
    )


def test_a_grounding_call_is_served_through_the_queue():
    _, _, _, adapter = make()
    adapter.swap("bundle-a")

    result = adapter.ground(FRAME, "press continue")

    assert result["action"] == "tap"
    assert adapter.last_ticket is not None
    assert adapter.last_ticket.status == "served"
    assert adapter.last_ticket.request == "ground"
    assert adapter.stats().served == 1


def test_the_payload_reaches_the_model_unchanged():
    model = RecordingModel()
    _, _, _, adapter = make(model=model)
    adapter.swap("bundle-a")

    adapter.ground(FRAME, "open map", repair=True)

    frame, intent, repair = model.calls[-1]
    assert frame is FRAME
    assert intent == "open map"
    assert repair is True


def test_a_down_slot_raises_and_keeps_the_ticket():
    _, runtime, slot, adapter = make()
    adapter.swap("bundle-a")
    runtime.broken.update({"bundle-b", "bundle-a"})
    adapter.swap("bundle-b")

    with pytest.raises(DecisionUnavailable) as caught:
        adapter.ground(FRAME, "press continue")

    assert caught.value.status == "queued"
    assert caught.value.ticket in adapter.queue.pending()
    assert not slot.serving


def test_a_parked_ticket_can_be_collected_after_the_slot_returns():
    _, runtime, _, adapter = make()
    adapter.swap("bundle-a")
    runtime.broken.update({"bundle-b", "bundle-a"})
    adapter.swap("bundle-b")
    ticket = adapter.submit(FRAME, "press continue")

    runtime.broken.clear()
    adapter.swap("bundle-a")
    adapter.queue.pump()

    assert ticket.status == "served"
    assert adapter.resolve(ticket)["action"] == "tap"


def test_a_failing_model_becomes_a_failed_ticket():
    _, _, _, adapter = make(model=RecordingModel(fail=True))
    adapter.swap("bundle-a")

    with pytest.raises(DecisionUnavailable) as caught:
        adapter.ground(FRAME, "press continue")

    assert caught.value.status == "failed"
    assert "RuntimeError" in caught.value.ticket.error


def test_calls_after_a_swap_are_tagged_with_the_new_generation():
    _, _, slot, adapter = make()
    adapter.swap("bundle-a")
    adapter.ground(FRAME, "first")

    adapter.swap("bundle-b")
    adapter.ground(FRAME, "second")

    assert slot.generation == 2
    assert adapter.last_ticket.served_generation == 2


# -- the tier does not know any of this happened ----------------------------------------------

def _marker() -> dict:
    x, y = MARKER_NORM
    return {
        "action": "tap",
        "target": {"x": x, "y": y, "label": "marker"},
        "confidence": 0.95,
    }


def test_the_semantic_tier_dispatches_through_the_queue():
    model = RecordingModel()
    responses = [_marker(), model.answer]

    def scripted(frame, intent, repair=False):
        model.calls.append((frame, intent, repair))
        return responses.pop(0)

    model.ground = scripted  # type: ignore[assignment]
    _, _, _, adapter = make(model=model)
    adapter.swap("bundle-a")
    dispatched: list = []

    tier = SemanticTier(adapter, contract(), dispatch=dispatched.append, probe_frame=FRAME)
    result = tier.run_once(FRAME, "press continue")

    assert result.status == "dispatched"
    assert dispatched
    assert adapter.stats().served == 2  # the coordinate probe plus the decision


def test_the_tier_abstains_instead_of_dispatching_when_the_slot_is_down():
    _, runtime, _, adapter = make()
    adapter.swap("bundle-a")
    runtime.broken.update({"bundle-b", "bundle-a"})
    adapter.swap("bundle-b")
    dispatched: list = []

    tier = SemanticTier(adapter, contract(), dispatch=dispatched.append, probe_frame=FRAME)
    result = tier.run_once(FRAME, "press continue")

    assert result.status == "abstained"
    assert dispatched == []
