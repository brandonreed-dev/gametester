"""The four checks the run DSL supports (FR-6.2, first half of FR-9.3).

Each is a pure function over `RunData`. Missing data yields **inconclusive**, never pass:

* `crash_free` — no log line matches a crash/ANR pattern. No logs captured ⇒ inconclusive.
* `perf` — a metric's percentile is within budget. No samples ⇒ inconclusive.
* `invariant` — the state never stops changing for longer than the limit. A frozen run is a
  softlock, which is a failure, not a missing measurement.
* `visual` — the capture differs from its golden by at most `tolerance` of pixels.

Differential, property-based, telemetry-assertion and LLM oracles from §4.9 are P5; they slot into
the same registry.
"""
from __future__ import annotations

import numpy as np

from ..metrics import percentile
from .results import FAIL, INCONCLUSIVE, PASS, CheckResult, Verdict, aggregate

DEFAULT_CRASH_PATTERNS = ("FATAL EXCEPTION", "ANR in")


def check_crash_free(params: dict, data) -> CheckResult:
    patterns = tuple(params.get("patterns") or DEFAULT_CRASH_PATTERNS)
    if not data.log_lines:
        return CheckResult(
            "crash_free", "no crashes or ANRs", INCONCLUSIVE, "no log lines captured",
            {"patterns": list(patterns)},
        )

    hits = [line for line in data.log_lines if any(pattern in line for pattern in patterns)]
    if hits:
        return CheckResult(
            "crash_free",
            "no crashes or ANRs",
            FAIL,
            f"{len(hits)} log line(s) matched a crash pattern",
            {"patterns": list(patterns), "count": len(hits), "first": hits[0][:200]},
        )
    return CheckResult(
        "crash_free",
        "no crashes or ANRs",
        PASS,
        f"{len(data.log_lines)} log line(s) scanned",
        {"patterns": list(patterns)},
    )


def check_perf(params: dict, data) -> CheckResult:
    metric = params.get("metric")
    limit = params.get("max")
    if not metric or limit is None:
        return CheckResult(
            "perf", "metric within budget", INCONCLUSIVE, "perf check needs 'metric' and 'max'"
        )

    q = float(params.get("percentile", 95))
    samples = data.metrics.get(str(metric)) or []
    if not samples:
        return CheckResult(
            "perf",
            "metric within budget",
            INCONCLUSIVE,
            f"no samples for {metric}",
            {"metric": metric, "max": float(limit)},
        )

    value = percentile(samples, q)
    status = PASS if value <= float(limit) else FAIL
    return CheckResult(
        "perf",
        "metric within budget",
        status,
        f"{metric} p{q:g} {value:.1f} vs max {float(limit):g}",
        {
            "metric": metric,
            "percentile": q,
            "value": round(value, 3),
            "max": float(limit),
            "samples": len(samples),
        },
    )


def check_invariant(params: dict, data) -> CheckResult:
    limit_ms = float(params.get("no_state_change_timeout_s", 20.0)) * 1000.0
    timeline = data.state_timeline
    duration = float(data.duration_ms)

    if not timeline:
        if duration > limit_ms:
            return CheckResult(
                "invariant",
                "state keeps changing",
                FAIL,
                f"no state transition in {duration / 1000:.1f}s",
                {"duration_ms": duration, "limit_s": limit_ms / 1000.0},
            )
        return CheckResult(
            "invariant", "state keeps changing", INCONCLUSIVE, "no state transitions recorded"
        )

    longest_ms = 0.0
    longest_at = 0.0
    longest_label = "<start>"
    previous_t = 0.0
    previous_label = "<start>"
    for t_ms, label in timeline:
        gap = t_ms - previous_t
        if gap > longest_ms:
            longest_ms, longest_at, longest_label = gap, previous_t, previous_label
        previous_t, previous_label = t_ms, label

    tail = duration - previous_t
    if tail > longest_ms:
        longest_ms, longest_at, longest_label = tail, previous_t, previous_label

    detail = (
        f"longest stall {longest_ms / 1000:.1f}s after {longest_label!r} "
        f"vs limit {limit_ms / 1000:.0f}s"
    )
    if longest_ms > limit_ms:
        return CheckResult(
            "invariant",
            "state keeps changing",
            FAIL,
            detail,
            {"stall_ms": round(longest_ms, 1), "at_ms": longest_at, "label": longest_label},
        )
    return CheckResult(
        "invariant",
        "state keeps changing",
        PASS,
        detail,
        {"transitions": len(timeline), "stall_ms": round(longest_ms, 1)},
    )


def _as_gray(golden: np.ndarray) -> np.ndarray:
    if golden.ndim == 2:
        return golden
    if golden.ndim == 3:
        rgb = golden[..., :3].astype(np.float32)
        return (0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]).astype(np.uint8)
    raise ValueError(f"golden must be 2-D or 3-D, got shape {golden.shape}")


def check_visual(params: dict, data) -> CheckResult:
    name = params.get("golden")
    tolerance = float(params.get("tolerance", 0.02))
    pixel_threshold = int(params.get("pixel_threshold", 16))

    if not name:
        return CheckResult(
            "visual", "matches the golden", INCONCLUSIVE, "visual check needs 'golden'"
        )
    frame = data.captures.get(name)
    golden = data.goldens.get(name)
    if frame is None:
        return CheckResult(
            "visual", "matches the golden", INCONCLUSIVE, f"no capture named {name!r}"
        )
    if golden is None:
        return CheckResult(
            "visual", "matches the golden", INCONCLUSIVE, f"no golden loaded for {name!r}"
        )

    gray = frame.gray()
    reference = _as_gray(np.asarray(golden))
    if gray.shape != reference.shape:
        return CheckResult(
            "visual",
            "matches the golden",
            FAIL,
            f"shape mismatch: capture {gray.shape} vs golden {reference.shape}",
            {"capture_shape": list(gray.shape), "golden_shape": list(reference.shape)},
        )

    delta = np.abs(gray.astype(np.int16) - reference.astype(np.int16))
    fraction = float((delta > pixel_threshold).mean())
    status = PASS if fraction <= tolerance else FAIL
    return CheckResult(
        "visual",
        "matches the golden",
        status,
        f"{fraction * 100:.2f}% of pixels differ vs tolerance {tolerance * 100:.1f}%",
        {"differing_fraction": round(fraction, 5), "tolerance": tolerance, "pixel_threshold": pixel_threshold},
    )


CHECKS = {
    "crash_free": check_crash_free,
    "perf": check_perf,
    "invariant": check_invariant,
    "visual": check_visual,
}


def evaluate_checks(specs, data) -> Verdict:
    results: list[CheckResult] = []
    for spec in specs:
        if not isinstance(spec, dict) or len(spec) != 1:
            raise ValueError(f"check must be a single-key mapping, got {spec!r}")
        (kind, params), = spec.items()
        checker = CHECKS.get(kind)
        if checker is None:
            raise ValueError(f"unknown check kind {kind!r}; known: {sorted(CHECKS)}")
        results.append(checker(params or {}, data))
    return aggregate(results)
