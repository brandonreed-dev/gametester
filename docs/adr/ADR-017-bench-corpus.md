# ADR-017 — The bench is a corpus, not a model zoo

**Status:** Accepted · 2026-11-19

## Context

FR-9.5 asks the bench to replay **recorded episodes** — no emulator, no GPU contention with the game
— and score every discovered bundle on accuracy, latency and with a leaderboard plus a Pareto front.
The point of replaying episodes is that the corpus is the constant: a score means something only if
every bundle saw the same frames.

Two constraints shaped the implementation:

* **No models exist here.** The harness must be honest and testable without one, which means the
  corpus and the scoring have to be real even when the model is a stub.
* **The contract emits a point, not a box.** Computing IoU on a synthetic box around a predicted point
  would make the metric look better than the model is.

## Decision

**1. A corpus is a directory:** `corpus.json` plus `.npy` frames (what `testerd capture` writes) or
images PIL can read. Labels are normalised `[0,1]`, so a corpus is independent of capture
resolution. Manifests are validated with the offending item and field named.

**2. Four outcomes per item — hit, miss, refused, error — and every rate uses *all* items** as the
denominator. Refusing the hard cases cannot raise the hit rate, and a model that returns valid JSON
naming no target is not counted as malformed (`json_validity` stays 1.0) but still scores no hit.

**3. No IoU.** The record carries `hit_rate`, `action_agreement`, `refusal_rate`, `json_validity`,
`mean_error_px`, `p50_ms` and `p95_ms`. Boxes in the corpus are preserved for a future box-emitting
contract and are explicitly not scored.

**4. Runs are sequential and timed per item.** Sequential is what the spec asks for; p50/p95 rather
than a mean, because a vision model's first call includes projector loading.

**5. Records are one JSON file per run** under the results directory, and the leaderboard/Pareto are
derived from whatever is there — so the same code prints a single run or a hundred.

**6. The coordinate convention is explicit** (`--space`), not probed: a bench frame has no calibration
marker, and fabricating one the model cannot recognise would be a worse lie than a flag.

## The bug this exposed

`SemanticAction.normalized` was in the *model's* convention while `x`/`y` were canonical pixels. A
bottom-left corpus therefore scored a correct answer as a 135 px miss. `normalized` is now canonical
top-left like the pixels, with `space` kept for diagnostics — the parser boundary now converts
*everything*, which is what the grounding ADR said it did.

## Consequences

Positive: the stub bench scores 100 % hit / 100 % JSON / 0 % refusal over real HTTP in ~12 ms per
call, the leaderboard ranks by hit rate then latency, and the Pareto front drops a run that is worse
on both axes.

Negative: **the numbers are only meaningful with a real model.** VRAM peak, OCR CER, state top-1/top-3
and action-intent agreement over multi-step episodes are not implemented — they need label types and
telemetry the corpus format does not carry yet. The record schema leaves room for them.

## Alternatives rejected

| Option | Why not |
|---|---|
| IoU from a synthetic box | inflates the score; the contract emits a point |
| Average over parsed items only | a model could refuse everything hard and look perfect |
| Parallel runs | contaminates latency, which is half the point of the bench |
| Frames embedded in the manifest | `.npy` is already the capture format; duplicating it would double storage |
| Probe the coordinate convention on a corpus frame | there is no marker in a game screenshot |

## Verification

* `tests/test_bench.py` (23): corpus validation (ten malformed manifests), frame loading, the four
  outcomes, aggregate denominators, leaderboard ordering, Pareto domination, runner order and
  persistence, model failures, bottom-left scoring, and an end-to-end run over HTTP against the stub.
* `testerd bench --stub` writes `bench/results/<name>.json` and prints metrics, leaderboard and
  Pareto front.
