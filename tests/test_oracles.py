"""Run checks, verdicts and the recorder (FR-6.2, FR-9.3 fixtures)."""
from __future__ import annotations

import math

import numpy as np
import pytest

from testerd.metrics import percentile
from testerd.oracles.checks import (
    evaluate_checks,
    check_crash_free,
    check_invariant,
    check_perf,
    check_visual,
)
from testerd.oracles.recorder import RunData, RunRecorder
from testerd.oracles.results import FAIL, INCONCLUSIVE, PASS, aggregate
from testerd.oracles.scenario import CASES, run_case


class FakeFrame:
    def __init__(self, gray: np.ndarray) -> None:
        self._gray = gray

    def gray(self) -> np.ndarray:
        return self._gray


def data(**kwargs) -> RunData:
    return RunData(**kwargs)


# -- shared percentile --------------------------------------------------------------------------

def test_percentile_matches_the_conformance_definition():
    assert percentile([10.0, 20.0, 30.0], 50) == pytest.approx(20.0)
    assert percentile([10.0, 20.0], 95) == pytest.approx(19.5)
    assert percentile([7.0], 95) == pytest.approx(7.0)
    assert math.isnan(percentile([], 95))


# -- crash_free ---------------------------------------------------------------------------------

def test_crash_free_passes_clean_logs():
    result = check_crash_free({}, data(log_lines=["I Activity: ok", "W System: slow"]))
    assert result.status == PASS


def test_crash_free_fails_on_a_fatal_exception_with_evidence():
    logs = ["I Activity: ok", "E AndroidRuntime: FATAL EXCEPTION: main", "I next"]
    result = check_crash_free({}, data(log_lines=logs))
    assert result.status == FAIL
    assert result.evidence["count"] == 1
    assert "FATAL EXCEPTION" in result.evidence["first"]


def test_crash_free_is_inconclusive_without_logs():
    result = check_crash_free({}, data())
    assert result.status == INCONCLUSIVE


def test_crash_free_uses_custom_patterns():
    logs = ["E libc: OutOfMemoryError while loading atlas"]
    assert check_crash_free({}, data(log_lines=logs)).status == PASS
    assert (
        check_crash_free({"patterns": ["OutOfMemory"]}, data(log_lines=logs)).status == FAIL
    )


# -- perf ---------------------------------------------------------------------------------------

def test_perf_passes_at_the_boundary():
    result = check_perf({"metric": "ft", "max": 20.0}, data(metrics={"ft": [20.0] * 10}))
    assert result.status == PASS
    assert result.evidence["value"] == pytest.approx(20.0)


def test_perf_fails_above_budget():
    result = check_perf({"metric": "ft", "max": 22.0}, data(metrics={"ft": [30.0] * 10}))
    assert result.status == FAIL
    assert result.evidence["value"] == pytest.approx(30.0)


def test_perf_is_inconclusive_without_samples():
    assert check_perf({"metric": "ft", "max": 22.0}, data()).status == INCONCLUSIVE
    assert check_perf({"metric": "ft"}, data(metrics={"ft": [1.0]})).status == INCONCLUSIVE


def test_perf_supports_a_different_percentile():
    samples = {"ft": [10.0] * 18 + [100.0, 100.0]}
    assert check_perf({"metric": "ft", "max": 22.0}, data(metrics=samples)).status == FAIL
    assert (
        check_perf({"metric": "ft", "max": 22.0, "percentile": 50}, data(metrics=samples)).status
        == PASS
    )


# -- invariant ----------------------------------------------------------------------------------

def test_invariant_passes_with_regular_transitions():
    timeline = [(float(t), f"s{t // 2000}") for t in range(0, 40_001, 2_000)]
    result = check_invariant({"no_state_change_timeout_s": 20}, data(state_timeline=timeline, duration_ms=40_000))
    assert result.status == PASS


def test_invariant_fails_on_a_long_tail():
    timeline = [(0.0, "a"), (5_000.0, "b")]
    result = check_invariant({"no_state_change_timeout_s": 20}, data(state_timeline=timeline, duration_ms=60_000))
    assert result.status == FAIL
    assert result.evidence["stall_ms"] == pytest.approx(55_000.0)


def test_invariant_fails_when_nothing_ever_changed():
    result = check_invariant({"no_state_change_timeout_s": 20}, data(duration_ms=60_000))
    assert result.status == FAIL


def test_invariant_is_inconclusive_for_a_short_run_without_transitions():
    result = check_invariant({"no_state_change_timeout_s": 20}, data(duration_ms=10_000))
    assert result.status == INCONCLUSIVE


def test_invariant_counts_the_time_before_the_first_transition():
    result = check_invariant(
        {"no_state_change_timeout_s": 20},
        data(state_timeline=[(30_000.0, "a"), (32_000.0, "b")], duration_ms=33_000),
    )
    assert result.status == FAIL


def test_invariant_passes_exactly_at_the_limit():
    result = check_invariant(
        {"no_state_change_timeout_s": 20},
        data(state_timeline=[(0.0, "a"), (20_000.0, "b")], duration_ms=20_000),
    )
    assert result.status == PASS


# -- visual -------------------------------------------------------------------------------------

NAME = "goldens/hud.png"


def gray_image(value: int = 0, changed_rows: int = 0) -> np.ndarray:
    gray = np.full((270, 480), value, dtype=np.uint8)
    if changed_rows:
        gray[:changed_rows, :] = 255
    return gray


def test_visual_passes_an_identical_capture():
    reference = gray_image(40)
    result = check_visual(
        {"golden": NAME},
        data(captures={NAME: FakeFrame(reference.copy())}, goldens={NAME: reference}),
    )
    assert result.status == PASS
    assert result.evidence["differing_fraction"] == pytest.approx(0.0)


