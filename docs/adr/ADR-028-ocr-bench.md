# ADR-028 — OCR is a bench of its own

**Status:** Accepted · 2026-11-19

## Context

FR-12.10 lists OCR alongside grounding, state classification and action agreement, but the bench only
asked *where* things are. Handing a document-OCR model a target-point corpus scores the wrong task: a
layout model looks illiterate, and a grounding model asked to transcribe looks equally broken. The
folder now contains two OCR models (`surya-2`, `MiniCPM-OCR-1.0`), so "looks broken" would have been
recorded as a fact about them.

## Decision

**1. Text, not points.** `bench/ocr.py` scores a transcription against known lines with three numbers:
normalised **exact match** (case and punctuation ignored), **character error rate**, and **line
recall** (fraction of expected lines found anywhere in the output). A HUD line either reads
`HEALTH 87` or it does not; per-character credit hides the failure that matters — a number read as
another number.

**2. A prompt-only adapter.** `cognition/ocr_model.py` posts an OCR instruction with the image and
returns the text content. It is deliberately *not* `HttpGroundingModel`: the two paths differ from the
prompt down, so a model that transcribes well and grounds badly is visible rather than averaged. Same
transport rules: standard library, loopback bypasses `HTTP_PROXY`, transport failures raise instead of
returning `""` (an empty string would score as "read nothing").

**3. A synthetic HUD corpus.** Four 640×360 crops drawn in a 40 px font — level/score/health, pause
menu, collect counter, game-over — with their lines as ground truth. `ocr-bench --make-corpus` writes
them so the run is reproducible from the CLI.

**4. Separate results directory.** `bench/ocr-results/<name>.json`, tagged `"kind": "ocr"`, so OCR
runs never enter the grounding leaderboard. Mixing metrics that measure different tasks is how a
leaderboard becomes decorative.

## Results on the real server

```
MiniCPM-OCR-1_0-Q4_K_M   exact 100.0% · CER 0.000 · lines 100.0% · p50 7059 ms · 4 items
surya-2                  exact   0.0% · CER 3.640 · lines   0.0% · p50 1845 ms · 4 items
```

**MiniCPM-OCR is perfect on this corpus** — all twelve lines, every crop, no punctuation noise, at
7 s per crop. That is the first task in the harness where a local model is simply *good*.

**Surya answered with layout JSON**, not text:

```json
[{"label": "Text", "bbox": "73 148 314 250", "count": 10}, …]
```

A stricter prompt ("plain text only, no JSON, no boxes") produced the same boxes, so this GGUF behaves
as a layout detector rather than a transcriber. CER 3.64 is the correct *text* score for a model that
did not produce text; it needs either a box-aware bench with a second recognition pass, or a rebuild
with the recognition head.

## Consequences

Positive: OCR is measurable with two numbers a person can defend; MiniCPM-OCR at 100 % gives the
semantic tier a credible way to read HUD values; surya's failure mode is documented instead of being
recorded as "0 % accurate".

Negative: **four synthetic crops in one font is a smoke test, not a benchmark.** Real HUDs have
outlined fonts, drop shadows, localisation, and numbers that change every frame; 100 % here means
"this model can read clean text", not "this model can read *the game*". The corpus also has no
per-line timings or boxes, so a box-aware model cannot be scored properly yet.

## Alternatives rejected

| Option | Why not |
|---|---|
| Score OCR with the grounding corpus | different task; the numbers would mean nothing |
| One blended "quality" score | hides which half failed; CER and exact match disagree usefully |
| Accept surya's JSON as text | scores the harness's tolerance, not the model's reading |
| Punish punctuation and case | OCR is judged on content here; formatting is a separate concern |
| Reuse the grounding adapter | its JSON contract would force OCR answers into a shape they do not have |

## Verification

* `tests/test_ocr.py` (11): normalisation, Levenshtein and CER maths, line recall, exact/partial
  scoring, corpus generation and reload, a broken manifest naming the item, the runner across exact /
  partial / failing items, the saved report, the adapter's posted prompt (system + image part), and the
  CLI corpus writer.
* Live: `ocr-bench --corpus out/ocr-corpus` against both models, results as above.
