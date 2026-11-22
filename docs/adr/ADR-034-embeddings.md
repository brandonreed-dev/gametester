# ADR-034 — An embedder is measured by retrieval, and its floor is a number

**Status:** Accepted · 2026-11-19

## Context

The `embedder` slot has been unresolved since the registry was written: `requires: [embeddings]`, two
pinned candidates, no measurement. Anything that asks "is this screen new?" or "which known state is
this closest to?" had no evidence that the model can answer, and the resolver correctly refused to
guess. `embeddinggemma-2-Q8_0.gguf` was sitting in the models folder the whole time.

## Decision

**1. Score nearest-neighbour retrieval, not cosine similarity in the abstract.** A 9-state corpus
(menu, gameplay HUD, pause, shop, inventory, dialog, map, level complete, and a *critically-low-health
HUD* that shares most of its vocabulary with normal gameplay), four phrasings each. The first phrasing
is the reference; every text must be closest to its own state's reference.

**2. Report the margin and the separation, not just top-1.** A correct answer by 0.001 is a coin flip
that happened to land right; a threshold built on it flips when the wording changes. The bench reports
the mean and **minimum** margin (which can be negative) and the gap between intra-state and cross-state
similarity, because top-1 alone hides thin decisions.

**3. Three verdicts, and only two grant the capability.** `scored` (all items answered), `degraded`
(some failed), `unsupported` (the endpoint refused embeddings — the common case for a text-only
bundle). `candidates_from` adds the `embeddings` capability only for `scored`/`degraded`, and marks a
refused bundle `measured` so it shows up as "tried and refused" rather than "never tried".

**4. A loopback client must never use the system proxy.** The first live run failed with
`Remote end closed connection without response` on every request: this machine sets `HTTP_PROXY` to a
corporate proxy, and `urllib` honours it for `127.0.0.1`. The chat, OCR, text and runtime clients
already build `ProxyHandler({})` openers — the new embeddings client did not. It does now, and
`test_the_client_ignores_the_system_proxy` starts a stub server, poisons `HTTP_PROXY`, and requires the
call to succeed.

**5. Pin the alias that exists.** The registry pinned `embeddinggemma-2`; discovery calls the file
`embeddinggemma-2-Q8_0`. Exact pinning is deliberate (a pin is a promise about a specific file), so the
fix was the registry, not a prefix match in the resolver. This is the third appearance of the same
class of bug — measurement name, registry alias, file stem — and the answer stays the same: make the
names agree rather than make matching fuzzy.

## The second candidate, and a prefix that hurt

`nomic-embed-text-v1.5` was found in Ollama's blob store (hardlinked into the models folder, no copy)
and measured on the same corpus and server build:

| Configuration | top-1 | mean margin | min margin | separation | p50 | p95 |
|---|---|---|---|---|---|---|
| **nomic, raw** | **100 %** | **+0.211** | **+0.009** | **+0.344** | **12.7 ms** | **25.2 ms** |
| nomic, `search_document: ` prefix | 97.2 % | +0.154 | −0.011 | +0.250 | 13.9 ms | 34.0 ms |
| embeddinggemma, raw | 94.4 % | +0.133 | −0.028 | +0.247 | 17.0 ms | 29.8 ms |

Two decisions come out of this. **The pinned order is the measurement order** — nomic first, because it
separates the critical-HUD pair (min margin positive) that embeddinggemma merges, and it is faster.
Order in a pinned list is the only knob, so it has to be earned by evidence rather than by name.

And **the documented prefix made nomic worse here**, 100 % → 97.2 %, with the min margin going
negative. The model card's prefix is designed for an asymmetry this bench does not have: all 36 texts
are documents, and both sides of every comparison get the same prefix. The bench records the prefix as
part of the measurement (`--prefix`), so the choice is data rather than folklore. It should be revisited
with real *queries* — short "where am I?" strings — where query/document asymmetry is exactly the point.

## Evidence

`embeddinggemma-2-Q8_0` (Q8_0, 310 MB, 768-dim, llama-server b12556, RTX 4070 Laptop):

```
embeddings nomic-embed-text-v1.5: top1 100.0% · margin +0.211 (min +0.009) ·
separation +0.344 · dim 768 · p50 12.7ms · p95 25.2ms · 36 text(s) · scored
```

Every paraphrase lands on its own state, including the critical-HUD pair that embeddinggemma merges.
`testerd slots` resolves the embedder to `nomic-embed-text-v1.5`; the two remaining slots are the reflex
pair, which need a visual ONNX detector that is not in the folder (a scan of the Ollama store, both
ComfyUI model trees and the HuggingFace cache found no YOLO/DETR/SCRFD weights at all — the only `.onnx`
files are Kokoro TTS and Whisper).

* `tests/test_embeddings.py` (15): corpus shape, a bag-of-words baseline ≥ 90 %, a constant embedder
  that cannot rank (and says so), degraded vs unsupported verdicts, the llama.cpp response shape, an
  HTTP refusal surfacing as `EmbeddingError`, the proxy regression, the prefix reaching the model, the
  capability grant/withhold, slot resolution from a record and refusal without one, and both CLI exits.
* `tests/test_dashboard.py` (1 new): the embeddings section renders top-1, margin, separation and dim.

## Consequences

Positive: the slot is resolved by evidence, the metric distinguishes "near-miss" from "no idea", and a
refusal is recorded rather than looking like a missing file. The proxy fix applies to every future
loopback client, with a test that fails if the guard is dropped.

Negative: **36 texts are a floor, not a distribution.** My own vocabulary authored both the states and
the paraphrases, so these numbers are an upper bound on this corpus, not a prediction for a game's
screen descriptions. Two candidates exist now, but `bge-small-en-v1.5` in the HuggingFace cache is a
config-only snapshot with no weights, so there is still no third opinion. The corpus is text-only: a
*screenshot* embedder — which is what novelty detection on frames would want — needs a vision encoder
and a different bench. And the min margin is +0.009 for the winner: one item separates nomic's
perfect run from a tie, so a downstream novelty threshold must be calibrated on real data, not copied
from this run.
