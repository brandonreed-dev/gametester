"""Intake: a recorded run becomes `RunEvidence` the detectors can read (FR-9.3 -> FR-9.4 .. 9.9).

The run loop already produces `RunData` (logs, metrics, state timeline) and a `Verdict` (checks), and
it already has the action trace it dispatched. This module is the one place that knows how those map
onto `RunEvidence`, so the detector never learns about recorders and the recorder never learns about
defects.

Two conversions earn their keep:

* **Failed visual checks become flags.** The golden-match oracle reports a fraction, not a kind; a
  failure is reported as `golden_drift` so it lands in the same triage list as a black frame.
* **Actions become inputs.** A softlock needs to know that *input was being delivered* while the
  screen was frozen; the action trace is the only source for that.
"""
from __future__ import annotations

from ..oracles.recorder import RunData
from .detector import RunEvidence


def inputs_from_actions(actions) -> tuple[tuple[float, str], ...]:
    """Timed actions -> (t_ms, kind) pairs. Actions without a timestamp cannot anchor a window."""
    pairs = []
    for action in actions:
        when = action.get("t_ms", action.get("at_ms"))
        if when is None:
            continue
        kind = action.get("action", action.get("kind", "action"))
        pairs.append((float(when), str(kind)))
    return tuple(pairs)


def visual_flags_from_checks(checks) -> tuple[dict, ...]:
    """Every failed visual check becomes one flag, tagged so like failures group together."""
    flags = []
    for check in checks:
        if check.kind != "visual" or not check.failed:
            continue
        evidence = dict(check.evidence or {})
        kind = evidence.get("kind")
        if not kind:
            kind = "golden_drift" if "golden" in check.name else check.name.replace(" ", "_")
        flags.append(
            {
                "kind": str(kind),
                "t_ms": evidence.get("t_ms"),
                "detail": check.detail,
                "evidence": evidence,
            }
        )
    return tuple(flags)


def evidence_from_run(
    run_id: str,
    data: RunData,
    *,
    mode: str = "optimal",
    actions=(),
    checks=(),
    frame_times_ms=None,
    baseline_frame_times_ms=(),
    memory_mb=None,
    progress=(),
    softlock_timeout_ms: float = 15_000.0,
) -> RunEvidence:
    """Assemble the snapshot. Explicit arguments win; the run's metrics are the fallback."""
    metrics = data.metrics or {}
    frames = frame_times_ms if frame_times_ms is not None else metrics.get("frame_time_ms", ())
    memory = memory_mb if memory_mb is not None else metrics.get("memory_mb", ())
    actions = tuple(dict(action) for action in actions)

    times = data.log_times_ms or ()
    aligned = (
        tuple(float(when) for when in times)
        if len(times) == len(data.log_lines) and all(when is not None for when in times)
        else ()
    )

    return RunEvidence(
        run_id=run_id,
        mode=mode,
        log_lines=tuple(data.log_lines),
        log_times_ms=aligned,
        states=tuple(data.state_timeline),
        inputs=inputs_from_actions(actions),
        progress=tuple(progress),
        actions=actions,
        frame_times_ms=tuple(float(value) for value in frames),
        baseline_frame_times_ms=tuple(float(value) for value in baseline_frame_times_ms),
        memory_mb=tuple(float(value) for value in memory),
        visual_flags=visual_flags_from_checks(checks),
        duration_ms=float(data.duration_ms or 0.0),
        softlock_timeout_ms=softlock_timeout_ms,
    )
