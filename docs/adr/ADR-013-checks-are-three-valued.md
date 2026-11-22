# ADR-013 — Checks are three-valued, and a verdict is not a checklist

**Status:** Accepted · 2026-11-19

## Context

The run DSL carries `checks:` — `crash_free`, `perf`, `invariant`, `visual`. Until now they were
validated and carried, not executed. Executing them raises the question every test harness gets
wrong once: what does "we did not measure it" mean?

Two-state pass/fail answers "pass". That is how a run with a dead logcat collector, no perf samples
or a missing golden image gets certified. The DSL already treats an unparseable goal as a failure;
the checks need the same honesty.

## Decision

**1. Three states.** `pass`, `fail`, `inconclusive`. Aggregation: any failure dominates; otherwise any
inconclusive check blocks certification; an empty check list is inconclusive, not a pass.

**2. Four checks, each a pure function over `RunData`:**

| Kind | Input | Passes when |
|---|---|---|
| `crash_free` | log lines | no line contains a crash/ANR pattern (default `FATAL EXCEPTION`, `ANR in`) |
| `perf` | metric series | the requested percentile (default p95) is ≤ `max` |
| `invariant` | state timeline + duration | no gap between transitions, including the tail, exceeds the limit |
| `visual` | capture + golden | at most `tolerance` of pixels differ by more than 16 grey levels |

**3. `invariant` treats a frozen run as a failure, not as missing data.** A 60 s run whose last
transition was at 5 s is a softlock — that is the finding, not an absence of evidence.

**4. One percentile.** `_percentile` moved out of `conformance/checks.py` into
`services/testerd/metrics.py`, because two reports disagreeing about p95 is a bug nobody would find
until a build was argued about.

**5. The recorder is bounded and deduplicating.** State entries are transitions (repeated labels are
ignored), logs and metric series have caps, and `to_data()` returns an immutable snapshot.

## Consequences

Positive: the six fixtures produce exactly the intended verdicts, and each failure names the one
responsible check:

```
clean        pass          p95 18 vs 22 · longest stall 2 s · 0.00 % pixels differ
crash        fail          crash_free: 1 log line matched
softlock     fail          invariant: 55 s without a change after 'level_1_hud_paused'
slow         fail          perf: p95 33 vs max 22
golden_drift fail          visual: 29.63 % of pixels differ vs 2 %
no_data      inconclusive  all four checks report the missing input
```

Negative: the visual check is brittle to legitimate scene changes — it needs stable goldens and a
tolerance chosen per screen; a run that ends immediately after a transition can hide a stall that
would have started later; and `perf` trusts the metric name it is given.

## Alternatives rejected

| Option | Why not |
|---|---|
| Two states (pass/fail) | turns "not measured" into "certified" — the failure mode this layer exists to prevent |
| Skip missing checks silently | same, with a shorter report |
| Fail on missing data | punishes a run for a collector bug; inconclusive says exactly what is wrong |
| Percentile per suite | two definitions of p95 that drift apart |
| Visual diff on raw RGB | encoder and rounding noise dominate small legitimate variations; grey + 16-level threshold absorbs it |

## Verification

* `tests/test_oracles.py` (35): every check with pass, fail and missing-input fixtures; aggregation
  order; recorder dedupe and caps; all six scenario cases.
* `testerd sim-checks --case <case>` exits 0 only when the verdict matches the case's expected outcome.
