# ADR-040 — Novelty is the embedder's first job, and its threshold is high

**Status:** Accepted · 2026-11-20

## Context

The `embedder` slot resolved to `nomic-embed-text-v1.5`, and then nothing used it. Exploration needs the
one question an embedder answers cheaply: *is this screen one I have already seen?* The retrieval bench
(ADR-034) proved nearest-neighbour accuracy on authored texts; it did not prove that a *threshold* exists
that separates a reworded known screen from a genuinely new one.

## Decision

**1. Centroids, cosine, and two conditions.** `StateMatcher` enrolls the first phrasings of each known
state as a normalised centroid; a new observation is known only if its best cosine clears `threshold`
**and** beats the runner-up by `margin_floor`. Margin matters: a screen at 0.70 against one state and
0.69 against another is not knowledge.

**2. Measure on held-out and unseen text, not on the enrollment set.** `sim-novelty` enrolls two
phrasings per state, then queries the remaining two (18 queries over nine known states) plus nine texts
from three states that were never enrolled (`settings`, `credits`, `leaderboard`). It reports state-match
accuracy, novelty precision/recall, mean margin and latency.

**3. The threshold is fitted, not assumed.** The scenario is swept over thresholds for each embedder; the
chosen value is recorded with the report, because it is a property of the model *and* the corpus.

**4. Both embedders get the same treatment.** nomic over HTTP, bge in-process through the ONNX path, same
split, same code.

## Evidence

| Embedder | Threshold | Match | Novelty P | Novelty R | Margin | p50 |
|---|---|---|---|---|---|---|
| nomic-embed-text-v1.5 | **0.70** | 94.4 % (17/18) | 88.9 % | 88.9 % | +0.141 | 12.6 ms |
| bge-small-en-v1.5 (ONNX) | **0.80** | 94.4 % (17/18) | 90.0 % | **100 %** | +0.103 | 2.5 ms |

Below those thresholds both models call unseen screens known: at 0.2–0.6, nomic recalls only 1 of 9
novel states, because "settings with sliders" still scores 0.4–0.6 against a gameplay centroid. The
threshold is not a detail; it is the difference between a novelty detector and a rubber stamp.

Both models share one failure: `main_menu/3` — *"The game's front menu, before any gameplay"* — scores
0.668 (nomic) and 0.750 (bge) against the main-menu centroid, below threshold, so a known screen is
called new. A paraphrase that never says "menu" is the boundary of what these embeddings know.

* `tests/test_novelty.py` (7): held-out match, unseen-state rejection, a tiny margin is not knowledge,
  the scenario's precision/recall on a controlled embedder, an embedder that cannot enrol → unsupported,
  dimension checks, and the CLI writing a report against a stub server.

## Consequences

Positive: the embedder slot has a consumer with a measured operating point, a report format and a
latency (2.5 ms for bge is fast enough to run on every frame). The same scenario compares any future
embedder in minutes.

Negative: **the split is 27 authored texts.** Two enrollments per state is the minimum, and one
paraphrase falls outside the model's knowledge by construction. The threshold sits on a knife edge
(credits scored exactly 0.700 for nomic), so a larger corpus will move it. Novelty here is textual: from
a real frame the harness must first produce a description (OCR or a VLM), and that pipeline's errors will
dominate these numbers. And the scenario assumes states are stable descriptions, not screens in motion.
