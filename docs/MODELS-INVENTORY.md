# Model inventory — what is on disk, and what the harness can use

Scanned on 2026-11-19 across:

- `~/.ollama/models` (blobs, manifests, `.studio_links`)
- `~/AI-Tools` (including `New folder/laya`, `whisper-small`, `Kokoro-82M-ONNX`)
- `%LOCALAPPDATA%/Comfy-Desktop/ComfyUI-Shared/models`
- `~/Documents/ComfyUI/models`
- `~/.cache/huggingface/hub`

## Used by the harness

| Model | Where it was found | Slot | Evidence |
|---|---|---|---|
| `nomic-embed-text-v1.5` (GGUF, 262 MB, 768-dim) | Ollama `.studio_links/4af7a637b0/`, **hardlinked** to `models/text/` | `embedder` — chosen | 100 % top-1, margin +0.211 (min +0.009), p95 25 ms |
| `embeddinggemma-2-Q8_0` (GGUF, 310 MB, 768-dim) | already in `models/text/` | `embedder` — second | 94.4 % top-1, min margin −0.028, p95 30 ms |
| **`bge-small-en-v1.5`** (ONNX, 32 MB, 384-dim) | `models/misc/bge-small/` with `vocab.txt` | **`embedder` — third, fastest** | **100 % top-1**, min margin +0.002, **p50 2.7 ms / p95 6.4 ms**, CLS pooling; novelty threshold 0.80 (ADR-040) |
| `qwen2.5-coder-1.5b` (GGUF, 986 MB) | Ollama `.studio_links/75df14389c/`, hardlinked | `planner` — measured fallback | 100 % valid/actionable, 4/4 correct, 368 ms |
| **`Julia-1-Q8_0`** (ModernBERT/Laya, 160 MB) | `models/misc/`, needs a tokenizer override | **`router.decision` — chosen** | choice 5/5, **Brier 0.0023**, p50 29 ms / p95 44 ms |
| `d1-Omni-2B-Q8_0` (2 B decision model) | `models/text/` | `router.decision` — measured, refused | 8/8 correct but p95 497 ms > 120 ms |
| `Yolo26n`, `Yolo-v10n` (ONNX, 9 MB) | `models/misc/` | `reflex.detector` — **refused on latency** | 18.5/20.3 ms and 22.3/23.1 ms p95 at 640 px CPU vs a 10 ms budget |

Ollama stores blobs by digest, but `.studio_links/<hash>/<name>.gguf` are readable hardlinks. Linking
one into a scanned folder costs no space (same volume, link count 3: blob, studio link, ours):

```powershell
cmd /c mklink /H C:\Users\brand\.lofiaistudio\models\text\nomic-embed-text-v1.5.gguf `
  C:\Users\brand\.ollama\models\.studio_links\4af7a637b0\nomic-embed-text-latest.gguf
