# ADR-019 — Probe with a synthetic grid, and report the denominator

**Status:** Accepted · 2026-11-19

## Context

FR-9.3 lists nine probes. The two that decide whether a grounding model is usable at all are
**accuracy against a known answer** and **whether the coordinate convention is top-left or
bottom-left** — the same ambiguity the semantic tier probes at run time, but here measured *before* a
game is involved. The rest (audio, tools, prefill/decode rates) need runtimes and fixtures this
harness does not have.

The acceptance for a probe is not "it ran"; it is that a bad model cannot look good. Two ways to fake
a good score: refuse the hard cases (and average only over answered ones), and answer in the other
coordinate convention (and be scored as wildly wrong).

## Decision

**1. A 3×3 grid of bright squares on a dark 480×270 frame**, one per call, at fixed normalised
positions. The correct answer is exact to the pixel for every model, and no game is required.

**2. The convention is inferred, not assumed.** Errors are computed under both interpretations and the
lower mean wins, so a bottom-left model scores 100 % instead of 0 %. The report names the detected
space, which is what the semantic tier needs to be configured with.

**3. Every point is in the denominator.** A refusal (`action: none`) or an exception is a **miss**, not
an exclusion — otherwise refusing the hard directions would raise the score.

**4. Out-of-range coordinates are errors.** A model that answers `x = 1.1` is confused, not lucky; the
point is recorded as an error and the JSON report counts it against validity.

**5. Three verdicts per probe** — `pass` (accuracy ≥ 0.8), `weak` (≥ 0.5), `fail` — and the run's
verdict is the worse of grounding and JSON. The CLI exits non-zero only on `fail`.

**6. The JSON probe reuses the real parser**, with three paraphrased intents. Refusals count as valid
JSON and are reported separately as `refusal_rate`, because "well-formed" and "useful" are different
questions.

## Consequences

Positive: a perfect model reports 100 %, a bottom-left model reports 100 % *and* `space bottom_left`,
a 10 % offset reports 0 % and `fail` with a mean error of 48 px, and a model that answers five of nine
reports 55.6 % `weak`. Probe reports are saved per bundle next to bench runs.

Negative: nine points is a coarse accuracy estimate — enough to catch a broken convention or a 10 %
bias, not enough to compare two good models finely. A model that ignores the image and always taps the
centre scores 1/9, which is a *low* score, but there is no image-ablation probe yet to detect a
text-only cheater; a blank-frame variant is the obvious next addition.

## Alternatives rejected

| Option | Why not |
|---|---|
| Reuse the semantic tier's `CoordinateProbe` | it detects the convention but measures no accuracy, and needs a probe frame per model |
| Absolute pixel targets | resolution-dependent; the same model would score differently per capture size |
| One point per probe | noise decides the verdict |
| Average over answered points only | refusals inflate the score |
| Pass/fail without the space | a mirrored model would look broken rather than misconfigured |

## Verification

* `tests/test_probes.py` (12): marker placement and edge clamping, perfect/flipped/offset/refusing/
  crashing/partial models, JSON validity with refusals and malformed answers, worst-verdict
  aggregation, persistence, and an end-to-end run over real HTTP with the stub.
* `testerd probe --stub` → `grounding 100.0% (pass) · space top_left`, `json 100.0% valid (pass)`.

## First real probe (2026-11-19)

`LFM3-Omni-2B-Q4_K_M` (the one bundle with a projector) behind `llama-server` b12556, RTX 4070 Laptop,
nine grid points, five JSON samples:

```
grounding   66.7% within 28px (weak) · space top_left · mean 39.8px · 0 refused, 0 errors of 9
json       100.0% valid (pass) · 100.0% actionable · 0 refused · 0 errors of 5
verdict: weak
```

Two things this run taught, both recorded elsewhere:

1. **The first probe scored 0 % JSON** because the prompt wrote its enum as a quoted value and the
   model copied `"action":"tap|hold|swipe|none"` back. Fixing the contract (ADR-026) took it to 100 %.
   Probes measure the prompt as much as the model.
2. **Grounding is weak at 28 px** on a 2 B model: 6–7 of 9 points land, the corner points drift most
   (x≈0.93 for a target at 0.8), and the inferred space is `top_left`. That is a capability reading,
   not a harness failure — which is exactly what the probe exists to separate.
