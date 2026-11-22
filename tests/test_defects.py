"""Defect detection: signatures, four rules, triage and the planted-bug fixture (FR-9.4 .. FR-9.9)."""
from __future__ import annotations

import json

import pytest

from testerd.defects.detector import BugDetector, RunEvidence, percentile
from testerd.defects.intake import evidence_from_run, inputs_from_actions, visual_flags_from_checks
from testerd.defects.scenario import (
    anr_evidence,
    clean_evidence,
    crash_evidence,
    expectations_met,
    perf_evidence,
    recorded_evidence,
    recorded_visual_evidence,
    run_defect_scenario,
    softlock_evidence,
    visual_evidence,
)
from testerd.defects.signatures import LogcatScanner, normalise
from testerd.oracles.recorder import RunRecorder
from testerd.oracles.results import FAIL, PASS, CheckResult

E = "E/AndroidRuntime( 4242):"


def _crash_block(exception: str, frame: str = "com.studio.game.MainActivity.onResume") -> list[str]:
    return [
        f"{E} FATAL EXCEPTION: main",
        f"{E} Process: com.studio.game, PID: 4242",
        f"{E} {exception}",
        f"{E} \tat {frame}(MainActivity.java:{42})",
        f"{E} \tat android.app.Activity.performResume(Activity.java:8155)",
    ]


def test_the_same_crash_twice_is_one_signature():
    events = LogcatScanner().scan(crash_evidence().log_lines)

    assert len(events) == 2
    assert events[0].signature == events[1].signature
    assert events[0].defect_id == events[1].defect_id


def test_a_different_exception_is_a_different_signature():
    first = LogcatScanner().scan(_crash_block("java.lang.NullPointerException: boom"))[0]
    second = LogcatScanner().scan(_crash_block("java.lang.IllegalStateException: boom"))[0]

    assert first.signature != second.signature


def test_the_top_app_frame_wins_over_framework_frames():
    event = LogcatScanner().scan(_crash_block("java.lang.NullPointerException: boom"))[0]

    assert "com.studio.game.MainActivity.onResume" in event.signature
    assert "performResume" not in event.signature


def test_line_numbers_and_pids_do_not_split_a_signature():
    first = LogcatScanner().scan(_crash_block("java.lang.NullPointerException: level 3"))[0]
    second = LogcatScanner().scan(
        [
            "E/AndroidRuntime( 9999): FATAL EXCEPTION: main",
            "E/AndroidRuntime( 9999): Process: com.studio.game, PID: 9999",
            "E/AndroidRuntime( 9999): java.lang.NullPointerException: level 7",
            "E/AndroidRuntime( 9999): \tat com.studio.game.MainActivity.onResume(MainActivity.java:91)",
        ]
    )[0]

    assert first.signature == second.signature
    assert first.title == second.title  # two messages that differ only in a number are one bug


def test_an_anr_keeps_the_reason_but_not_the_timeout():
    def lines(timeout: int) -> list[str]:
        return [
            "E/ActivityManager(  812): ANR in com.studio.game",
            f"E/ActivityManager(  812): Reason: Input dispatching timed out after {timeout}ms",
        ]

    first = LogcatScanner().scan(lines(5_000))[0]
    second = LogcatScanner().scan(lines(7_000))[0]

    assert first.kind == "anr"
    assert first.signature == second.signature
    assert "Input dispatching timed out" in first.title


def test_a_native_signal_ignores_the_fault_address():
    def lines(address: str) -> list[str]:
        return [
            f"F/libc( 4242): Fatal signal 11 (SIGSEGV), code 1 (SEGV_MAPERR), fault addr {address}",
            "F/libc( 4242): #00 pc 0000000000123456  /data/app/lib/arm64/libgame.so",
        ]

    first = LogcatScanner().scan(lines("0x7ffd4a1e"))[0]
    second = LogcatScanner().scan(lines("0x7ffdbe02"))[0]

    assert first.kind == "native"
    assert first.signature == second.signature
    assert "libgame.so" in first.signature


