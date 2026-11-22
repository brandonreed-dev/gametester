# ADR-003 — Models are data: content-addressed bundles, probed capabilities

**Status:** Accepted · 2026-11-19

## Context

The local library is a **flat folder of 26 GGUF files (69 GB)**:

```
C:\Users\brand\.lofiaistudio\models\text\
  LFM3-Omni-2B-Q4_K_M.gguf  +  mmproj-LFM3-Omni-2B-Q4_K_M.gguf
  d1-Omni-2B-Q8_0.gguf        Tev1-4B.gguf          Tev1-08B-Q8.gguf
  gemma-4-E2B-it-qat-UD-Q4_K_XL.gguf   gemma-4-E4B-it-qat-UD-Q4_K_XL.gguf
  Qwen3.5-2B/4b/9b   Qwen3.8-4B/9B   qwen3_8_4B   qwen3_8_9B
  Granite4.2-8B.gguf   Ornith1.5-9B-BF16.gguf   Qwen2.5-0.5B-Instruct-IQ2_M.gguf
  embeddinggemma-2-Q8_0.gguf
  mmproj-Qwythos-9B-v2-BF16.gguf          ← projector with no base model present
  mtp-gemma-4-E2B/E4B-*.gguf              ← draft heads for speculative decoding
  qwen-image-2.1 / Wan2.2-TI2V-5B         ← generators, out of scope
```

Facts that break a naive registry:

1. No per-model directories or manifests — discovery must be file-based.
2. Multimodal models are **bundles**: base + external projector (`mmproj-*`), optionally a draft
   head (`mtp-*`) for speculative decoding.
3. Filenames are unreliable and duplicated (`Qwen3.8-4B-Q4_K_M` vs `qwen3_8_4B`).
4. Some files are unusable alone (`mmproj-Qwythos-9B-v2-BF16.gguf`, generators).

## Decision

1. **`ModelBundle` is the unit of registration**, not a file:
   `{ base, projector?, draft?, meta, status, origin }`.
2. **Content-addressed IDs** (`sha256` of header + size) so renames and duplicates are handled;
   aliases are cosmetic.
3. **GGUF header parsing without loading**: read KV metadata (`general.architecture`,
   `general.name`, `*.context_length`, `*.block_count`, `*.embedding_length`, vision-encoder keys)
   to learn arch, params, quant, context and projector requirement cheaply.
4. **Capabilities are probed, never inferred from names**: text, image, multi-image, grounding,
   coordinate convention, audio, tools/thinking, context limit, throughput. Results cached by
   `(content_hash, runtime, runtime_version)`.
5. **Slots declare requirements**, not model names:
   `{ requires: [image, json], constraints: {max_vram_mb, min_ctx}, prefer: [grounding, p95] }`.
   The resolver picks from whatever is installed.
6. **Prompt contracts are data** (`models/contracts/*.yaml`), selected by probe results, with a
   generic fallback. Adding a model should require zero code.
7. **Runtimes are adapters**: `ollama`, `llama_cpp`, `onnx`, `openai_compat`, `manual`. Files are
   owned by the registry; execution is owned by the runtime. Any GGUF can be served by llama.cpp
   (projector + draft support) or Ollama via a generated Modelfile.
8. **Duplicate and incompleteness reporting** in the dashboard; never crash on a partial bundle.

## Consequences

**Positive**
- "Drop any model in the folder" works, including 2 GB omnis and 9 B planners.
- Bench scores are comparable across runtimes because the contract and probes are identical.
- Deleting ~11 GB of duplicate 4 B/9 B weights becomes an informed decision.

**Negative**
- Probing costs minutes on first discovery (cached afterwards).
- Coordinate-space normalization must be correct or grounding silently drifts.

## Alternatives rejected

| Alternative | Why not |
|---|---|
| Hardcoded model list | Breaks the stated requirement to plug in anything. |
| Derive capability from filename | "Omni" is not a spec; `Tev1-4B` gives nothing away. |
| One runtime (Ollama only) | Ollama cannot express every projector/draft combination. |
| Per-model prompt code | Every new model becomes a code change. |

## Verification

- AC-1: all four multimodal bundles discovered with correct projector pairing.
- AC-2: `mmproj-Qwythos-9B-v2-BF16.gguf` reported `incomplete_bundle`, no crash.
- AC-3: duplicate report identifies the 4 B and 9 B pairs by hash.
- AC-4: same bundle scores within tolerance under llama.cpp and Ollama.
- AC-5: a previously unseen GGUF is usable after `models scan && models probe`, with no code edit.
