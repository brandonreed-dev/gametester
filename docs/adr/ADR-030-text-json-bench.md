# ADR-030 — Valid is not actionable

**Status:** Accepted · 2026-11-19

## Context

Every JSON probe so far attached an image, which left `router` and `planner` unresolvable: there was no
evidence that a small text model could answer with a schema at all, so the resolver refused them on
"missing ['json']". That refusal was correct and useless — the missing measurement was the problem.

## Decision

**1. Ask the questions the roles ask.** Six text-only tasks: choose an input action, decline on a
loading screen, classify a screen, pick a goal with a reason, choose a recovery step, and return a
literal object. Each declares its required fields, enums and numeric ranges.

**2. Two rates, because they differ.** *Valid* means the answer parsed as JSON; *actionable* means
every required field is present, typed and in range. `{"action": "maybe"}` is valid and useless, and
reporting one blended number would hide exactly the failure that breaks a caller.

**3. A schema, not an opinion.** `check()` is declarative per task; the runner records the reason for
every failure (`missing confidence`, `step='jump' not in [...]`, `no_json_object`), so a run explains
itself without re-reading prompts.

**4. Half is the floor for the resolver.** A text run credits the `json` capability only at
`actionable_rate >= 0.5`. Below that the model is measured but not trusted with a structured role.

**5. One prompt, two consumers.** `cognition/text_prompts.TEXT_SYSTEM` is used by the bench and by
`HttpTextModel`, so the score describes the adapter that will actually run.

## Results on the real server

```
Qwen2.5-0.5B-Instruct-IQ2_M   valid 100.0% · actionable 100.0% · correct  75.0% of 4 · p50   83 ms
Granite4.2-8B                 valid 100.0% · actionable 100.0% · correct 100.0% of 4 · p50 1101 ms
LFM3-1.7B-Q8_0                valid  33.3% · actionable  33.3% · correct   0.0% of 4 · p50 2569 ms
```

Four of the six tasks have an agreed answer (`route_tap` → `tap`, `route_none` → `none`, `goal_pick` →
`collect 10 coins`, `json_only` → `ok: true`); the state and recovery tasks are deliberately unscored
because "dialog vs menu" and "retry vs backtrack" are both defensible. **The 0.5 B model is structurally
perfect and semantically wrong once in four** — it answers `{"action": "none"}` to "open the map" — while
Granite gets all four right. That is precisely the gap a single "actionable" number would have hidden.

The 0.5 B model is inside the router's 120 ms budget; Granite's answers are semantically sensible
(`tap` to open the map, `none` while loading, `menu` for a continue-button screen, `collect 10 coins`
with the reason "the tutorial is already complete", `retry` after three taps did nothing). LFM3-1.7B
returned four **empty** responses — its chat template puts text somewhere this adapter does not read,
which is a finding about the template, not the model.

After this run six of nine slots resolve: `semantics.primary` and `judge` → `Qwen3.8-4B`,
`semantics.ocr` → `MiniCPM-OCR`, `semantics.fallback` → `LFM3-Omni-2B`, `router` → `Qwen2.5-0.5B`,
`planner` → `Granite4.2-8B`. The reflex slots have no ONNX models in the folder and the embedder has no
measurement — both are honest gaps.

## Correction (2026-11-19): LFM3's empties were reasoning, not a template

This ADR originally concluded that LFM3-1.7B's four empty responses were "a finding about the chat
template". That was wrong, and the way it was wrong matters: llama-server placed the model's output in
**`reasoning_content`** and left `content` empty, and the adapter read only `content`. A model that is
still thinking looked identical to a model that said nothing.

The adapter now returns both fields (`TextCompletion`), the bench reports `reasoning_only` separately
from `empty_response`, and the CLI exposes `--prefix`-style server settings such as
`--reasoning-budget 0`. Re-measured with thinking disabled (llama-server b12556, 16 threads):

| Model | Configuration | valid | actionable | correct | p50 |
|---|---|---|---|---|---|
| LFM3-1.7B-Q8_0 | 192 tokens (original) | 33.3 % | 33.3 % | 0/4 | 2.57 s |
| LFM3-1.7B-Q8_0 | 640 tokens | 66.7 % | 66.7 % | 3/4 | 2.58 s |
| **LFM3-1.7B-Q8_0** | **`--reasoning-budget 0`, 320 tokens** | **100 %** | **100 %** | **4/4** | **389 ms** |
| tev1-0.8b | 192 tokens | 0 % | 0 % | 0/4 | 13.1 s (thinking only) |
| **tev1-0.8b** | **`--reasoning-budget 0`, 512 tokens** | **83.3 %** | **83.3 %** | **3/4** | **243 ms** |
| qwen2.5-coder-1.5b | 192 tokens | 100 % | 100 % | 4/4 | 368 ms |

Two conclusions. **A reasoning model without its budget disabled is not slow, it is silent**, and the
bench now names that failure. And the numbers change the ranking: LFM3 at 389 ms is the fastest
4-of-4 model measured, ahead of Granite's 1.10 s, at a fifth of the size — but it *requires* a launch
flag the runtime does not yet set per model, so it is recorded as measured-with-a-caveat rather than
pinned. `qwen2.5-coder-1.5b` needs no flag and joins the planner as its first fallback.

The lesson generalises: an adapter that reads one field of an OpenAI-compatible response is reading a
convention, not a contract.

## Consequences

Positive: the router and planner roles are now decided by evidence — schema compliance and measured
latency — and a 0.5 B model that answers in 70 ms is doing the job the spec intended.

Negative: **actionable is not correct, and only four tasks measure correctness.** The state and
recovery questions have no agreed answer, so they are scored for structure only; a model that picks
`backtrack` where the ladder prefers `retry` is not penalised. The six tasks are also hand-written and
small: they prove the shape, not the reasoning, and a model could pass all six and still plan badly on
a real level.

## Alternatives rejected

| Option | Why not |
|---|---|
| Reuse the JSON probe with an image | it measures vision, and text-only models fail before answering |
| One blended "quality" number | hides whether the model cannot format or cannot decide |
| LLM judge for correctness | adds a model to judge models; no ground truth in this environment |
| Require 100 % actionable to credit JSON | one unlucky task would remove a usable router |

## Verification

* `tests/test_text_bench.py` (8): the schema checker per field type, valid/invalid/fenced answers,
  correctness on the four agreed tasks (including a parse failure counting as incorrect), the
  case/space-insensitive matcher, a transport failure counted per task, the saved report, and the
  adapter's text-only request.
* Live: `text-bench` against three bundles; `slots` resolves router and planner afterwards.