def test_normalise_removes_addresses_and_numbers():
    assert normalise("fault at 0xdeadbeef after 42 attempts (pid 4242)") == (
        "fault at <addr> after N attempts (pid N)"
    )


def test_percentile_interpolates():
    assert percentile([10.0, 20.0], 0.5) == pytest.approx(15.0)
    assert percentile([1.0, 2.0, 3.0, 4.0], 0.95) == pytest.approx(3.85)
    assert percentile([], 0.9) == 0.0


def test_a_crash_is_a_blocker_with_a_repro_window():
    report = BugDetector().detect(crash_evidence())
    defect = report.build_defects[0]

    assert defect.cls == "crash" and defect.severity == "blocker"
    assert defect.occurrences == 2
    assert defect.repro["actions"], "a defect without actions cannot be replayed"
    assert defect.repro["from_ms"] is not None
    assert defect.evidence["log_excerpt"]


def test_a_softlock_needs_input_in_the_frozen_window():
    evidence = softlock_evidence()
    silent = RunEvidence(**{**evidence.__dict__, "inputs": ()})

    assert BugDetector().detect(evidence).build_defects[0].cls == "block"
    assert BugDetector().detect(silent).clean


def test_progress_prevents_a_softlock():
    evidence = softlock_evidence()
    moving = RunEvidence(
        **{**evidence.__dict__, "progress": ((3_000.0, 0.2), (10_000.0, 0.5), (18_000.0, 0.9))}
    )

    assert BugDetector().detect(moving).clean


def test_human_mode_reports_a_stall_as_ux_not_a_defect():
    report = BugDetector().detect(softlock_evidence(mode="human"))

    assert not report.build_defects
    assert len(report.ux_findings) == 1
    assert report.ux_findings[0].cls == "ux"
    assert report.clean and not report.blocked


def test_a_regression_of_at_least_ten_percent_is_flagged():
    report = BugDetector().detect(perf_evidence())
    defect = next(defect for defect in report.build_defects if defect.cls == "perf")

    assert defect.evidence["ratio"] >= 1.10
    assert defect.confidence == "high"
    assert defect.severity == "major"


def test_a_small_difference_is_not_flagged():
    evidence = perf_evidence()
    close = RunEvidence(
        **{
            **evidence.__dict__,
            "frame_times_ms": tuple(value * 1.03 for value in evidence.baseline_frame_times_ms),
        }
    )

    assert not [
        defect
        for defect in BugDetector().detect(close).build_defects
        if defect.signature == "perf:p95_frame_time"
    ]


def test_too_few_samples_is_reported_not_flagged():
    evidence = perf_evidence()
    thin = RunEvidence(
        **{
            **evidence.__dict__,
            "frame_times_ms": evidence.frame_times_ms[:10],
            "memory_mb": (),
        }
    )
    report = BugDetector().detect(thin)

    assert not [defect for defect in report.build_defects if defect.cls == "perf"]
    assert any("not evaluated" in note for note in report.notes)


def test_memory_growth_is_its_own_perf_defect():
    report = BugDetector().detect(perf_evidence())
    memory = [defect for defect in report.build_defects if defect.signature == "perf:memory_growth"]

    assert memory and memory[0].evidence["growth"] > 0.25


def test_visual_flags_group_by_kind():
    evidence = visual_evidence()
    mixed = RunEvidence(
        **{
            **evidence.__dict__,
            "visual_flags": evidence.visual_flags
            + ({"kind": "flicker", "t_ms": 12_600.0, "detail": "delta"},),
        }
    )
    report = BugDetector().detect(mixed)

    by_kind = {defect.signature: defect for defect in report.build_defects}
    assert by_kind["visual:black_frame"].occurrences == 3
    assert by_kind["visual:flicker"].occurrences == 1
    assert by_kind["visual:flicker"].severity == "minor"


def test_a_clean_run_has_no_defects_and_no_notes():
    report = BugDetector().detect(clean_evidence())

    assert report.clean
    assert report.notes == ()
    assert report.as_dict()["counts"]["defects"] == 0


