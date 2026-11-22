# ADR-037 — A tokenizer is half the model

**Status:** Accepted · 2026-11-20

## Context

`bge-small-en-v1.5_quantized.onnx` probed clean at 3.6 ms but could not be measured: the ONNX graph was
there and no vocabulary was, so the file was recorded as "loads and is fast, but unusable". With
`vocab.txt`, `tokenizer.json`, `config.json` and `special_tokens_map.json` beside it, the missing half is
a WordPiece tokenizer. None of `tokenizers`, `transformers` or `sentence-transformers` is installed in the
project venv, and the HuggingFace cache only ever had `config.json` + `modules.json`.

## Decision

**1. Implement BERT WordPiece, don't take a dependency.** `bench/onnx_embed.py` normalises (clean,
lowercase, NFD accent stripping), splits on whitespace and punctuation, applies greedy longest-match
WordPiece with `##` continuations and `[UNK]` fallback, and wraps with `[CLS]`/`[SEP]` under a max
length. A 30 k-token vocabulary makes this small enough to unit-test exactly, and it keeps the bench
runnable in the venv that has no ML libraries.

**2. Pool the way the model was trained.** BGE uses CLS pooling; the embedder takes the first token's
hidden state and L2-normalises (mean pooling is offered for other exports). The bench then reuses the
same 9-state / 36-text retrieval corpus as the HTTP embedders, so the comparison is like-for-like.

**3. A measurement can be a candidate without a bundle.** bge is an ONNX file, not a GGUF bundle, so
`candidates_from` never saw it and the resolver refused it as `not on disk (pinned alias)` despite a
scored record. Embeddings records now contribute a standalone candidate when no bundle owns the alias.

**4. Pinned order stays evidence-based.** nomic keeps the slot: same 36/36 top-1, stronger margins
(min +0.009 vs +0.002, separation +0.344 vs +0.267), and it is servable through the existing HTTP
runtime. bge is second: 5× faster and half the dimension, but it needs the in-process ONNX path.

## Evidence

`bge-small-en-v1.5_quantized` + `vocab.txt`, CLS pooling, max length 128, onnxruntime 1.20.1 (CPU):

```
bge-small-en-v1.5: top1 100.0% · margin +0.157 (min +0.002) · separation +0.267 ·
dim 384 · p50 2.7ms · p95 6.4ms · 36 text(s) · scored
```

| Embedder | Top-1 | Mean margin | Min margin | Separation | Dim | p50 | p95 |
|---|---|---|---|---|---|---|---|
| nomic-embed-text-v1.5 (HTTP) | 100 % | +0.211 | +0.009 | +0.344 | 768 | 12.7 ms | 25.2 ms |
| **bge-small-en-v1.5 (ONNX, CLS)** | **100 %** | +0.157 | +0.002 | +0.267 | **384** | **2.7 ms** | **6.4 ms** |
| embeddinggemma-2-Q8_0 (HTTP) | 94.4 % | +0.133 | −0.028 | +0.247 | 768 | 17.0 ms | 29.8 ms |

* `tests/test_onnx_embed.py` (9): WordPiece continuations and punctuation, lowercase/accent stripping,
  `[UNK]`, truncation, a vocab without `[UNK]` rejected, CLS vs mean pooling (and unit norm), the feed
  shapes sent to the session, config validation, the bench writing an `embeddings` record, and the
  missing-runtime message.
* `tests/test_embeddings.py` (1 new): a measured non-bundle alias becomes a candidate, so the resolver
  chooses it instead of calling it missing.

## Consequences

Positive: a 384-dim embedder now measures 100 % top-1 at 2.7 ms in-process, and the harness can score
any ONNX BERT-shaped encoder given its vocabulary. "Unusable without a tokenizer" is now a measured
state with a known fix rather than a dead end.

Negative: **36 texts are still a demonstration.** The tokenizer implements the ASCII path of
BertNormalizer; CJK per-character splitting and full Unicode punctuation tables are not replicated, so a
multilingual vocabulary would need more work. BGE's query-side instruction prefix is not used (every
text is treated as a document), which is right for state retrieval and wrong for short queries. The
numbers include tokenisation and Python overhead, so they are not pure kernel latency. `onnxruntime`
remains an optional dependency absent from the project venv, and the embedder slot has no runtime
consumer yet — this ADR selects a model on evidence, it does not deploy one.
