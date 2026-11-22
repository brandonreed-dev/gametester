"""Semantic tier: propose → ground → verify (FR-5.4, FR-5.5, FR-5.1)."""
from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from testerd.cognition.contract import GroundingContract
from testerd.cognition.probe import MARKER_NORM
from testerd.cognition.semantic import SemanticTier

FRAME = SimpleNamespace(width=480, height=270)


class ScriptedModel:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls: list[tuple[str, bool]] = []

    def ground(self, frame, intent, repair=False):
        self.calls.append((intent, repair))
        if not self.responses:
            return {"action": "none", "confidence": 0.0}
        response = self.responses.pop(0)
        return response(frame, intent, repair) if callable(response) else response


def marker(space: str = "top_left") -> dict:
    x, y = MARKER_NORM
    return {
        "action": "tap",
        "target": {"x": x, "y": y if space == "top_left" else 1.0 - y, "label": "marker"},
        "confidence": 0.95,
    }


def tap(x=0.5, y=0.5, confidence=0.9, label="continue", space="top_left", action="tap"):
    return {
        "action": action,
        "target": {"x": x, "y": y if space == "top_left" else 1.0 - y, "label": label},
        "confidence": confidence,
    }


def contract(coord="model_declared", min_confidence=0.55, retries=1, forbid=("purchase_confirm",)):
    data = {"id": "test-contract"}
    if coord == "model_declared":
        data["coord_normalisation"] = "model_declared"
    else:
        data["coord_space"] = coord
    data["safety"] = {"min_confidence": min_confidence, "forbid_actions_on": list(forbid)}
    data["repair"] = {"retries": retries}
    return GroundingContract.from_dict(data)


def make_tier(responses, coord="model_declared", space="top_left", **kwargs):
    dispatched = []
    model = ScriptedModel([marker(space)] + list(responses))
    tier = SemanticTier(
        model,
        contract(coord, **kwargs),
        dispatch=dispatched.append,
        probe_frame=FRAME,
    )
    return tier, model, dispatched


# -- the happy path ---------------------------------------------------------------------------

def test_dispatches_a_confident_grounding():
    tier, model, dispatched = make_tier([tap(0.5, 0.5, 0.9)])

    result = tier.run_once(FRAME, "press continue")

    assert result.dispatched
    assert result.attempts == 1
    assert len(dispatched) == 1
    assert dispatched[0].x == pytest.approx(240.0)
    assert dispatched[0].y == pytest.approx(135.0)
    assert model.calls == [("the small calibration marker", False), ("press continue", False)]
    assert tier.space == "top_left"


def test_low_confidence_abstains_and_asks_for_another_frame():
    tier, _, dispatched = make_tier([tap(confidence=0.4)])

    result = tier.run_once(FRAME, "press continue")

    assert result.status == "abstained"
    assert result.reason == "low_confidence"
    assert result.needs_frame
    assert dispatched == []


def test_forbidden_label_abstains_even_at_full_confidence():
    tier, _, dispatched = make_tier([tap(confidence=0.99, label="purchase_confirm")])

    result = tier.run_once(FRAME, "confirm purchase")

    assert result.status == "abstained"
    assert result.reason == "forbidden_target"
    assert dispatched == []


def test_model_abstention_is_reported_as_no_target():
    tier, _, dispatched = make_tier([{"action": "none", "confidence": 0.9}])

    result = tier.run_once(FRAME, "find the treasure")

    assert result.status == "no_target"
    assert dispatched == []
    assert tier.stats.no_target == 1


# -- repair (FR-5.6) --------------------------------------------------------------------------

def test_one_repair_recovers_a_malformed_answer():
    tier, model, dispatched = make_tier([tap(x=1.4), tap(0.4, 0.4)])

    result = tier.run_once(FRAME, "press continue")

    assert result.dispatched
    assert result.attempts == 2
    assert tier.stats.parse_repairs == 1
    assert model.calls[-1] == ("press continue", True)
    assert dispatched[0].x == pytest.approx(192.0)


def test_repair_is_attempted_once_then_abstains():
    tier, model, dispatched = make_tier([tap(x=1.4), tap(y=-1.0)])

    result = tier.run_once(FRAME, "press continue")

    assert result.status == "abstained"
    assert result.reason.startswith("parse_failed")
    assert result.attempts == 2
    assert dispatched == []
    assert len(model.calls) == 3  # probe + first attempt + one repair


def test_retries_zero_means_no_repair():
    tier, model, _ = make_tier([tap(x=1.4)], retries=0)

    result = tier.run_once(FRAME, "press continue")

    assert result.status == "abstained"
    assert result.attempts == 1
    assert len(model.calls) == 2  # probe + the single attempt


# -- coordinate conventions (FR-5.3, FR-5.4) ----------------------------------------------------