```

## Text-model comparison (router/planner tasks, 6 tasks, 4 with agreed answers)

Every model below was measured with the same six tasks, `--reasoning-budget 0`, 256 tokens. All rows are
`bench/text-results/` records.

| Model | Size | valid | correct | p50 | Notes |
|---|---|---|---|---|---|
| `Qwen2.5-0.5B-Instruct-IQ2_M` | 0.5 B | 100 % | 3/4 | **83 ms** | router (fits 120 ms); gated 1.2 GB VRAM |
| `MiniCPM-V-4_7-1B` | 1 B | 100 % | 3/4 | 179 ms | VLM, fast |
| **`Qwen3.5-0.8B-Artemis`** | 0.8 B | 100 % | **4/4** | **192 ms** | fastest 4/4 |
| `tev1-0.8b` | 0.8 B | 83.3 % | 3/4 | 243 ms | choice-biased, score head weak |
| `Tev1-08B-Q8` | 0.8 B | 83.3 % | 3/4 | 267 ms | |
| `LFM3-Omni-2B-Q4_K_M` | 2 B | 100 % | **4/4** | 319 ms | vision bundle |
| `Ternary-Bonsai-2-2B-Q2_0` | 2 B (2-bit) | 100 % | **4/4** | 341 ms | best size/accuracy ratio |
| `LFM3-VL-2B-Q4_K_M` | 2 B | 100 % | **4/4** | 341 ms | |
| `qwen2.5-coder-1.5b` | 1.5 B | 100 % | **4/4** | 368 ms | planner fallback |
| `Qwen3.5-2B-UD-Q4_K_XL` | 2 B | 100 % | **4/4** | 379 ms | |
| `LFM3-1.7B-Q8_0` | 1.7 B | 100 % | **4/4** | 389 ms | needs `--reasoning-budget 0` |
| `Qwen3.8-2B-Q4_K_M` | 2 B | 100 % | **4/4** | 417 ms | |
| `Qwen3VL-4B-Instruct-Q4_K_M` | 4 B | 100 % | **4/4** | 529 ms | VLM with **no projector on disk**; measured text-only |
| `gemma-4-E4B-it-qat` | 4 B | 100 % | **4/4** | 629 ms | |
| `granite-4.2-3b-Q4_K_M` | 3 B | 100 % | **4/4** | 783 ms | needs `--reasoning-budget 0`; without it 1/6 valid (five `reasoning_only`) |
| `Qwen3.8-4B-Q4_K_M` | 4 B | 83.3 % | 3/4 | 871 ms | best at *grounding* (77.8 %) |
| `qwen3_8_4B` | 4 B | 83.3 % | 3/4 | 914 ms | duplicate export |
| `Granite4.2-8B` | 8 B | 100 % | **4/4** | 1.10 s | planner (pinned) |
| `Tev1-4B` | 4 B | 83.3 % | 3/4 | 1.19 s | |
| `qwen3_8_9B` | 9 B | 100 % | **4/4** | 1.55 s | |
| `gemma-4-E2B-it-qat` | 2 B | 33.3 % | 2/4 | 1.55 s | |
| `Qwythos-9B-v2` | 9 B | 100 % | **4/4** | 1.61 s | best at *text*, slow |
| `Ornith1.5-9B-BF16` | 9 B | 100 % | **4/4** | 2.34 s | |
| `surya-2` | — | 16.7 % | 0/4 | 2.59 s | a layout/OCR model, not a JSON planner |
| `gemma4-v2` | 4 B | 16.7 % | 1/4 | 9.44 s | slow and wrong here |
| `d1-Omni-2B-Q8_0` | 2 B | — | — | — | **decision model**, not a chat model: use `/v1/systemone` |

The text tasks turned out to be **easy**: fifteen models score 4/4. That makes the bench a
*disqualifier* (it eliminates surya, gemma-4-E2B, gemma4-v2 and the Tev1s) rather than a ranker;
latency, VRAM and grounding are what separate the survivors. The router's 120 ms budget is the reason
`Qwen2.5-0.5B` keeps the slot at 3/4 while faster-bigger models sit unused.

## Decision models (`/v1/systemone`)

| Model | Size | Correct | Brier | Confidence | p50 / p95 | Verdict |
|---|---|---|---|---|---|---|
| **`Julia-1-Q8_0`** | 160 MB | 6/8 — choice 5/5, score 0/2 | **0.0023** | 0.785 | **29 / 44 ms** | `router.decision` |
| `Laya-Q8_0` | 449 MB | 7/8 — choice 6/6, score 1/2 | 0.0827 | 0.675 | 127 / 181 ms | refused: worse and slower than Julia |
| `d1-Omni-2B-Q8_0` | 2 B | 8/8 | 0.0731 | 0.792 | 465 / 497 ms | refused: over the 120 ms budget |

Julia load recipe (required — the converter wrote a metaspace prepend scheme that llama.cpp rejects for
BPE):

```
llama-server --model Julia-1-Q8_0.gguf \
  --override-kv tokenizer.ggml.metaspace.prepend_scheme=str:never
