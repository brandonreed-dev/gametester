"""Planted-bug fixture: one run per detection rule, plus a clean one (SM-6, FR-9.4 .. FR-9.9).

The bugs are planted in the evidence, not in a build, because the detector is what is under test: the
same crash twice with different PIDs and line numbers, an ANR, a scene that freezes while input is
delivered, a 55 % p95 regression, and a black frame. `clean` exists to prove the rules can *not*
fire — a detector that flags everything passes every positive test.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field

from .detector import BugDetector, RunEvidence
from .models import DefectReport

_PACKAGE = "com.studio.game"


def _crash_lines(pid: int, line: int, address: str, exception: str, message: str) -> list[str]:
    return [
        f"E/AndroidRuntime({pid:5d}): FATAL EXCEPTION: main",
        f"E/AndroidRuntime({pid:5d}): Process: {_PACKAGE}, PID: {pid}",
        f"E/AndroidRuntime({pid:5d}): {exception}: {message}",
        f"E/AndroidRuntime({pid:5d}): \tat {_PACKAGE}.MainActivity.onResume(MainActivity.java:{line})",
        f"E/AndroidRuntime({pid:5d}): \tat android.app.Activity.performResume(Activity.java:8155)",
        f"E/AndroidRuntime({pid:5d}): \tat android.os.Handler.dispatchMessage(Handler.java:106) "
        f"@ {address}",
    ]


def crash_evidence() -> RunEvidence:
    message = (
        "Attempt to read from field 'int com.studio.Player.hp' on a null object reference"
    )
    log = (
        ["D/Unity( 4242): Level loaded"]
        + _crash_lines(4242, 118, "0x7ffd4a1e", "java.lang.NullPointerException", message)
        + ["D/Unity( 4242): restart"]
        + _crash_lines(5150, 131, "0x7ffdbe02", "java.lang.NullPointerException", message)
    )
    times = tuple(1_000.0 + 500.0 * index for index in range(len(log)))
    actions = tuple(
        {"t_ms": 400.0 * index, "action": "tap", "params": {"x": 0.5, "y": 0.8}} for index in range(10)
    )
    return RunEvidence(
        run_id="crash-run",
        log_lines=tuple(log),
        log_times_ms=times,
        states=((0.0, "boot"), (900.0, "menu"), (8_000.0, "level-1")),
        inputs=((600.0, "tap"), (1_500.0, "tap"), (9_000.0, "tap")),
        progress=((800.0, 0.0), (9_000.0, 0.2)),
        actions=actions,
        duration_ms=12_000.0,
    )


def anr_evidence() -> RunEvidence:
    log = [
        "E/ActivityManager(  812): ANR in com.studio.game",
        "E/ActivityManager(  812): Reason: Input dispatching timed out "
        "(Waiting because no window has focus)",
        "E/ActivityManager(  812): ANR in com.studio.game",
        "E/ActivityManager(  812): Reason: Input dispatching timed out "
        "(Waiting because no window has focus)",
    ]
    return RunEvidence(
        run_id="anr-run",
        log_lines=tuple(log),
        log_times_ms=(4_000.0, 4_001.0, 9_000.0, 9_001.0),
        states=((0.0, "boot"), (2_000.0, "level-1")),
        inputs=((3_000.0, "tap"), (3_500.0, "tap")),
        duration_ms=10_000.0,
    )


def softlock_evidence(mode: str = "optimal") -> RunEvidence:
    return RunEvidence(
        run_id=f"softlock-run-{mode}",
        mode=mode,
        log_lines=("I/Unity: level-1 loaded",),
        log_times_ms=(3_000.0,),
        states=((0.0, "boot"), (3_000.0, "level-1")),
        inputs=tuple((4_000.0 + 2_000.0 * index, "tap") for index in range(7)),
        progress=((3_000.0, 0.2), (10_000.0, 0.2), (18_000.0, 0.2)),
        actions=tuple({"t_ms": 4_000.0 + 2_000.0 * index, "action": "tap"} for index in range(7)),
        duration_ms=18_000.0,
    )


def perf_evidence() -> RunEvidence:
    rng = random.Random(7)
    baseline = tuple(16.0 + rng.uniform(-1.5, 2.0) for _ in range(120))
    run = tuple(25.0 + rng.uniform(-2.0, 3.0) for _ in range(120))
    return RunEvidence(
        run_id="perf-run",
        states=((0.0, "boot"), (1_000.0, "level-1"), (9_000.0, "level-2")),
        inputs=tuple((500.0 * index, "tap") for index in range(1, 17)),
        progress=((0.0, 0.0), (9_000.0, 0.6)),
        frame_times_ms=run,
        baseline_frame_times_ms=baseline,
        memory_mb=tuple(512.0 + 8.0 * index for index in range(30)),
        duration_ms=12_000.0,
    )


def visual_evidence() -> RunEvidence:
    return RunEvidence(
        run_id="visual-run",
        states=((0.0, "boot"), (2_000.0, "menu")),
        inputs=((1_000.0, "tap"),),
        visual_flags=(
            {"kind": "black_frame", "t_ms": 12_000.0, "detail": "mean luma 0"},
            {"kind": "black_frame", "t_ms": 12_200.0, "detail": "mean luma 0"},
            {"kind": "black_frame", "t_ms": 12_400.0, "detail": "mean luma 0"},
        ),
        duration_ms=13_000.0,
    )


def clean_evidence() -> RunEvidence:
    rng = random.Random(11)
    baseline = tuple(16.0 + rng.uniform(-1.0, 1.0) for _ in range(90))
    states = tuple((3_000.0 * index, label) for index, label in enumerate(
        ("boot", "menu", "level-1", "level-2", "level-3")
    ))
    return RunEvidence(
        run_id="clean-run",
        log_lines=("I/Unity: scene loaded", "I/Unity: scene loaded"),
        log_times_ms=(1_000.0, 9_000.0),
        states=states,
        inputs=tuple((1_500.0 * index, "tap") for index in range(1, 13)),
        progress=((0.0, 0.0), (6_000.0, 0.3), (12_000.0, 0.9)),
        frame_times_ms=baseline,
        baseline_frame_times_ms=baseline,
        memory_mb=tuple(512.0 for _ in range(30)),
        duration_ms=14_000.0,
    )


def recorded_evidence() -> RunEvidence:
    """The softlock again, but built from the real `RunRecorder` and `StateGraph` (intake path)."""
    from ..coverage.scenario import screen_fingerprint
    from ..oracles.recorder import RunRecorder
    from ..perception.state_graph import StateGraph
    from .intake import evidence_from_run

    recorder = RunRecorder()
    graph = StateGraph()
    for t_ms, screen in ((0.0, 1), (3_000.0, 2)):
        node, _ = graph.observe(screen_fingerprint(screen), t_ms)
        recorder.state(t_ms, f"screen-{node}")
    recorder.log("I/Unity: level loaded", 3_100.0)

    actions = tuple(
        {"t_ms": 4_000.0 + 2_000.0 * index, "action": "tap"} for index in range(7)
    )
    data = recorder.to_data(duration_ms=18_000.0)
    return evidence_from_run(
        "recorded-run",
        data,
        actions=actions,
        progress=((3_000.0, 0.2), (18_000.0, 0.2)),
    )


def recorded_visual_evidence() -> RunEvidence:
    """A crash plus a failed golden comparison, as the run loop would hand them over."""
    from ..coverage.scenario import screen_fingerprint
    from ..oracles.recorder import RunRecorder
    from ..oracles.results import FAIL, CheckResult
    from ..perception.state_graph import StateGraph
    from .intake import evidence_from_run

    recorder = RunRecorder()
    graph = StateGraph()
    for t_ms, screen in ((0.0, 1), (2_000.0, 2)):
        node, _ = graph.observe(screen_fingerprint(screen), t_ms)
        recorder.state(t_ms, f"screen-{node}")

    for offset, line in enumerate(_crash_lines(4242, 118, "0x7ffd4a1e",
                                               "java.lang.NullPointerException", "boom")):
        recorder.log(line, 6_000.0 + offset)

    checks = (
        CheckResult(
            "visual",
            "matches the golden",
            FAIL,
            "41.00% of pixels differ vs tolerance 2.0%",
            {"differing_fraction": 0.41, "tolerance": 0.02, "t_ms": 9_500.0},
        ),
    )
    data = recorder.to_data(duration_ms=12_000.0)
    return evidence_from_run(
        "recorded-visual-run",
        data,
        actions=tuple({"t_ms": 1_000.0 * index, "action": "tap"} for index in range(1, 6)),
        checks=checks,
    )


@dataclass
class DefectScenario:
    cases: tuple[tuple[str, DefectReport], ...]
    evidences: dict = field(default_factory=dict)

    def report(self, name: str) -> DefectReport:
        for case, report in self.cases:
            if case == name:
                return report
        raise KeyError(name)

    def as_dict(self) -> dict:
        return {name: report.as_dict() for name, report in self.cases}

    def summary(self) -> str:
        planted = ("crash", "softlock")
        detected = sum(1 for name in planted if not self.report(name).clean)
        return f"{len(self.cases)} run(s) · SM-6 planted bugs detected {detected}/{len(planted)}"


def run_defect_scenario() -> DefectScenario:
    detector = BugDetector()
    evidences = {
        "crash": crash_evidence(),
        "anr": anr_evidence(),
        "softlock": softlock_evidence(),
        "human": softlock_evidence(mode="human"),
        "perf": perf_evidence(),
        "visual": visual_evidence(),
        "recorded": recorded_evidence(),
        "recorded-visual": recorded_visual_evidence(),
        "clean": clean_evidence(),
    }
    cases = tuple((name, detector.detect(evidence)) for name, evidence in evidences.items())
    return DefectScenario(cases, evidences)


def expectations_met(scenario: DefectScenario) -> bool:
    """What the fixture promises: every planted bug found, nothing invented on the clean run."""
    crash = scenario.report("crash")
    softlock = scenario.report("softlock")
    human = scenario.report("human")
    clean = scenario.report("clean")
    perf = scenario.report("perf")
    visual = scenario.report("visual")
    anr = scenario.report("anr")
    recorded = scenario.report("recorded")
    recorded_visual = scenario.report("recorded-visual")

    return (
        len(crash.build_defects) == 1
        and crash.build_defects[0].cls == "crash"
        and crash.build_defects[0].occurrences == 2
        and len(anr.build_defects) == 1
        and anr.build_defects[0].signature.startswith("anr:")
        and len(softlock.build_defects) == 1
        and softlock.build_defects[0].cls == "block"
        and not human.build_defects
        and len(human.ux_findings) == 1
        and any(defect.cls == "perf" for defect in perf.build_defects)
        and any(defect.cls == "visual" for defect in visual.build_defects)
        and any(defect.cls == "block" for defect in recorded.build_defects)
        and {defect.cls for defect in recorded_visual.build_defects} == {"crash", "visual"}
        and clean.clean
    )
