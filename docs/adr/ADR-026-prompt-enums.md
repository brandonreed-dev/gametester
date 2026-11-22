# ADR-026 — Say the enum in prose, show one example

**Status:** Accepted · 2026-11-19

## Context

The first real probe (LFM3-Omni-2B-Q4_K_M behind `llama-server` b12556) returned **0 % JSON validity**
with three errors. The answers were not refusals and not prose — they were valid JSON that could not
be dispatched:

```json
{"action": "tap|hold|swipe|none",
 "target": {"x": 0.5, "y": 0.5, "label": "box", "confidence": 1.0}}
```

The model copied the enum out of the prompt's JSON skeleton, where it was written as a *quoted value*:

```
Return JSON: {"action":"tap|hold|swipe|none","target":{"x":<0..1>,"y":<0..1>,"label":<string>},…}
```

A 2 B model reading a placeholder in value position has no way to know it is a placeholder. The
contract was teaching the wrong answer.

## Decision

**1. The enum is prose, not a placeholder.** `"action" must be exactly one of: tap, hold, swipe,
none.` No enum ever appears inside quotes in a JSON skeleton.

**2. Show one concrete example, fully filled in.** `{"action":"tap","target":{"x":0.5,"y":0.5,
"label":"start"},"confidence":0.9}` — a value the parser accepts, which is also the training signal for
the shape.

**3. A placeholders-only skeleton is not a specification.** `<0..1>` and `<string>` say nothing about
type to a small model; numbers and a string in the example do.

**4. The prompt is still data.** The fix is a contract edit
(`models/contracts/generic-grounding.yaml`) and the default (`prompts.py`); no adapter changed.

**5. The prompt's own example must parse.** `test_the_prompt_example_is_actionable` extracts the
example from the built prompt and runs it through `parse_output`. A prompt that ships an
undispatchable example now fails CI rather than a live run.

## Evidence

Same bundle, same server, same nine-point grid, five JSON samples:

| | before | after |
|---|---|---|
| JSON valid / actionable | 0 % / 0 % (3 errors) | **100 % / 100 %** (0 errors) |
| Grounding within 28 px | 77.8 % (7/9) | 66.7 % (6/9) |
| Mean error | 32.5 px | 39.8 px |

The JSON probe moved from "structurally impossible" to "perfect". Grounding moved by one point in the
other direction: one run, nine points, and the prompt text changed, so this is **not** evidence of a
regression — it is evidence that a 2 B model's point estimates need repeats before anyone draws a
curve. The report says `weak` overall, which is the honest summary.

## Consequences

Positive: the contract now teaches a value the parser accepts, and the guard is a test rather than a
review checklist. The same rule applies to any future contract: an enum in quotes will be copied.

Negative: the example's `label` ("start") biases labels slightly toward the example; the probe's label
matching is loose enough that this is not visible at nine samples, but a stricter label metric would
need a neutral token (`target`) or several examples.

## Alternatives rejected

| Option | Why not |
|---|---|
| Keep the skeleton, add "choose one" | the copied value is still valid JSON, so a broken answer passes the format check |
| Repair-prompt only | a repair retry costs a second inference and the original is still wrong |
| Constrain with JSON-schema grammar | llama.cpp grammar support is runtime-specific; the contract must work on any OpenAI-compatible server |
| Fine-tune the model | the prompt is cheaper, and this is a prompt bug, not a capability gap |

## Verification

* `tests/test_model_adapter.py::test_the_prompt_example_is_actionable` — the prompt contains no
  quoted enum and its example parses to a `tap`.
* Live probe after the change: `probes/LFM3-Omni-2B-Q4_K_M.json` (JSON 100 %, verdict `weak`).
