# ADR-042 — Second model batch: int8 does not mean runnable

**Status:** Accepted · 2026-11-21

## Context

Eleven files arrived at once: two text GGUFs, two VLMs, one decision model, four detector ONNX exports
(one int8), and two embedding exports. The reflex slot has been waiting months for an int8 detector
under 10 ms. Each file was measured with the bench that matches its claim, and the harness was fixed
where the measurement exposed a bug in the harness rather than in the model.

## Evidence

**Text (six tasks, 4 agreed answers, `--reasoning-budget 0`, 256 tokens):**

| Model | Valid | Correct | p50 | Note |
|---|---|---|---|---|
| `Qwen3VL-4B-Instruct-Q4_K_M` | 100 % | 4/4 | **529 ms** | no projector on disk; text-only |
| `granite-4.2-3b-Q4_K_M` | 100 % | 4/4 | 783 ms | **without the flag: 16.7 % valid, five `reasoning_only`** |

**Decision (`/v1/systemone`, 8 typed questions):** `Laya-Q8_0` scores 7/8 (choice 6/6, score 1/2), Brier 0.0827,
127 ms p50 / 181 ms p95 — worse-calibrated and 3× slower than `Julia-1-Q8_0` (6/8, 0.0023, 44 ms p95).
No slot change.

**Vision:** `KORMo-VL_KORMo-Web-4B` (with its projector, after the pairing fix) fails grounding **15/15**:
it writes `{"x":500, 470}` — a missing `"y"` key — on every screen, two answers also out of range, at
28.1 s p50. Its OCR is real but uneven: **62.5 % exact, CER 0.375, 3.58 s** on eight UI crops, with HUD
text perfect and the three-button crop empty. `Qwen3VL` cannot be tested on vision at all because no
projector exists anywhere under `models/`.

**Embeddings (same 36-text corpus, mean pooling where the model expects it):**

| Model | Top-1 | Margin | p50 / p95 | Note |
|---|---|---|---|---|
| `paraphrase-mpnet-base-v2_qint8_arm64` | 97.2 % | **+0.263** (min −0.042) | **5.7 / 7.6 ms** | runs on x86; needs the model's own 30 527-token vocab |
| `e5-base-v2_O4` | **100 %** | +0.087 (min +0.017) | 52.8 / 74.9 ms | accurate, slower than nomic; prefixes unused |

**Detectors (CPU, 640 feed where the graph needs it):**

| File | p50 / p95 | Verdict |
|---|---|---|
| `rtdetr_v2_quantized` | 164.5 / 179.9 ms | loads; 18× over budget |
| `bobby-control-detector` | 175.3 / 177.8 ms | loads; 18× over budget |
| `LibreTinyFormers` | 169.8 / 181.3 ms | loads; 18× over budget |
| `rfdetr_nano_quantized` | 288.9 / 309.0 ms | needs 640 (TopK 300 > 196 tokens at 224) |
| **`yolov10n_int8`** | **no number** | `ConvInteger(10)` unimplemented on ORT CPU and Azure EPs |

## Decision

**1. The int8 detector is refused on operator support, not latency.** A number cannot be reported
because the graph never runs. ORT's CPU EP has no `ConvInteger` kernel, and this export keeps its
quantised convolutions in that form rather than `QLinearConv`. The reflex slot stays unresolved and its
reason sharpens: the next attempts are a QDQ export, a 320 px export, or CUDA/DML — in that order.

**2. Harness bugs are fixed before model verdicts.** Two findings belonged to the probe:
- `dummy_feed` used 224 for every dynamic image input; RF-DETR's `TopK(k=300)` over a 14×14 grid needs
  196 → 300 is impossible. Detector names now get **640**, and RF-DETR runs (289 ms).
- `*-imatrix.gguf` was classified as a **base**, which made KORMo's projector "ambiguous" and left the
  VLM vision-less. `imatrix` is now an auxiliary role; the projector pairs.

**3. Launch flags stay data.** `granite-4.2-3b-Q4_K_M` joins `models/launch.yaml` with
`--reasoning-budget 0`; it is the third measured model that cannot be used without a flag, and the same
`reasoning_only` trap as LFM3 (ADR-030 correction, ADR-039).

**4. Embedder order changes by measurement, not by novelty.** nomic keeps the slot (100 %, 25 ms p95).
bge keeps second (100 %, 3.6 ms). **paraphrase-mpnet moves to third** over embeddinggemma: 97.2 % vs
94.4 %, at 5.7 ms and the strongest margin in the set. e5 joins last (100 % but 52.8 ms).

## Negative

The OCR result rests on **eight** crops, not thirty; the full set takes ~15 minutes per VLM and this one
was already rejected on grounding. Text results are one run per model. KORMo's malformed key may be a
prompt-template mismatch rather than a capability limit — its own web-agent format was never tried, and
that is the honest reading. `Qwen3VL`'s vision is **untested**, not bad; a projector would settle it.
`paraphrase-mpnet`'s `arm64` name is not a guarantee that every machine can run it — this CPU can.
Accuracy for the detectors remains unmeasured: the bench proves a graph runs and how fast, not whether
its boxes are right, and there are still no labelled game frames.