def test_the_report_sorts_blockers_first_and_counts_by_class():
    evidence = RunEvidence(
        **{
            **perf_evidence().__dict__,
            "log_lines": tuple(crash_evidence().log_lines),
            "log_times_ms": crash_evidence().log_times_ms,
            "visual_flags": ({"kind": "flicker", "t_ms": 100.0},),
        }
    )
    report = BugDetector().detect(evidence)

    assert report.blocked
    assert report.build_defects[0].severity == "blocker"
    assert set(report.by_class()) == {"crash", "perf", "visual"}
    assert report.by_severity()["blocker"] == 1


def test_the_scenario_meets_its_expectations_and_is_deterministic():
    first = run_defect_scenario()
    second = run_defect_scenario()

    assert expectations_met(first)
    assert json.dumps(first.as_dict(), sort_keys=True) == json.dumps(
        second.as_dict(), sort_keys=True
    )
    assert "2/2" in first.summary()


def test_cli_exit_code():
    from testerd.cli import main

    assert main(["sim-defects"]) == 0


def test_inputs_from_actions_skips_untimed_entries():
    pairs = inputs_from_actions(
        [{"t_ms": 10, "action": "tap"}, {"action": "wait"}, {"at_ms": 20, "kind": "swipe"}]
    )

    assert pairs == ((10.0, "tap"), (20.0, "swipe"))


def test_only_failed_visual_checks_become_flags():
    checks = (
        CheckResult("visual", "matches the golden", PASS, "within tolerance"),
        CheckResult(
            "visual",
            "matches the golden",
            FAIL,
            "41.00% of pixels differ",
            {"differing_fraction": 0.41},
        ),
        CheckResult("perf", "p95", FAIL, "slow"),
    )

    flags = visual_flags_from_checks(checks)

    assert len(flags) == 1
    assert flags[0]["kind"] == "golden_drift"
    assert "41.00%" in flags[0]["detail"]


def test_evidence_from_run_reads_the_recorders_metrics():
    recorder = RunRecorder()
    recorder.state(0.0, "boot")
    recorder.state(500.0, "menu")
    recorder.metric("frame_time_ms", 16.0)
    recorder.metric("frame_time_ms", 17.5)
    recorder.metric("memory_mb", 512.0)
    data = recorder.to_data(duration_ms=1_000.0)

    evidence = evidence_from_run("run-1", data)

    assert evidence.frame_times_ms == (16.0, 17.5)
    assert evidence.memory_mb == (512.0,)
    assert evidence.states == ((0.0, "boot"), (500.0, "menu"))
    assert evidence.duration_ms == 1_000.0


def test_explicit_arguments_beat_the_metric_fallback():
    recorder = RunRecorder()
    recorder.metric("frame_time_ms", 16.0)

    evidence = evidence_from_run("run-2", recorder.to_data(), frame_times_ms=(30.0, 31.0))

    assert evidence.frame_times_ms == (30.0, 31.0)


def test_log_times_are_kept_only_when_every_line_has_one():
    complete = RunRecorder()
    complete.log("a", 10.0)
    complete.log("b", 20.0)
    partial = RunRecorder()
    partial.log("a", 10.0)
    partial.log("b")

    assert evidence_from_run("complete", complete.to_data()).log_times_ms == (10.0, 20.0)
    assert evidence_from_run("partial", partial.to_data()).log_times_ms == ()


def test_a_recorded_crash_lands_on_the_timeline():
    report = BugDetector().detect(recorded_visual_evidence())
    crash = next(defect for defect in report.build_defects if defect.cls == "crash")

    assert crash.first_seen_ms == 6_000.0
    assert crash.repro["actions"], "the repro window should hold the taps before the crash"


def test_the_recorded_softlock_matches_the_hand_built_one():
    report = BugDetector().detect(recorded_evidence())
    block = report.build_defects[0]

    assert block.cls == "block"
    assert block.evidence["frozen_ms"] == 15_000.0
    assert "screen-" in block.title


def test_a_run_without_perf_data_has_no_perf_note():
    recorder = RunRecorder()
    evidence = evidence_from_run("quiet", recorder.to_data(duration_ms=1_000.0))

    assert BugDetector().detect(evidence).notes == ()