```

Request shape: `{"state": "...", "questions": {"q": {"instructions": "...", "type": "choice",
"criteria": {"label": "description"}}}}`; `type: "score"` takes an array of 2–10 levels. The response is
`answers.q.{choice|score, probabilities, confidence}`. Julia's **choice** head is excellent; its
**score** head is inverted on this set (idle menu scores 2.4/3, critical health 1.35/3), so only choice
questions are trustworthy.

## `models/misc` — ONNX and GGUF, measured

ONNX records live in `bench/onnx-results/`; the bench needs `onnxruntime`, which the project venv does
not have (the system Python 3.11 does):

Numbers below are one 12-run probe; CPU latency varies ±15 % between runs on this laptop.

**Detectors** (reflex needs ≤ 10 ms at the exported size):

| File | Size | p50 / p95 | Outputs | Verdict |
|---|---|---|---|---|
| `Yolo26n.onnx` | 9.4 MB | **20.2 / 20.9 ms** | `(300, 4)` boxes + logits | fastest detector, still over budget |
| `detr-resnet-50_q4.onnx` | 102.9 MB | 22.6 / 23.6 ms | `(100, 92)`, `(100, 4)` | loads (after the probe's own feed bug was fixed: `[1,1,1,1]` → `[1,3,224,224]`) |
| `Yolo-v10n.onnx` | 9.0 MB | 24.6 / 26.4 ms | `(300, 6)` rows | end-to-end |
| `LibreYOLO9t.onnx` | 8.1 MB | 26.4 / 28.1 ms | fully symbolic `[b, ?, ?]` | detector recognised by **name**; the shapes carry no proof |
| `Yolos-Tiny_q4.onnx` | 7.4 MB | 33.2 / 43.7 ms | `(100, 92)`, `(100, 4)` | ViT detector, slowest of the small ones |
| `dfine-s-coco_quantized.onnx` | 10.7 MB | 49.3 / 54.6 ms | `(300, 80)`, `(300, 4)` | DETR-family; small file, not fast |
| `bobby-control-detector.onnx` | 76.9 MB | 175.3 / 177.8 ms | detection head | loads; ~17× over budget |
| `rtdetr_v2_quantized.onnx` | 20.0 MB | 164.5 / 179.9 ms | `(300, 4)` + logits | RT-DETR v2, 640 feed |
| `LibreTinyFormers.onnx` | 43.7 MB | 169.8 / 181.3 ms | symbolic | named detector; same family as LibreYOLO |
| `Yolov10m_quantized.onnx` | 15.1 MB | 179.8 / 205.5 ms | `(300, 6)`-style | the *m* variant: ~8× the nano's cost |
| `rfdetr_nano_quantized.onnx` | 27.5 MB | 288.9 / 309.0 ms | `(300, 4)`, `(300, 91)` | **needs a 640 feed**: TopK(300) over a 224 grid is 196 tokens (fixed in the probe) |
| `yolov10n_int8.onnx` | 2.5 MB | — | — | **does not run**: `ConvInteger(10)` is not implemented by ORT's CPU (or Azure) EP |

**None meets the 10 ms reflex budget.** The fastest is Yolo26n at ~21 ms p95 on CPU; the 640 px exports
cannot be fed smaller tensors. The int8 export that was supposed to solve this does not run at all:
`yolov10n_int8.onnx` keeps its quantised convolutions as `ConvInteger`, which ORT's CPU EP (and the
Azure EP wrapper) does not implement — a latency result does not exist to compare. Producing a QDQ
build (`QLinearConv`) needs the `onnx` package, which is absent here and cannot be installed
(PyPI blocked), so the next honest attempts are a 320 px export or a CUDA/DML execution provider.

**Classifiers** (reflex.policy would need a *screen-state* classifier, ≤ 4 ms):

| File | Size | p50 / p95 | Output | Verdict |
|---|---|---|---|---|
| `mobilenetv2-10.onnx` | 13.3 MB | **1.67 / 1.73 ms** | 1000 classes | ONNX-zoo naming (`input`/`output`); recognised by shape |
| `mobilenet_v2_1.4_224.onnx` | 23.3 MB | 2.79 / 2.93 ms | 1001 classes | ImageNet |
| `mobilenetv4_quantized.onnx` | 3.7 MB | 10.3 / 10.5 ms | 1000 classes | smallest file, slower than v2 here |

They pass the 4 ms budget but classify ImageNet classes, not game screens; `reflex.policy` stays
unresolved because substituting one would be an unmeasured guess (ADR-035).

**Text and image encoders**:

| File | Size | p50 / p95 | Shape | Verdict |
|---|---|---|---|---|
| `bert-tiny.onnx` | 16.7 MB | 0.29 / 0.57 ms | 128-dim hidden | loads |
| `MS-Marco-MiniLM-L6-v2.onnx` | 86.8 MB | 3.16 / 3.53 ms | logits `(1,1)` | **cross-encoder** reranker, not an embedder |
| `bge-small-en-v1.5_quantized.onnx` + `vocab.txt` | 32.4 MB | **3.56 / 4.73 ms** | `(seq, 384)` hidden | **measured end-to-end**: WordPiece + CLS pooling + L2 gives **100 % top-1**, margin +0.157 (min +0.002), p50 2.7 / p95 6.4 ms over the 36-text corpus (ADR-037) |
| `paraphrase-mpnet-base-v2_qint8_arm64.onnx` + mpnet vocab | 105.0 MB | 9.08 / 12.15 ms | `(seq, 768)` hidden | **97.2 % top-1**, margin +0.263 (min −0.042), p50 **5.7 / p95 7.6 ms** with mean pooling; the `arm64` suffix does not stop x86, but the model needs its own 30 527-token vocab (`models/vocab/paraphrase-mpnet-base-v2.txt`) |
| `e5-base-v2_O4.onnx` + `vocab.txt` | 207.7 MB | 44.9 / 74.9 ms | `(seq, 768)` hidden | **100 % top-1**, margin +0.087 (min +0.017), p50 52.8 ms with mean pooling; accurate but slower than nomic, and E5's `query:`/`passage:` prefixes are not used |
| `ettin-reranker-32m-v1.onnx` | 121.8 MB | 4.17 / 4.28 ms | `(seq, 384)` hidden | reranker base, needs a score head |
| `nomic-embed-vision-v1.5_q4.onnx` | 59.1 MB | 86.3 / 89.3 ms | `(197, 768)` | image encoder; too slow for reflex on CPU |

The tokenizer for `bge-small` came with the model (`vocab.txt`, `tokenizer.json`); mpnet's did not, so its
vocab was fetched from the model repository and committed as `models/vocab/paraphrase-mpnet-base-v2.txt`.
`testerd onnx-embed-bench` runs the same retrieval corpus as the HTTP embedders: `bge-small-en-v1.5` is
100 % top-1 at 2.7 ms, `paraphrase-mpnet` is 97.2 % at 5.7 ms with the strongest margin of the set, and
`e5` is 100 % but 52.8 ms. The pinned order stays **nomic → bge → paraphrase → embeddinggemma → e5**:
nomic and e5 share 100 %, nomic wins on latency, bge wins the second slot on the same 100 % at 2.7 ms,
and paraphrase earns third over embeddinggemma's 94.4 % (ADR-042).

**GGUF vision bundles in the same folder** (measured elsewhere):

| File | Size | Verdict |
|---|---|---|
| `Granite-Vision-3.3-2B-BE` + `mmproj-…-BE` | 1.5 GB + 853 MB | big-endian; llama.cpp refuses it (`runtime-plan` warns) |
| `SmolVLM2-256M-Video-Instruct` + `mmproj-…-Q8_0` | 131 + 104 MB | loads and sees; grounding 0/9, OCR 25 % exact / CER 1.216, text 1/6 actionable — a describer, not an instruction-follower |
| `Qwen3VL-4B-Instruct-Q4_K_M` | 2.5 GB | **no projector under `models/`** — text 100 % at 529 ms; vision untested, not failed |
| `KORMo-VL_KORMo-Web-4B-Q4_K_M` + `mmproj-…-bf16` | 2.95 GB + 645 MB | pairing fixed (`imatrix` is auxiliary, not a base); grounding **0/15** (`{"x":500, 470}` — missing `"y"`), OCR **62.5 %** exact / CER 0.375 on 8 crops at 3.58 s |

`testerd slots` now reports the refusal with the measured number:

```
reflex.detector: unresolved · refused 2
  refused Yolo26n: p95 21 ms > 10 ms
  refused Yolo-v10n: p95 25 ms > 10 ms