def test_inverted_contract_dispatches_nothing():
    # The contract claims top-left; the model actually answers bottom-left.
    tier, _, dispatched = make_tier([tap(0.5, 0.25, space="bottom_left")], coord="top_left", space="bottom_left")

    result = tier.run_once(FRAME, "press continue")

    assert result.status == "abstained"
    assert result.reason == "contract_mismatch:top_left!=bottom_left"
    assert dispatched == []
    assert tier.space is None
    assert tier.stats.probe_failures == 1


def test_model_declared_corrects_a_bottom_left_model():
    # The model answers in bottom-left coordinates: y = 0.25 means a quarter up from the bottom.
    tier, _, dispatched = make_tier([tap(0.5, 0.25)], coord="model_declared", space="bottom_left")

    result = tier.run_once(FRAME, "press continue")

    assert result.dispatched
    assert tier.space == "bottom_left"
    # 0.25 from the bottom is 0.75 from the top: 202.5 px, not 67.5.
    assert dispatched[0].y == pytest.approx(202.5)


def test_probe_failure_abstains_before_asking_for_a_target():
    model = ScriptedModel([{"action": "none", "confidence": 0.9}])
    tier = SemanticTier(model, contract(), dispatch=lambda action: None, probe_frame=FRAME)

    result = tier.run_once(FRAME, "press continue")

    assert result.status == "abstained"
    assert result.reason == "probe_no_target"
    assert len(model.calls) == 1  # only the probe ran


def test_model_declared_without_a_probe_frame_refuses():
    model = ScriptedModel([tap()])
    tier = SemanticTier(model, contract(), dispatch=lambda action: None, probe_frame=None)

    result = tier.run_once(FRAME, "press continue")

    assert result.status == "abstained"
    assert result.reason == "no_probe_frame"
    assert model.calls == []


def test_pinned_contract_is_trusted_when_no_probe_frame_exists():
    model = ScriptedModel([tap(0.5, 0.5)])
    dispatched = []
    tier = SemanticTier(
        model, contract("top_left"), dispatch=dispatched.append, probe_frame=None
    )

    result = tier.run_once(FRAME, "press continue")

    assert result.dispatched
    assert len(dispatched) == 1


# -- dispatch and verification ---------------------------------------------------------------

def test_verification_failure_is_recorded_but_the_action_was_sent():
    dispatched = []
    model = ScriptedModel([marker(), tap()])
    tier = SemanticTier(
        model,
        contract(),
        dispatch=dispatched.append,
        verify=lambda action, frame: False,
        probe_frame=FRAME,
    )

    result = tier.run_once(FRAME, "press continue")

    assert result.dispatched
    assert result.verification is False
    assert len(dispatched) == 1


def test_a_raising_dispatcher_abstains():
    def boom(action):
        raise RuntimeError("transport down")

    model = ScriptedModel([marker(), tap()])
    tier = SemanticTier(model, contract(), dispatch=boom, probe_frame=FRAME)

    result = tier.run_once(FRAME, "press continue")

    assert result.status == "abstained"
    assert result.reason == "dispatch_error:RuntimeError"


def test_no_dispatcher_configured_abstains():
    tier, _, _ = make_tier([tap()])
    tier._dispatch = None

    result = tier.run_once(FRAME, "press continue")

    assert result.reason == "no_dispatch"


# -- latest-wins queue (FR-5.1) ---------------------------------------------------------------

def test_latest_submission_wins_and_earlier_ones_are_replaced():
    def by_intent(frame, intent, repair=False):
        value = {"A": 0.1, "B": 0.2, "C": 0.3}.get(intent, 0.5)
        return tap(value, 0.5)

    dispatched = []
    model = ScriptedModel([marker(), by_intent])
    tier = SemanticTier(model, contract(), dispatch=dispatched.append, probe_frame=FRAME)

    tier.submit(FRAME, "A")
    tier.submit(FRAME, "B")
    tier.submit(FRAME, "C")
    assert tier.stats.replaced == 2

    result = tier.process_pending()

    assert result is not None and result.dispatched
    assert dispatched[0].normalized[0] == pytest.approx(0.3)
    assert model.calls[-1][0] == "C"


def test_submit_does_not_block_on_a_slow_model():
    class SlowModel:
        def __init__(self, delay: float):
            self.delay = delay

        def ground(self, frame, intent, repair=False):
            time.sleep(self.delay)
            if "calibration marker" in intent:
                return marker()
            return tap()

    dispatched = []
    tier = SemanticTier(
        SlowModel(0.15), contract(), dispatch=dispatched.append, probe_frame=FRAME
    )
    tier.start()
    try:
        started = time.perf_counter()
        tier.submit(FRAME, "press continue")
        elapsed = time.perf_counter() - started

        deadline = time.perf_counter() + 2.0
        while tier.stats.processed == 0 and time.perf_counter() < deadline:
            time.sleep(0.01)
    finally:
        tier.stop(timeout=5.0)

    assert elapsed < 0.10  # the model needs 0.15 s per call; submit must not wait for it
    assert tier.stats.processed == 1
    assert len(dispatched) == 1


def test_context_manager_stops_the_worker():
    tier, _, _ = make_tier([tap()])
    with tier:
        assert tier._thread is not None
    assert tier._thread is None

