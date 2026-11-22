# ADR-038 — The corpus is the benchmark

**Status:** Accepted · 2026-11-20

## Context

Every grounding and OCR claim in this repository rested on a corpus that could not falsify anything:
nine frames of a black canvas with one white square, and four HUD crops in one font at one size. A model
scoring 78 % on the first demonstrated it could find a rectangle; the second made every OCR model look
literate. Real screenshots are not available (no device), but "synthetic" and "trivial" are different
things.

## Decision

**1. Fifteen labelled screens that look like a game.** Five states (`menu`, `hud`, `shop`, `pause`,
`dialog`) × three difficulties, rendered with panels, labelled buttons at three sizes, icon buttons,
health bars, a minimap ring as a false-positive trap, a shop grid with a disabled button, a dialog with
two replies and a text-only SKIP label, real text from system fonts, gradients, and thumb occlusion.

**2. Difficulty is a property of the target and of the frame.** Easy targets are large buttons, medium
ones are secondary buttons or a 60 px icon, hard ones are a 76 px button, a text-only label, a
low-contrast button under a sale banner, or a control partly covered by a thumb. Occlusion is recorded as
a box and generation fails if the target centre falls inside it — a hidden centre tests guessing, not
grounding.

**3. The benches' own schemas, not a new format.** `corpus.json` (grounding), `ocr/corpus.json` (OCR) and
`manifest.json` (state, widgets, occluders, visible text). Both corpora are re-parsed with the real
`Corpus.from_dir` / `OcrCorpus.from_dir` before generation returns, so a malformed label fails at the
source.

**4. Determinism is a test.** One seed, `default_rng` only, byte-identical frames across runs; a
label-only change leaves every frame hash unchanged (verified: `menu-easy.npy` hash before and after the
SKIP fix is identical).

**5. Real screenshots are a drop-in.** `testerd ui-corpus --from-dir DIR --labels labels.json` validates a
labels file through the same schema (normalised target/box, optional OCR crops) and writes both corpora,
rejecting duplicates, missing files, out-of-bounds targets and targets outside their box by item name.

**6. Measure the tap, not just the centre.** A fixed 24 px hit radius is stricter than a real tap: several
correct answers landed 30–60 px from a button's centre and were scored misses. Records now carry
`inside_box` per item and `inside_rate` per run (denominator: every question), and the CLI prints both.

## Evidence

`MiniCPM-OCR` on 30 UI crops (varied fonts and sizes, panels, gradients, occlusion): **100 % exact,
CER 0.000, line recall 100 %, p50 88 ms**. The first run scored 90 % and exposed a **label bug** — the
dialog crop contained the SKIP label but the expected lines omitted it, so correct reading was penalised
by CER; the fix has a test.

Grounding, 15 frames, `--space top_left`, records suffixed `-ui`:

| Model | Centre 24 px | Inside control | easy | medium | hard | p50 |
|---|---|---|---|---|---|---|
| **Qwen3.8-4B + mmproj** | **60 %** | **93 %** | 4/5 | 3/5 | 2/5 | 30.1 s |
| Ornith1.5-9B | 53 % | 73 % | 2/5 | 3/5 | 3/5 | 44.6 s |
| Qwythos-9B-v2 | 27 % | 67 % | 1/5 | 2/5 | 1/5 | 63.0 s |
| LFM3-VL-2B | 13 % | 13 % | 1/5 | 0/5 | 1/5 | 15.5 s |
| Qwen3.5-2B | 7 % | 7 % | 1/5 | 0/5 | 0/5 | 19.8 s |
| Qwen3.5-0.8B-Artemis | 7 % | 7 % | 1/5 | 0/5 | 0/5 | 8.9 s |
| LFM3-Omni-2B, MiniCPM-V-1B, Ternary-Bonsai | 0 % | 0 % | — | — | — | — |

What the corpus changed:

* **Qwen3.8-4B drops from 77.8 % on squares to 60 % centre / 93 % inside** on real UI. It is still the
  best model, and the drop is mostly metric semantics (tapping a button but not its centre), not aim.
* **Bigger is not better here.** Two 9 B models are 1.5–2× slower than the 4 B and land fewer taps inside
  the control (73 % and 67 %). Qwythos, second on squares, falls to third.
* **The sub-2B VLMs fail the contract, not the aim**: three produce no parseable JSON at all, which the
  bench correctly reports as 0 % rather than ranking them by latency.
* **The difficulty ladder separates**: Qwen3.8 goes 4/5 → 3/5 → 2/5, and the one true control-level miss
  is the occluded, low-contrast shop button.

## Consequences

Positive: model rankings are now falsifiable, the OCR slot's claim is validated on text it did not see,
and a real screenshot is an import away from the identical pipeline. The `inside_rate` metric makes the
difference between "aim" and "precision" visible instead of hidden by a radius.

Negative: **still synthetic.** Fonts are Arial/Consolas, panels are rounded rectangles, there is no
animation, compression, colour-blind palette or localisation, and fifteen screens are a demonstration,
not a distribution. The per-difficulty cell is five items, so one frame moves a rung by 20 points. The
24 px centre metric and the box metric disagree on purpose, and only the latter matches a real tap. The
latencies (30–60 s p50) reflect the whole image prompt on this laptop and are not a frame-rate claim.
