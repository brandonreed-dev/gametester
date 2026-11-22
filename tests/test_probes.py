"""Capability probes: marker frames, grounding accuracy, JSON shape (FR-9.3)."""
from __future__ import annotations

import json

import numpy as np
import pytest

from testerd.cognition.chat_model import ChatConfig, HttpGroundingModel
from testerd.cognition.contract import GroundingContract
from testerd.cognition.stub_server import StubModelServer
from testerd.probes.capabilities import GroundingProbe, JsonProbe, run_probes
from testerd.probes.marker import POINTS, marker_frame


def payload(x, y, action="tap"):
    return {"action": action, "target": {"x": x, "y": y, "label": "square"}, "confidence": 0.9}


class Scripted:
    def __init__(self, handler):
        self.handler = handler
        self.calls = 0

    def ground(self, frame, intent, repair=False):
        self.calls += 1
        return self.handler(self.calls, frame, intent)


class Sequence:
    def __init__(self, payloads):
        self.payloads = list(payloads)
        self.calls = 0

    def ground(self, frame, intent, repair=False):
        value = self.payloads[min(self.calls, len(self.payloads) - 1)]
        self.calls += 1
        if isinstance(value, Exception):
            raise value
        return value


def perfect(flip: bool = False, dx: float = 0.0):
    def handler(count, frame, intent):
        x, y = POINTS[(count - 1) % len(POINTS)]
        return payload(x + dx, (1.0 - y) if flip else y)

    return Scripted(handler)


# -- marker frames ------------------------------------------------------------------------------

def test_marker_frame_draws_a_bright_square_at_the_point():
    frame = marker_frame((0.25, 0.25))

    assert frame.shape == (270, 480, 3)
    assert frame.pixels[67, 120].tolist() == [240, 240, 240]  # (0.25*270, 0.25*480)
    assert frame.pixels[5, 5].tolist() == [24, 24, 24]


def test_marker_frame_keeps_the_square_inside_at_the_edges():
    for point in ((0.0, 0.0), (1.0, 1.0)):
        frame = marker_frame(point)
        assert frame.pixels.max() == 240
        assert (frame.pixels == 240).sum() >= 20 * 20


# -- grounding probe ----------------------------------------------------------------------------

def test_a_perfect_top_left_model_scores_full_marks():
    report = GroundingProbe(perfect()).run()

    assert report.accuracy == pytest.approx(1.0)
    assert report.coord_space == "top_left"
    assert report.mean_error_px == pytest.approx(0.0)
    assert report.verdict == "pass"
    assert report.samples == len(POINTS)


def test_a_bottom_left_model_is_detected_not_punished():
    report = GroundingProbe(perfect(flip=True)).run()

    assert report.coord_space == "bottom_left"
    assert report.accuracy == pytest.approx(1.0)


def test_a_systematic_offset_fails_the_probe():
    report = GroundingProbe(perfect(dx=0.1)).run()

    assert report.accuracy == pytest.approx(0.0)
    assert report.verdict == "fail"
    assert report.mean_error_px == pytest.approx(48.0, abs=1.0)


def test_refusals_and_errors_count_against_accuracy():
    refusals = Scripted(lambda count, frame, intent: {"action": "none", "confidence": 0.9})
    report = GroundingProbe(refusals).run()
    assert report.refusals == len(POINTS)
    assert report.accuracy == 0.0
    assert report.verdict == "fail"

    def boom(count, frame, intent):
        raise RuntimeError("offline")

    broken = GroundingProbe(Scripted(boom)).run()
    assert broken.errors == len(POINTS)
    assert broken.accuracy == 0.0


def test_a_partial_model_is_reported_as_weak():
    def handler(count, frame, intent):
        x, y = POINTS[(count - 1) % len(POINTS)]
        return payload(x if count <= 5 else x + 0.3, y)

    report = GroundingProbe(Scripted(handler)).run()

    assert report.accuracy == pytest.approx(5 / 9)
    assert report.verdict == "weak"
    # Two of the shifted points leave the frame (x > 1), which is an error, not a lucky miss.
    assert sum(1 for entry in report.per_point if entry["status"] == "ok") == 7
    assert report.errors == 2


# -- JSON probe ---------------------------------------------------------------------------------

def test_json_probe_counts_actionable_answers():
    model = Sequence([payload(0.5, 0.5)] * 5)
    report = JsonProbe(model, samples=5).run()

    assert report.json_validity == pytest.approx(1.0)
    assert report.action_rate == pytest.approx(1.0)
    assert report.refusal_rate == pytest.approx(0.0)
    assert report.verdict == "pass"


def test_refusals_are_valid_json_but_not_actionable():
    model = Sequence(
        [
            payload(0.5, 0.5),
            payload(0.5, 0.5),
            {"action": "none", "confidence": 0.9},
            {"action": "none", "confidence": 0.9},
        ]
    )
    report = JsonProbe(model, samples=4).run()

    assert report.json_validity == pytest.approx(1.0)
    assert report.action_rate == pytest.approx(0.5)
    assert report.refusal_rate == pytest.approx(0.5)


def test_malformed_answers_lower_json_validity():
    model = Sequence([payload(0.5, 0.5), {"action": "jump"}, RuntimeError("down")])
    report = JsonProbe(model, samples=4).run()

    assert report.json_validity == pytest.approx(0.25)
    assert report.errors == 3
    assert report.verdict == "fail"


# -- the run ------------------------------------------------------------------------------------

def test_run_probes_reports_the_worst_verdict_and_saves(tmp_path):
    model = perfect(dx=0.2)  # grounding fails, JSON is fine
    run = run_probes(model, name="bundle-x", samples=3)

    assert run.grounding.verdict == "fail"
    assert run.json_shape.verdict == "pass"
    assert run.verdict == "fail"

    saved = run.save(tmp_path / "probes")
    data = json.loads(saved.read_text(encoding="utf-8"))
    assert data["name"] == "bundle-x"
    assert data["grounding"]["verdict"] == "fail"
    assert data["json"]["verdict"] == "pass"


def test_probe_run_over_http_with_the_stub():
    responses = [json.dumps(payload(x, y)) for x, y in POINTS]
    responses.append(json.dumps(payload(0.5, 0.5)))
    with StubModelServer(responses) as server:
        model = HttpGroundingModel(
            GroundingContract.generic(), ChatConfig(url=server.url, timeout_s=5.0)
        )
        run = run_probes(model, name="stub", runtime="stub", samples=3)

    assert run.grounding.accuracy == pytest.approx(1.0)
    assert run.grounding.coord_space == "top_left"
    assert run.json_shape.json_validity == pytest.approx(1.0)
    assert run.verdict == "pass"