def test_visual_fails_beyond_the_tolerance():
    reference = gray_image(40)
    drifted = gray_image(40, changed_rows=27)  # 10 % of the rows
    result = check_visual(
        {"golden": NAME, "tolerance": 0.02},
        data(captures={NAME: FakeFrame(drifted)}, goldens={NAME: reference}),
    )
    assert result.status == FAIL
    assert result.evidence["differing_fraction"] == pytest.approx(0.1, abs=0.01)


def test_visual_tolerance_absorbs_the_drift():
    reference = gray_image(40)
    drifted = gray_image(40, changed_rows=27)
    result = check_visual(
        {"golden": NAME, "tolerance": 0.2},
        data(captures={NAME: FakeFrame(drifted)}, goldens={NAME: reference}),
    )
    assert result.status == PASS


def test_visual_is_inconclusive_without_a_capture_or_golden():
    reference = gray_image(40)
    assert check_visual({"golden": NAME}, data(goldens={NAME: reference})).status == INCONCLUSIVE
    assert (
        check_visual({"golden": NAME}, data(captures={NAME: FakeFrame(reference)})).status
        == INCONCLUSIVE
    )
    assert check_visual({}, data()).status == INCONCLUSIVE


def test_visual_shape_mismatch_fails():
    result = check_visual(
        {"golden": NAME},
        data(
            captures={NAME: FakeFrame(gray_image(0))},
            goldens={NAME: np.zeros((100, 100), dtype=np.uint8)},
        ),
    )
    assert result.status == FAIL
    assert "shape mismatch" in result.detail


def test_visual_accepts_an_rgb_golden():
    reference = gray_image(40)
    rgb = np.stack([reference, reference, reference], axis=-1)
    result = check_visual(
        {"golden": NAME},
        data(captures={NAME: FakeFrame(reference.copy())}, goldens={NAME: rgb}),
    )
    assert result.status == PASS


# -- aggregation --------------------------------------------------------------------------------

def test_a_failure_dominates_everything():
    verdict = aggregate(
        [
            check_crash_free({}, data(log_lines=["FATAL EXCEPTION"])),
            check_perf({"metric": "ft", "max": 10.0}, data()),  # inconclusive
            check_perf({"metric": "ft", "max": 10.0}, data(metrics={"ft": [1.0]})),
        ]
    )
    assert verdict.status == FAIL
    assert len(verdict.failed) == 1


def test_inconclusive_blocks_certification():
    verdict = aggregate([check_perf({"metric": "ft", "max": 10.0}, data())])
    assert verdict.status == INCONCLUSIVE
    assert aggregate([]).status == INCONCLUSIVE


def test_all_pass():
    verdict = aggregate(
        [
            check_crash_free({}, data(log_lines=["ok"])),
            check_perf({"metric": "ft", "max": 10.0}, data(metrics={"ft": [5.0]})),
        ]
    )
    assert verdict.status == PASS
    assert "pass" in verdict.render()


# -- recorder -----------------------------------------------------------------------------------

def test_recorder_dedupes_transitions_and_accumulates_metrics():
    recorder = RunRecorder()
    recorder.state(0.0, "menu")
    recorder.state(1_000.0, "menu")
    recorder.state(2_000.0, "level_1")
    recorder.metric("ft", 16.0)
    recorder.metric("ft", 18.0)
    recorder.log("I ok")

    snapshot = recorder.to_data()
    assert snapshot.state_timeline == [(0.0, "menu"), (2_000.0, "level_1")]
    assert snapshot.metrics["ft"] == [16.0, 18.0]
    assert snapshot.duration_ms == pytest.approx(2_000.0)
    assert snapshot.log_lines == ["I ok"]


def test_recorder_caps_logs():
    recorder = RunRecorder(max_log_lines=3)
    for index in range(5):
        recorder.log(f"line {index}")
    assert recorder.to_data().log_lines == ["line 2", "line 3", "line 4"]
    assert recorder.dropped_logs == 2


# -- evaluation against the DSL -------------------------------------------------------------------

def test_evaluate_checks_runs_the_dsl_specs():
    recorder = RunRecorder()
    for index in range(20):
        recorder.log(f"I frame {index}")
    for index in range(50):
        recorder.metric("frame_time_p95_ms", 15.0)
    recorder.state(0.0, "a")
    recorder.state(1_000.0, "b")
    specs = [
        {"crash_free": {}},
        {"perf": {"metric": "frame_time_p95_ms", "max": 22.0}},
        {"invariant": {"no_state_change_timeout_s": 20}},
    ]
    verdict = evaluate_checks(specs, recorder.to_data(duration_ms=5_000))
    assert verdict.status == PASS


def test_evaluate_rejects_unknown_kinds_and_malformed_specs():
    with pytest.raises(ValueError):
        evaluate_checks([{"screenshot": {}}], data())
    with pytest.raises(ValueError):
        evaluate_checks([{"perf": {}, "visual": {}}], data())


# -- fixtures ------------------------------------------------------------------------------------

@pytest.mark.parametrize("case", CASES)
def test_scenario_cases_produce_their_expected_verdict(case):
    verdict, expected = run_case(case)
    assert verdict.status == expected


def test_failure_cases_name_the_responsible_check():
    for case, kind in (
        ("crash", "crash_free"),
        ("softlock", "invariant"),
        ("slow", "perf"),
        ("golden_drift", "visual"),
    ):
        verdict, _ = run_case(case)
        assert [check.kind for check in verdict.failed] == [kind]


