"""Grounding parse, contracts and the coordinate probe (FR-5.3, FR-5.6)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from testerd.cognition.contract import GENERIC_PATH, GroundingContract
from testerd.cognition.grounding import NoTarget, ParseError, parse_output, to_pixels
from testerd.cognition.probe import MARKER_NORM, CoordinateProbe

FRAME = SimpleNamespace(width=480, height=270)


def tap_payload(x=0.5, y=0.5, confidence=0.9, label="continue", action="tap"):
    return {
        "action": action,
        "target": {"x": x, "y": y, "label": label},
        "confidence": confidence,
    }


def test_a_missing_confidence_is_named_not_guessed():
    payload = {"action": "tap", "target": {"x": 0.5, "y": 0.5, "label": "square"}}

    with pytest.raises(ParseError, match="confidence_missing"):
        parse_output(payload, FRAME, "top_left", require_target=True)


def test_confidence_must_still_be_a_number_in_range():
    with pytest.raises(ParseError, match="confidence_not_a_number"):
        parse_output(tap_payload(confidence="high"), FRAME, "top_left")


# -- contracts --------------------------------------------------------------------------------

def test_generic_contract_loads_the_shipped_file():
    contract = GroundingContract.generic()
    assert contract.id == "generic-grounding"
    assert contract.coord_mode == "model_declared"
    assert contract.pinned_space is None
    assert contract.min_confidence == pytest.approx(0.55)
    assert contract.repair_retries == 1
    assert "purchase_confirm" in contract.forbid_labels
    assert contract.require_target is True


def test_contract_loader_matches_generic():
    assert GroundingContract.load(GENERIC_PATH) == GroundingContract.generic()


def test_partial_contract_inherits_the_generic_defaults():
    contract = GroundingContract.from_dict({"id": "family"})
    assert contract.id == "family"
    assert contract.min_confidence == pytest.approx(0.55)
    assert contract.repair_retries == 1


def test_contract_overrides_safety_and_repair():
    contract = GroundingContract.from_dict(
        {
            "id": "strict",
            "coord_space": "bottom_left",
            "safety": {"min_confidence": 0.8, "forbid_actions_on": ["delete_save"]},
            "repair": {"retries": 0},
        }
    )
    assert contract.pinned_space == "bottom_left"
    assert contract.min_confidence == pytest.approx(0.8)
    assert contract.repair_retries == 0
    assert contract.forbid_labels == ("delete_save",)


def test_unknown_coordinate_convention_is_rejected():
    with pytest.raises(ValueError):
        GroundingContract.from_dict({"coord_normalisation": "screen_space"})


def test_invalid_safety_values_are_rejected():
    with pytest.raises(ValueError):
        GroundingContract.from_dict({"safety": {"min_confidence": 1.5}})
    with pytest.raises(ValueError):
        GroundingContract.from_dict({"repair": {"retries": -1}})


def test_missing_family_contract_falls_back_to_generic():
    assert GroundingContract.for_model("no-such-family") == GroundingContract.generic()


# -- grounding --------------------------------------------------------------------------------

def test_parse_returns_pixels_and_keeps_normalised_coordinates():
    action = parse_output(tap_payload(0.25, 0.5), FRAME, "top_left")
    assert action.kind == "tap"
    assert action.x == pytest.approx(120.0)
    assert action.y == pytest.approx(135.0)
    assert action.normalized == pytest.approx((0.25, 0.5))
    assert action.label == "continue"
    assert action.space == "top_left"


def test_bottom_left_space_flips_the_y_axis():
    action = parse_output(tap_payload(0.5, 0.25), FRAME, "bottom_left")
    assert action.y == pytest.approx(0.75 * 270)


def test_to_pixels_is_exact_at_the_corners():
    assert to_pixels(0.0, 0.0, 480, 270, "top_left") == (0.0, 0.0)
    assert to_pixels(1.0, 1.0, 480, 270, "top_left") == (480.0, 270.0)
    assert to_pixels(0.0, 0.0, 480, 270, "bottom_left") == (0.0, 270.0)


def test_out_of_range_coordinates_fail_instead_of_clamping():
    with pytest.raises(ParseError, match="x_out_of_range"):
        parse_output(tap_payload(x=1.4), FRAME, "top_left")
    with pytest.raises(ParseError, match="y_out_of_range"):
        parse_output(tap_payload(y=-0.01), FRAME, "top_left")


def test_missing_target_is_a_parse_error_for_actions():
    payload = {"action": "tap", "confidence": 0.9}
    with pytest.raises(ParseError, match="missing_target"):
        parse_output(payload, FRAME, "top_left")
    with pytest.raises(NoTarget):
        parse_output(payload, FRAME, "top_left", require_target=False)


def test_action_none_is_a_legitimate_abstention():
    with pytest.raises(NoTarget):
        parse_output({"action": "none", "confidence": 0.9}, FRAME, "top_left")


def test_unknown_action_and_bad_confidence_are_parse_errors():
    with pytest.raises(ParseError, match="unknown_action"):
        parse_output({"action": "jump", "confidence": 0.9}, FRAME, "top_left")
    with pytest.raises(ParseError, match="confidence_not_a_number"):
        parse_output(
            {"action": "tap", "target": {"x": 0.5, "y": 0.5}, "confidence": True},
            FRAME,
            "top_left",
        )
    with pytest.raises(ParseError, match="confidence_out_of_range"):
        parse_output(tap_payload(confidence=1.2), FRAME, "top_left")


def test_labels_are_trimmed_and_bounded():
    action = parse_output(tap_payload(label="  ok  "), FRAME, "top_left")
    assert action.label == "ok"
    long_label = parse_output(tap_payload(label="x" * 200), FRAME, "top_left")
    assert len(long_label.label) == 64


# -- coordinate probe -------------------------------------------------------------------------

class FixedModel:
    def __init__(self, payload):
        self.payload = payload
        self.calls = 0

    def ground(self, frame, intent, repair=False):
        self.calls += 1
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


def marker_payload(space: str) -> dict:
    x, y = MARKER_NORM
    return {
        "action": "tap",
        "target": {"x": x, "y": y if space == "top_left" else 1.0 - y, "label": "marker"},
        "confidence": 0.95,
    }


def test_probe_identifies_top_left():
    result = CoordinateProbe(FixedModel(marker_payload("top_left")), FRAME).run()
    assert result.ok
    assert result.observed == "top_left"
    assert result.error_px < 1.0


def test_probe_identifies_bottom_left():
    result = CoordinateProbe(FixedModel(marker_payload("bottom_left")), FRAME).run()
    assert result.ok
    assert result.observed == "bottom_left"


def test_probe_reports_inconclusive_when_the_marker_is_missed():
    result = CoordinateProbe(FixedModel(tap_payload(0.9, 0.9)), FRAME).run()
    assert not result.ok
    assert result.reason == "probe_inconclusive"
    assert result.error_px > 10.0


def test_probe_handles_missing_and_out_of_range_answers():
    assert CoordinateProbe(FixedModel({"action": "none"}), FRAME).run().reason == "probe_no_target"
    out_of_range = FixedModel({"action": "tap", "target": {"x": 1.5, "y": 0.2}})
    assert CoordinateProbe(out_of_range, FRAME).run().reason == "probe_out_of_range"
    assert (
        CoordinateProbe(FixedModel(RuntimeError("model down")), FRAME).run().reason
        == "probe_model_error"
    )


def test_probe_is_not_fooled_by_a_centred_marker():
    # The probe marker is deliberately off-diagonal; a centred one would be ambiguous.
    x, y = MARKER_NORM
    assert x != y
