# ADR-036 — Some models are decisions, not dialogue

**Status:** Accepted · 2026-11-20

## Context

`Julia-1-Q8_0.gguf` was added to the models folder. Its header says `modern-bert`, 144 M parameters,
`decision.type = laya` — it is a **SystemOne / Laya decision model**: one forward pass over a state and
typed questions, returning calibrated probabilities, with no generated text. The same is true of
`d1-Omni-2B-Q8_0`, which llama.cpp refuses on `/v1/chat/completions` with *"This model is a decision
model without text generation, use /v1/systemone"*. Neither can be measured by the text bench, and the
embeddings endpoint is not their interface: Julia answers `/v1/embeddings` with *"Pooling type 'none' is
not OAI compatible"* under every pooling mode.

Two loading facts came out of trying. Julia's GGUF is tagged `tokenizer.ggml.model = gpt2` with
`tokenizer.ggml.pre = mmbert` and a separate `tokenizer.ggml.metaspace.prepend_scheme = always`, which
llama.cpp b12556 rejects for a BPE vocab — a converter-side mismatch. Overriding
`tokenizer.ggml.pre` does nothing (the check reads the metaspace key); overriding
`tokenizer.ggml.metaspace.prepend_scheme=str:never` makes the model load and tokenize. That override is
required, not optional.

## Decision

**1. Decision models are a capability (`decision`), an endpoint (`/v1/systemone`) and a slot.** The
request schema is strict and was discovered from its own error messages: `state` is a string,
`questions` is a non-empty object, each question needs `instructions` and a `type` of `choice`
(`criteria`: label → description) or `score` (`criteria`: array of 2–10 levels). The response is
`answers.<id>.choice|score`, `probabilities`, `confidence`.

**2. Score correctness, calibration and latency — separately.** Correctness is the argmax or the score
band; calibration is the **Brier score** over the probability vector, because a confident wrong answer
and an unsure right answer are not the same failure; latency is p50/p95. `systemone-bench` writes a
record like every other bench.

**3. The router gets a decision variant, pinned to measured latency.** `router.decision` requires
`decision`, caps latency at 120 ms, and pins `[Julia-1-Q8_0, d1-Omni-2B-Q8_0]`. Julia resolves;
d1-Omni is refused with `p95 497 ms > 120 ms` — the refusal names the number.

**4. What the model is good at is part of the measurement.** Julia's choice head is excellent and its
score head is not; the bench reports them together so nobody replaces an LLM router with the score head
on the strength of the choice results.

## Evidence

Eight typed decisions (5 choice, 2 score, 1 goal choice), llama-server b12556, RTX 4070 Laptop:

| Model | Size | Correct | Brier | Confidence | p50 | p95 |
|---|---|---|---|---|---|---|
| **Julia-1-Q8_0** | 160 MB | 6/8 — **choice 5/5, score 0/2** | **0.0023** | 0.785 | **29.1 ms** | **43.8 ms** |
| **d1-Omni-2B-Q8_0** | 2 B | **8/8** | 0.0731 | 0.792 | 465.4 ms | 496.6 ms |

Julia's choice answers: menu, gameplay, paused, shop and critical-HUD all correct, with confidences
0.87–0.99999. Its score answers put *idle menu* at 2.4/3 and *critical health* at 1.35/3 — inverted
against the legend — so the score head is recorded as unreliable rather than averaged into the 75 %.
d1-Omni gets every decision right, including both score bands, but at ~0.5 s it is over the router
budget (and would need its own slot with a slower budget to be used).

```
router.decision: Julia-1-Q8_0 · refused 1
  refused d1-Omni-2B-Q8_0: p95 497 ms > 120 ms
```

* `tests/test_systemone.py` (9): client request shape and parsing, loud HTTP/missing-answer errors,
  choice/score helpers, perfect-vs-wrong scoring (rate, Brier, latency), unsupported on total failure,
  record→candidate with the capability only when scored, slot resolution of the fast model with the slow
  one refused by number, and the CLI saving a record.
* `tests/test_dashboard.py` (1 new): the SYSTEMONE section renders correctness, Brier, confidence.

## Consequences

Positive: a 160 MB non-generative model answers screen-classification decisions in 29 ms with a Brier
score of 0.0023 — inside the router budget, with nothing to parse and no hallucination surface. The
capability, endpoint and schema are now measured and pinned, so a future decision model is a record
away from being judged.

Negative: **eight tasks are a demonstration, not a benchmark.** The states are hand-written, not real
frames; choice accuracy of 5/5 needs a much larger and adversarial set before it replaces an LLM
router. Julia's score head is demonstrably wrong on this set, so only its choice head is usable. The
endpoint is llama.cpp-specific, not OpenAI-compatible, so the client is tied to that server. And Julia
does not load without `--override-kv tokenizer.ggml.metaspace.prepend_scheme=str:never`; the runtime
does not yet carry per-model launch flags, so wiring it into a live run needs that first.