```

Accuracy for any of these needs labelled game frames, which do not exist yet; the bench measures that
a graph runs and how fast, not whether its boxes are right.

## The UI corpus and its consumers (ADR-038, ADR-040)

`testerd ui-corpus` renders 15 labelled screens (menu/hud/shop/pause/dialog × easy/medium/hard) with
real text, buttons, bars, a minimap decoy, a disabled button and thumb occlusion, and emits both bench
corpora. `--from-dir` imports real screenshots through the same labels file.

Grounding on the corpus (centre 24 px / inside the control):

| Model | Centre | Inside | easy | medium | hard | p50 |
|---|---|---|---|---|---|---|
| **Qwen3.8-4B + mmproj** | 60 % | **93 %** | 4/5 | 3/5 | 2/5 | 30.1 s |
| Ornith1.5-9B | 53 % | 73 % | 2/5 | 3/5 | 3/5 | 44.6 s |
| Qwythos-9B | 27 % | 67 % | 1/5 | 2/5 | 1/5 | 63.0 s |
| LFM3-VL-2B | 13 % | 13 % | 1/5 | 0/5 | 1/5 | 15.5 s |
| Qwen3.5-2B | 7 % | 7 % | 1/5 | 0/5 | 0/5 | 19.8 s |
| Qwen3.5-0.8B-Artemis | 7 % | 7 % | 1/5 | 0/5 | 0/5 | 8.9 s |
| LFM3-Omni, MiniCPM-V-1B, Ternary | 0 % | 0 % | — | — | — | — |

`MiniCPM-OCR` reads the 30 UI crops at **100 % exact, CER 0.000, p50 88 ms** — the OCR slot's claim now
holds on varied fonts and layouts, not just four hand-made crops.

`sim-novelty` enrols two phrasings per state and tests held-out and unseen ones:

| Embedder | Threshold | Match | Novelty P | Novelty R | p50 |
|---|---|---|---|---|---|
| nomic-embed-text-v1.5 | 0.70 | 94.4 % | 88.9 % | 88.9 % | 12.6 ms |
| bge-small-en-v1.5 (ONNX) | 0.80 | 94.4 % | 90.0 % | 100 % | 2.5 ms |

Both miss the same paraphrase ("the game's front menu, before any gameplay"), and below 0.7 nearly every
unseen screen is called known — the threshold is the detector.

`models/launch.yaml` (ADR-039) carries the flags measured models need at launch: Julia's tokenizer
override, LFM3's `--reasoning-budget 0`, and the same for `granite-4.2-3b` (without it, five of six text
tasks emit thinking and no answer).

## What did not load, and why (with the exact reason)

| File | Failure | Meaning |
|---|---|---|
| `Qwen3.5-4b.gguf`, `Qwen3.5-9b.gguf` | `qwen35.rope.dimension_sections has wrong array length; expected 4, got 3` | converter/runtime mismatch in this llama.cpp build (b12556); both are vision bundles that would otherwise be prime semantic candidates |
| `Granite-Vision-3.3-2B-BE` + mmproj | big-endian GGUF | llama.cpp refuses BE files (`runtime-plan` warns); needs a re-conversion |
| `SmolVLM2-256M-Video-Instruct` + mmproj | **loads now**, but fails every structured task | with its projector it *sees* the frame and describes it ("black background with a white square"); asked for the grounding JSON it answers prose, and `response_format: json_object` makes it invent unrelated video-metadata JSON (YouTube URL, 2021 timestamp). Cold image request ≈ 8.5 s, warm identical request 236 ms. Discovery used to call it a video *generator* because its name contains "video"; fixed (`instruct`/`chat`/`vlm` names are understanding models, §9.2) |
| `Julia-1-Q8_0` without override | `metaspace prepend_scheme 'always' is not supported for BPE vocab` | converter-side tokenizer tag; load with `--override-kv tokenizer.ggml.metaspace.prepend_scheme=str:never` |
| `d1-Omni` on `/v1/chat/completions` | `This model is a decision model without text generation, use /v1/systemone` | not a failure — the model belongs on the decision endpoint (ADR-036) |
| `surya-2`, `gemma4-v2`, `gemma-4-E2B` | load, but 0–2 of 4 JSON tasks | wrong tool for structured routing; surya is a layout/OCR model |
| `yolov10n_int8.onnx` | `Could not find an implementation for ConvInteger(10)` | the int8 export is un-runnable on ORT CPU/Azure EPs; no latency number exists, so it cannot be ranked (ADR-042) |
| `KORMo-VL_KORMo-Web-4B` on the UI corpus | 15/15 grounding errors; the model writes `{"x":500, 470}` — a missing `"y"` key | it is close to the contract, which is worse than far: every screen failed parse, two by out-of-range |
| `Qwen3VL-4B-Instruct` vision | no `mmproj-*Qwen3VL*` anywhere under `models/` | the architecture is multimodal, the bundle is not; measured text-only at 100 %/529 ms |

## Near misses, and why they are not wired

| Find | What it is | Why not |
|---|---|---|
| `bge-small-en-v1.5` (HF cache) | text embedder, 384-dim | **weights missing** — the snapshot has `config.json` and `modules.json` only |
| Laya (`AI-Tools/New folder/laya`) | multilingual text classification / routing, 842 MB safetensors, ~33 ms | needs torch + the `laya` package, not a llama.cpp graph; the router/judge slots are already filled by measured LLM benches |
| Whisper small (ONNX), Kokoro TTS (ONNX), Qwen3-ASR, Qwen3-TTS, Spark-TTS | audio in / audio out | no audio slot in the registry |
| ComfyUI checkpoints (`flux1-schnell-fp8` 17 GB, SDXL turbo, Hunyuan 3D) | image generation | generation, not perception |
| Qwen-Image 2.1, Wan2.2, MiniMax-H3 (HF cache) | image / video generation | same |
| Ollama duplicates (`qwen3.5-4b/9b`, `qwen3.8-4b` distill, `ornith-1.5-9b`, `qwythos`, `granite4.2`, `gemma4-e4b`, `lfm3-omni`) | the same bundles already in `models/text/` | duplicates of measured models |
| `granite4.1-8b`, `qwen2.5-coder-1.5b`, `tev1-0.8b` | older planner, code-tuned, smaller Tev1 | `qwen2.5-coder` and `tev1` are now measured (above); granite4.1 remains an unmeasured older planner |
| `gemma-4-12B-it-MTP-Q8_0.gguf` (465 MB) | multi-token-prediction *draft* head | needs its base model; not a slot |
| **ONNX visual detectors** | `Yolo26n`, `Yolo-v10n` in `models/misc` | they load, but 21/25 ms p95 on CPU against a 10 ms budget — measured and refused (ADR-035); a 320 px or int8 export is the next attempt |

## Pointing the harness at another folder

`testerd models --models <dir>`, `testerd slots --models <dir>`, `testerd bench --corpus <dir>` and
`testerd embeddings-bench --url ...` take paths; nothing is hardcoded to `~/.lofiaistudio`. A new GGUF
needs a measurement before a slot will accept it — that is the point of the resolver.
