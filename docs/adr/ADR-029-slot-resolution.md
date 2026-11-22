# ADR-029 — A slot is a budget, not a favourite

**Status:** Accepted · 2026-11-19

## Context

`registry.yaml` has declared slots since P0 — requirements, constraints, preferences — but nothing
resolved them: the daemon used whatever bundle a command named. Meanwhile the bench, OCR bench and swap
measurements produced exactly the numbers a resolver needs. FR-12.6 asks for resolution against
installed bundles, and SM-7 asks that a model which cannot swap in time never be handed a role it will
fail.

## Decision

**1. Capabilities are evidence, not optimism.** `vision` comes from a bundled projector *or* a
grounding run that actually answered; `ocr` from an OCR run that actually read something; `json` only
from a scored/partial run. `text` comes from being a servable base. A bundle that answered nothing
(bench `unsupported`) is not credited with vision it never demonstrated.

**2. Constraints refuse with the number.** `max_vram_mb` (base + projector + draft size, an
over-estimate of weights and an under-estimate of KV), `min_ctx`, `max_latency_ms`, and `max_swap_s`.
The refusal names the measurement: `swap 17.40 s > 5 s`, `vram 6247 MB > 4200 MB`.

**3. Unmeasured is refused, visibly.** A bundle with no bench, OCR or swap record gets
`unmeasured: no bench, OCR or swap result` rather than being trusted because it is pinned.

**4. Preferences order what survives.** `grounding_accuracy`, `ocr_accuracy`, `p95_latency`,
`swap_time` — a tuple sort, so ties fall through to the next preference and then to the alias.

**5. Composition is an answer.** When no single bundle covers `[image, json, ocr]`, each requirement is
covered by its own bundle and the decision lists both.

**6. Names are the join.** A measurement joins a bundle when the run's name equals the bundle alias.
This bit immediately: the best model was recorded as `Qwen3.8-4B-plus-mmproj`, the bundle is
`Qwen3.8-4B-Q4_K_M`, so the resolver could not see its 77.8 % and picked a 22.2 % model instead. Run
names are now part of the data contract, not a label of convenience.

**7. A stale pin is named as stale.** A pinned alias that no longer exists on disk is refused with
`not on disk (pinned alias)`, not `missing ['text']`. The registry's own pins were then reconciled with
the folder: `qwen3-vl:2b` and `Qwen3.8-9B-Q4_K_M` were replaced by `LFM3-Omni-2B-Q4_K_M` and
`qwen3_8_9B`, which is what the disk actually holds.

## The resolution on the real folder

```
27 bundle(s), 14 with measurements
  semantics.primary: Qwen3.8-4B-Q4_K_M   (refused 22)
  semantics.ocr:     MiniCPM-OCR-1_0-Q4_K_M (refused 25)
  semantics.fallback: LFM3-Omni-2B-Q4_K_M
  judge:             Qwen3.8-4B-Q4_K_M
  router:            unresolved   (both text candidates lack a JSON measurement)
  planner:           unresolved   (no JSON evidence; two pinned aliases do not exist on disk)
  embedder:          unresolved   (no embeddings measurement or capability)
  reflex.*:          unresolved   (ONNX detectors are not part of this folder)
```

`semantics.primary` refuses `Ornith1.5-9B` (6.2 GB), `qwen3_8_9B` (5.4 GB) and `Qwythos-9B` (6.4 GB)
on VRAM, and every text-only bundle on missing vision. `semantics.ocr` refuses 25 bundles on missing
`ocr`, and picks the one that scored 100 % and swaps in 4.3 s.

## Consequences

Positive: the role decision is now explainable line by line, and every refusal is a measured number.
The unresolved slots are the honest state of the data: no text-JSON bench, no embeddings measurement,
and three registry aliases (`Qwen3.8-9B-Q4_K_M`, `Qwen3.5-9b`, `qwen3-vl:2b`) that no longer match disk.

Negative: the VRAM number is a file-size estimate and ignores KV cache; a 4.2 GB cap can therefore admit
a bundle that still OOMs at 262 k context. Composition picks the best-per-requirement but does not model
that both models must be resident at once — the caller must check the budget for the pair. And the
join-by-name means a well-named but mislabelled run silently disappears from resolution.

## Alternatives rejected

| Option | Why not |
|---|---|
| Pick the biggest model | size predicted nothing: the 4 B beat three 9 Bs |
| Ignore swap time | the 17 s model would be handed a 5 s role |
| Trust `vision` from the GGUF header | the header says vision for bundles with no projector |
| Fail the whole command on an unresolved slot | half the registry is genuinely unmeasured; `--strict` is for CI |
| Assume text implies JSON | exactly the assumption the bench exists to test |

## Verification

* `tests/test_slots.py` (9): swap-budget refusal with its number, accuracy ranking with VRAM rejection,
  `candidates: auto` as a scalar, pinned pools, a stale pin named as `not on disk`, unmeasured refusal,
  composition, verdict derivation for old records, and the bench/OCR/swap merge with the
  external-projector note.
* `testerd slots --models <folder>` over the real folder: 4 slots resolved, 5 unresolved with reasons.
