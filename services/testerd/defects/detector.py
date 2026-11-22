"""The detector: one pass over a run's evidence, four independent rules (FR-9.4 .. FR-9.9)."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

from .models import Defect, DefectReport, sort_defects
from .signatures import LogcatScanner


def _stable_id(text: str) -> str:
    """Same id for the same signature in every process (Python's `hash` is randomised)."""
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


FRAME_BUDGET_MS = 16.7
JANK_FACTOR = 2.0

_VISUAL_TITLES = {
    "black_frame": "frame is entirely black",
    "flicker": "flicker between consecutive captures",
    "missing_sprite": "expected sprite is missing",
    "overlapping_hud": "HUD elements overlap",
    "stuck_animation": "animation is stuck",
    "blank_region": "expected region is blank",
    "golden_drift": "frame drifted from its golden",
}


@dataclass(frozen=True)
class RunEvidence:
    """Everything the detector is allowed to know about one run. Immutable on purpose."""

    run_id: str
    mode: str = "optimal"  # optimal | human
    log_lines: tuple[str, ...] = ()
    log_times_ms: tuple[float, ...] = ()
    states: tuple[tuple[float, str], ...] = ()
    inputs: tuple[tuple[float, str], ...] = ()
    progress: tuple[tuple[float, float], ...] = ()
    actions: tuple[dict, ...] = ()
    frame_times_ms: tuple[float, ...] = ()
    baseline_frame_times_ms: tuple[float, ...] = ()
    memory_mb: tuple[float, ...] = ()
    visual_flags: tuple[dict, ...] = ()
    duration_ms: float = 0.0
    softlock_timeout_ms: float = 15_000.0
    perf_tolerance: float = 0.10
    min_samples: int = 30
    min_inputs_per_window: int = 2


def percentile(values, q: float) -> float:
    """Linear-interpolated percentile; small enough that a dependency would be the bigger cost."""
    ordered = sorted(float(value) for value in values)
    if not ordered:
        return 0.0
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * max(0.0, min(1.0, q))
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = position - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def _at(actions, low: float | None, high: float | None) -> list[dict]:
    selected = []
    for action in actions:
        when = float(action.get("t_ms", 0.0) or 0.0)
        if low is not None and when < low:
            continue
        if high is not None and when > high:
            continue
        selected.append(dict(action))
    return selected


def _repro(evidence: RunEvidence, at_ms: float | None, *, window_ms: float = 4_000.0) -> dict:
    if at_ms is None:
        actions = list(evidence.actions[-5:])
        return {
            "run": evidence.run_id,
            "from_ms": None,
            "to_ms": None,
            "actions": actions,
            "note": f"no timestamp for the failure; replay the last {len(actions)} actions",
        }
    low = max(0.0, at_ms - window_ms)
    actions = _at(evidence.actions, low, at_ms)
    return {
        "run": evidence.run_id,
        "from_ms": low,
        "to_ms": at_ms,
        "actions": actions,
        "note": f"replay {evidence.run_id} from {low:.0f} ms; failure at {at_ms:.0f} ms",
    }


class BugDetector:
    def __init__(
        self,
        *,
        softlock_timeout_ms: float = 15_000.0,
        perf_tolerance: float = 0.10,
        min_samples: int = 30,
    ) -> None:
        self.softlock_timeout_ms = float(softlock_timeout_ms)
        self.perf_tolerance = float(perf_tolerance)
        self.min_samples = int(min_samples)
        self.scanner = LogcatScanner()

    def detect(self, evidence: RunEvidence) -> DefectReport:
        defects: list[Defect] = []
        notes: list[str] = []

        defects += self._crashes(evidence)
        softlock = self._softlock(evidence)
        if softlock is not None:
            defects.append(softlock)
        perf, perf_note = self._performance(evidence)
        defects += perf
        if perf_note:
            notes.append(perf_note)
        defects += self._visual(evidence)

        return DefectReport(
            run_id=evidence.run_id,
            mode=evidence.mode,
            defects=sort_defects(defects),
            notes=tuple(notes),
        )

    # -- crashes and ANRs ---------------------------------------------------------------
    def _crashes(self, evidence: RunEvidence) -> list[Defect]:
        events = self.scanner.scan(evidence.log_lines)
        if not events:
            return []

        grouped: dict[str, list] = {}
        for event in events:
            grouped.setdefault(event.signature, []).append(event)

        defects = []
        for signature, occurrences in grouped.items():
            first = occurrences[0]
            times = [
                evidence.log_times_ms[event.line_index]
                for event in occurrences
                if event.line_index < len(evidence.log_times_ms)
            ]
            first_ms = min(times) if times else None
            last_ms = max(times) if times else None
            excerpt: list[str] = []
            for event in occurrences[:3]:
                block = evidence.log_lines[event.line_index : event.line_index + 8]
                excerpt.extend(line for line in block if line.strip())
            defects.append(
                Defect(
                    defect_id=first.defect_id,
                    signature=signature,
                    title=first.title,
                    cls="crash",
                    severity="blocker",
                    confidence="high",
                    occurrences=len(occurrences),
                    first_seen_ms=first_ms,
                    last_seen_ms=last_ms,
                    owner="native/engine" if first.kind == "native" else "code",
                    evidence={
                        "event": first.kind,
                        "detail": first.detail,
                        "log_excerpt": excerpt,
                    },
                    repro=_repro(evidence, first_ms),
                )
            )
        return defects

    # -- softlocks ----------------------------------------------------------------------
    def _softlock(self, evidence: RunEvidence) -> Defect | None:
        """No state change, no goal progress, but input was being delivered — a stuck scene.

        The frozen window must be *acted in*: a game idling at a menu is not a softlock, and a slow
        scene whose progress moves is not one either. That is the difference between a defect and a
        design choice.
        """
        states = sorted(evidence.states)
        if not states:
            return None

        timeout = evidence.softlock_timeout_ms or self.softlock_timeout_ms
        end = evidence.duration_ms or max(
            [states[-1][0]] + [t for t, _ in evidence.inputs] + [t for t, _ in evidence.progress]
        )
        best: tuple[float, float, str, list] | None = None
        for index, (start, label) in enumerate(states):
            stop = states[index + 1][0] if index + 1 < len(states) else max(end, start)
            gap = stop - start
            if gap < timeout:
                continue
            delivered = [item for item in evidence.inputs if start <= item[0] < stop]
            if len(delivered) < evidence.min_inputs_per_window:
                continue
            if self._progressed(evidence, start, stop):
                continue
            if best is None or gap > best[0]:
                best = (gap, start, label, delivered)

        if best is None:
            return None

        gap, start, label, delivered = best
        human = evidence.mode == "human"
        progress_after = self._progress_value(evidence, start, end)
        title = (
            f"no visible response for {gap / 1000:.1f}s while {len(delivered)} input(s) were sent "
            f"at '{label}'"
            if human
            else f"no state change for {gap / 1000:.1f}s while {len(delivered)} input(s) were sent "
            f"at '{label}'"
        )
        return Defect(
            defect_id=_stable_id(f"block:{label}"),
            signature=f"block:state_frozen:{label}",
            title=title,
            cls="ux" if human else "block",
            severity="minor" if human else "blocker",
            confidence="high" if gap >= 2 * timeout else "medium",
            occurrences=1,
            first_seen_ms=start,
            last_seen_ms=start + gap,
            owner="level/state machine",
            evidence={
                "state": label,
                "frozen_ms": gap,
                "inputs": len(delivered),
                "timeout_ms": timeout,
                "progress": progress_after,
                "note": (
                    "human-mode failure: reported as a UX finding, not a defect (FR-7.5)"
                    if human
                    else "autonomous run: input was delivered and nothing changed"
                ),
            },
            repro=_repro(evidence, start + gap),
        )

    @staticmethod
    def _progress_value(evidence: RunEvidence, low: float, high: float) -> float | None:
        values = [value for when, value in evidence.progress if low <= when <= high]
        return values[-1] if values else None

    @staticmethod
    def _progressed(evidence: RunEvidence, low: float, high: float) -> bool:
        values = [value for when, value in evidence.progress if low <= when <= high]
        if len(values) < 2:
            return False
        return (max(values) - min(values)) > 0.01

    # -- performance --------------------------------------------------------------------
    def _performance(self, evidence: RunEvidence) -> tuple[list[Defect], str | None]:
        run = list(evidence.frame_times_ms)
        base = list(evidence.baseline_frame_times_ms)
        if not run and not base:
            return [], None  # perf was not measured in this run; that is not a gap
        if not run or not base:
            return [], "perf not evaluated: frame times without a baseline (or vice versa)"
        minimum = max(evidence.min_samples, self.min_samples)
        if len(run) < minimum or len(base) < minimum:
            return [], (
                f"perf not evaluated: {len(run)} run / {len(base)} baseline samples, "
                f"{minimum} needed"
            )

        p50_run, p95_run = percentile(run, 0.50), percentile(run, 0.95)
        p95_base = percentile(base, 0.95)
        ratio = p95_run / p95_base if p95_base > 0 else 0.0
        jank = sum(1 for value in run if value > FRAME_BUDGET_MS * JANK_FACTOR) / len(run)

        defects: list[Defect] = []
        tolerance = evidence.perf_tolerance or self.perf_tolerance
        if p95_base > 0 and ratio >= 1.0 + tolerance:
            confidence = "high" if ratio >= 1.25 else "medium" if ratio >= 1.15 else "low"
            defects.append(
                Defect(
                    defect_id="perf-p95",
                    signature="perf:p95_frame_time",
                    title=(
                        f"p95 frame time {p95_run:.1f} ms vs {p95_base:.1f} ms baseline "
                        f"(+{100 * (ratio - 1):.0f}%)"
                    ),
                    cls="perf",
                    severity="major" if ratio >= 1.25 else "minor",
                    confidence=confidence,
                    evidence={
                        "p50_ms": round(p50_run, 2),
                        "p95_ms": round(p95_run, 2),
                        "baseline_p95_ms": round(p95_base, 2),
                        "ratio": round(ratio, 3),
                        "tolerance": tolerance,
                        "jank_rate": round(jank, 3),
                        "samples": len(run),
                    },
                    owner="perf",
                )
            )

        memory = list(evidence.memory_mb)
        if len(memory) >= 20 and memory[0] > 0:
            growth = memory[-1] / memory[0] - 1.0
            if growth >= 0.25:
                defects.append(
                    Defect(
                        defect_id="perf-memory",
                        signature="perf:memory_growth",
                        title=f"memory grew {100 * growth:.0f}% over the run",
                        cls="perf",
                        severity="major" if growth >= 0.5 else "minor",
                        confidence="medium",
                        evidence={
                            "start_mb": round(memory[0], 1),
                            "end_mb": round(memory[-1], 1),
                            "growth": round(growth, 3),
                            "samples": len(memory),
                        },
                        owner="perf",
                    )
                )
        return defects, None

    # -- visual -------------------------------------------------------------------------
    def _visual(self, evidence: RunEvidence) -> list[Defect]:
        grouped: dict[str, list[dict]] = {}
        for flag in evidence.visual_flags:
            grouped.setdefault(str(flag.get("kind", "unknown")), []).append(dict(flag))

        defects = []
        for kind, flags in grouped.items():
            first = flags[0]
            when = first.get("t_ms")
            defects.append(
                Defect(
                    defect_id=f"visual-{kind}",
                    signature=f"visual:{kind}",
                    title=_VISUAL_TITLES.get(kind, kind.replace("_", " ")),
                    cls="visual",
                    severity="major" if kind in ("black_frame", "missing_sprite") else "minor",
                    confidence="high",
                    occurrences=len(flags),
                    first_seen_ms=float(when) if when is not None else None,
                    last_seen_ms=float(flags[-1]["t_ms"]) if flags[-1].get("t_ms") else None,
                    owner="art/rendering",
                    evidence={"kind": kind, "flags": flags[:5]},
                    repro=_repro(evidence, float(when) if when is not None else None),
                )
            )
        return defects
