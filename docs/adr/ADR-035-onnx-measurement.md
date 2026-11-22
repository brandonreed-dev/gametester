# ADR-035 — ONNX models are measured by records, and 10 ms is not renegotiated

**Status:** Accepted · 2026-11-19

## Context

`reflex.detector` has required `[object_detection, onnx]` with `max_latency_ms: 10` since the registry
was written, and it has always failed with "not on disk". The models folder now contains two YOLO
exports (`Yolo26n`, `Yolo-v10n`), a DETR export, an ImageNet classifier, two text encoders, a reranker,
and a vision encoder. `onnxruntime` is not installed in the project venv, but it is installed in the
system Python, so measurement is possible today and deployment is a separate question.

## Decision

**1. The runtime is a tool; the record is the truth.** `testerd onnx-bench` loads each file, builds a
feed from its *declared* input shapes, warms up, and measures p50/p95. It writes one record per model
(`kind: onnx`). The resolver reads records — exactly as it reads grounding, OCR, text, swap and
embeddings records — so a machine without `onnxruntime` can still resolve slots from measurements
another machine produced. When the runtime is missing, the command says so and exits 2.

**2. Capability comes from the graph's shape signature, and only a model that ran may claim it.** A
detector is "an image input plus an output whose last dimension is 4 or 6 at rank 3" — YOLO26n's
`(300, 4)` boxes and YOLOv10n's `(300, 6)` boxes both qualify. A broken graph reports only `onnx`, with
the error in the record. That keeps `declared_capabilities` (what the file claims) separate from
`capabilities` (what it did).

**3. The latency is measured at the exported input size, and the budget is not renegotiated.** Both
YOLOs export a fixed 640×640 input. At that size on CPU: **Yolo26n 19.4/21.0 ms, Yolo-v10n 24.5/25.0
ms** p50/p95. The reflex budget is 10 ms, so the slot *refuses*, and the refusal now says
`p95 21 ms > 10 ms` instead of `not on disk (pinned alias)`. Resizing by feeding a smaller tensor is not
possible with a static export, and silently relaxing the constraint to make a model fit would be
measurement theatre — the estimator in the spec is about intercepting a moving target, not about what a
file happens to cost.

**4. A shape-level classifier is not a frame classifier.** `mobilenet_v2_1.4_224` infers
`frame_classifier` from its `(1, 1001)` logits, but it was trained on ImageNet and has never been
measured on a game frame. `reflex.policy` stays unresolved: `screen-state-v1` is still not on disk, and
substituting a shape-compatible model would be exactly the kind of unmeasured guess the resolver
exists to prevent.

## Evidence

Measured with onnxruntime 1.20.1 (CPU), system Python 3.11, 12 timed runs after 3 warm-ups:

| Model | Size | p50 / p95 | Capabilities | Verdict |
|---|---|---|---|---|
| `Yolo26n` | 9.4 MB | 19.39 / 21.04 ms | onnx, image_encoder, object_detection | loads, over budget |
| `Yolo-v10n` | 9.0 MB | 24.48 / 24.96 ms | onnx, image_encoder, object_detection | loads, over budget |
| `detr-resnet-50_q4` | 102.9 MB | — | onnx | **fails**: quantized Conv channel mismatch |
| `mobilenet_v2_1.4_224` | 23.3 MB | 2.86 / 3.13 ms | onnx, image_encoder, frame_classifier | loads; ImageNet classes only |
| `bert-tiny` | 16.7 MB | 0.13 / 0.14 ms | onnx, text_encoder | loads; 128-dim |
| `ettin-reranker-32m-v1` | 121.8 MB | 2.13 / 2.58 ms | onnx, text_encoder | loads; needs a pooling/score head |
| `MS-Marco-MiniLM-L6-v2` | 86.8 MB | 1.13 / 1.40 ms | onnx, text_encoder | **cross-encoder reranker** (logits `(1,1)`), not an embedder |
| `nomic-embed-vision-v1.5_q4` | 59.1 MB | 81.95 / 85.90 ms | onnx, image_encoder | loads; too slow for reflex on CPU |

`testerd slots` now reports:

```
reflex.detector: unresolved · refused 2
  refused Yolo26n: p95 21 ms > 10 ms
  refused Yolo-v10n: p95 25 ms > 10 ms
```

* `tests/test_onnx.py` (7): capability inference for detector/text/classifier shapes, declared-type
  feeds, record loading, record→candidate mapping (including a failed record keeping no capability),
  the real refusal reasons, the same record resolving at 8.5 ms, and the missing-runtime message.

## Consequences

Positive: the reflex gap is now a number and a specific cause (CPU, 640 px, no int8 export), not a
missing file. Any future detector — int8, GPU EP, 320 px export — is a record away from being judged.
The same path can carry a measured `frame_classifier` once labelled frames exist.

Negative: **no accuracy was measured.** A detector that predicts nothing scores the same latency as one
that predicts everything; without labelled game frames the bench can only prove it runs and how fast.
The measurement is CPU-only on a 16-thread laptop; `onnxruntime-gpu` or dynamic int8 quantization would
change the numbers, and neither is installed. DETR is unusable as shipped, and `MS-Marco` is misnamed
for its use here. And the system python carrying `onnxruntime` differs from the project venv, so the
`onnx-bench` command cannot run there until the optional dependency is installed; the records in
`bench/onnx-results` are what this repository currently stands on.
