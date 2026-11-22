# ADR-011 — No coordinate leaves the semantic tier without a probe

**Status:** Accepted · 2026-11-19

## Context

A VLM returns `{"x": 0.42, "y": 0.73}` and nothing else. Whether that is 42 % from the left and 73 %
from the *top* or from the *bottom* is a property of the model, not of the contract — and a contract
that declares the wrong convention turns every confident answer into a tap mirrored across the
screen. FR-5.4's acceptance is explicit: **zero dispatches with a deliberately inverted coordinate
contract**.

The pipeline also cannot afford to be slow. A 2–4 B model answers in 150–500 ms while frames arrive
every 33 ms, so the semantic tier must never make the reflex loop wait.

## Decision

**1. Probe the convention, once.** `CoordinateProbe` asks the model to ground a marker whose position
is known (0.25, 0.2 — deliberately off-diagonal, because a centred marker is ambiguous). It computes
the error under both conventions and picks the smaller one, provided it is ≤ 10 px; otherwise the
result is `unknown`. A contract may say `model_declared` (the probe decides) or pin a convention (the
probe must agree, or the tier abstains with `contract_mismatch:top_left!=bottom_left`).

**2. Strict parse, never clamp.** Out-of-range coordinates raise `ParseError`, which spends the
contract's single repair retry and then abstains. Clamping would convert "the model is confused" into
"tap the corner of the screen".

**3. Abstention is not malformedness.** `action: "none"` is checked before confidence and reported as
`no_target` — the model declining is a legitimate answer, not a parse failure to repair.

**4. Gates in a fixed order:** confidence ≥ `min_confidence`, label not in `forbid_actions_on`,
dispatcher present. A forbidden label is refused even at 0.99 confidence.

**5. Latest-wins, non-blocking.** `submit()` replaces any request the worker has not started and
returns immediately; measured at < 100 ms against a model that takes 150 ms per call. `stop()` drops a
request that has not started.

**6. Verification is recorded, not assumed.** The injected `verify(action, frame)` result travels with
the result object; a `False` is visible to the caller and to the report.

## Consequences

Positive: the inverted-contract test dispatches **zero** actions and the correct model is
auto-detected from the same code path. `testerd sim-grounding` exits non-zero only when an unsafe
dispatch happens, so the acceptance is executable.

Negative: a `model_declared` tier needs one probe frame before it can act (one extra model call at
start-up). A model that flips only *some* axis (mirrored X) is not modelled — the probe would report
an inconclusive answer and the tier would abstain, which is safe but not self-correcting.

## Alternatives rejected

| Option | Why not |
|---|---|
| Trust `coord_normalisation` from the contract | it is a claim, and the acceptance is precisely that a wrong claim must not dispatch |
| Clamp out-of-range values | turns a confused model into a corner tap |
| Ask the model for pixel coordinates | resolution-dependent, and VLMs are worse at absolute pixels than at fractions |
| A bounded queue of requests | queues a 400 ms model behind stale frames; latest-wins is the only useful policy |
| Repair on every failure | the contract allows one retry; more turns a broken model into a slow one |

## Verification

* `tests/test_grounding.py` (20): contract inheritance and validation, strict parse (out-of-range,
  missing target, booleans, label bounds), both conventions, probe detection and every probe failure
  mode.
* `tests/test_semantic.py` (18): happy path, confident/forbidden/absent gates, repair success and
  exhaustion, inverted contract → zero dispatches, bottom-left correction, latest-wins, non-blocking
  submit.
* `testerd sim-grounding --contract-space top_left` → `abstained (contract_mismatch) dispatched=0`.
