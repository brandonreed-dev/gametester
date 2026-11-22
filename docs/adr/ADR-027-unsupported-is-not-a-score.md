# ADR-027 — Unsupported is not a score

**Status:** Accepted · 2026-11-19

## Context

The first six-bundle bench against real `llama-server` (nine synthetic targets, hit radius 28 px)
produced this leaderboard:

```
  LFM3-Omni-2B-Q4_K_M      hit  22.2%  p95  2594.5ms  json 100.0%
  stub                     hit  11.1%  p95    26.9ms  json 100.0%
  LFM3-1.7B-Q8_0           hit   0.0%  p95    24.5ms  json   0.0%
pareto: LFM3-Omni-2B-Q4_K_M, stub, LFM3-1.7B-Q8_0
```

`LFM3-1.7B-Q8_0` never answered a single item: all nine were `ModelTransportError` in ~2 ms, because
the bundle is text-only and llama-server rejects the image. The bench called that `hit 0%` with
`p95 24.5 ms`, and the Pareto front dutifully ranked it as a fast trade-off point — an unsupported
model displayed as a quick one that cannot aim.

## Decision

**1. A run has a verdict, not just rates.** `BenchMetrics.verdict` is `unsupported` when
`items > 0 and errors >= items`, `partial` when some items errored, `scored` otherwise. It is written
into the record, so older readers and `load_records()` agree.

**2. Unsupported runs are not ranked.** `leaderboard()` and `pareto_front()` skip them; a model that
could not be asked the question does not compete on speed.

**3. They are still reported.** `unsupported_runs()` returns each name with `errors/items`, and the CLI
prints `unsupported (not ranked): … (9/9 errors)` plus a one-line explanation. Exclusion without
evidence is how a gap gets forgotten.

**4. Partial runs stay ranked.** Six of nine answered and three errored is a real score with a real
caveat; the leaderboard tags it `[partial]` rather than hiding it.

## Evidence

| Bundle | Projector | Items | Hit | p95 | Verdict |
|---|---|---|---|---|---|
| Qwen3.8-4B-Q4_K_M | `Qwen3.5-4B.BF16-mmproj` (explicit) | 9 | **77.8 %** | 12.3 s | scored |
| qwen3_8_9B | `mmproj-Qwen3.5-9B-BF16` (explicit) | 9 | 55.6 % | 32.9 s | scored |
| Qwythos-9B-v2-Q4_K_M | own | 9 | 55.6 % | 57.6 s | scored |
| Ornith1.5-9B-BF16 | own | 9 | 33.3 % | 40.6 s | scored |
| LFM3-Omni-2B-Q4_K_M | own | 9 | 22.2 % | 2.6 s | scored |
| Qwen3.5-2B-UD-Q4_K_XL | own | 9 | 22.2 % | 11.0 s | partial (JSON 33 %) |
| LFM3-VL-2B-Q4_K_M | own | 9 | 11.1 % | 9.7 s | partial (1 valid answer of 9) |
| Qwen3.5-0.8B-Artemis-Q4_K_M | own | 9 | 0 % | 5.2 s | partial (1 valid answer of 9, 81 px mean) |
| MiniCPM-V-4_7-1B-Q4_K_M | own | 9 | 0 % | 3.3 s | unsupported (pixel coordinates, no confidence) |
| Ternary-Bonsai-2-2B-Q2_0 | own | 9 | 0 % | 8.1 s | unsupported (prose, 9/9 `ModelOutputError`) |
| Qwen2.5-0.5B, Qwen3.5-2B (text-only runs), LFM3-1.7B | — | 9 | 0 % | ~25 ms | unsupported (no vision) |
| Qwen3.5-4b, Qwen3.5-9b | own / attached | — | — | — | will not load (`rope.dimension_sections` 3 vs 4) |
| Granite-Vision-3.3-2B-BE-Q4_K_M | own | — | — | — | will not load (big-endian GGUF; llama.cpp refuses it) |
| gemma-4-E2B-it-qat-UD-Q4_K_XL | — | — | — | — | server crashed (0xC0000409) |

**Six vision-capable bundles scored on one corpus**, which is P3's bench criterion. The trade-off is
not close: the 4 B with the 4 B-class projector is both the most accurate *and* the fastest of the
nine-class models — 77.8 % at 12 s beats three 9 B-class bundles at 33–58 s. Model size did not buy
accuracy here; the projector match did.

The newest small VLMs were not competitive: two return a single in-contract answer in nine (LFM3-VL,
Qwen 0.8B), one answers in pixels with no confidence field (MiniCPM-V — refused, because clamping
`x = 500` on a 480 px frame would tap a corner), and Granite-Vision is big-endian.

The best-accuracy bundle has a cost outside the table: `Qwen3.8-4B` + the 4 B projector swaps in
6.42 s cold and 4.05–4.73 s warm, so it is a planner-tier model on this machine (ADR-022). The OCR
model, which scored 100 % on the OCR bench, swaps in 0.69–1.94 s once cached — it could sit in a
semantic slot.

## Consequences

Positive: the leaderboard is now a ranking of things that were actually measured; the 2 ms "latency" of
a rejected request cannot win a comparison; the excluded rows still carry their evidence.

Negative: **the "six bundles scored" number was reached, but on a synthetic corpus** — a white square
on a dark frame with a 28 px radius, so the hit rates are readings about marker grounding, not about
real game UI. Two bundles still cannot be asked (text-only), two will not load in this llama.cpp build,
and one (Bonsai at Q2_0) serves but answers in prose. The 3.5-family GGUF files use a
`qwen35.rope.dimension_sections` layout this build rejects; the 3.8-family files load, and a
3.5-9B-class projector fits a 3.8 9 B base (`n_embd` 4096), which is how the sixth bundle was scored.

## Alternatives rejected

| Option | Why not |
|---|---|
| Score 0 % and let the reader notice | the Pareto front ranks it as a fast model; most readers will not notice |
| Drop unsupported runs from the output | hides the reason the criterion is unmet |
| Mark every run with any error as unsupported | a 6/9 run is information, not a failure to measure |
| Rename the criterion | the number is a target, not a wording problem |

## Verification

* `tests/test_bench.py` (+3): the verdict for 9/9 errors, a partial run, and the Pareto/leaderboard
  exclusion with `unsupported_runs()` evidence.
* Live run: `bench --corpus out/corpus` over six bundles; the leaderboard shows one scored row and
  names the three unsupported ones with their error counts.
