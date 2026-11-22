# ADR-033 — Stick detection: geometry proposes, echo disposes, a human confirms

**Status:** Accepted · 2026-11-19

## Context

FR-13.7 asks for auto-detection of joystick regions: "circular joystick UI + touch-echo correlation
proposes regions; user confirms on a paused frame", accepted when detection proposes both sticks in
the dual-stick reference app. The hard part is not finding circles — it is *not* proposing the ones
that are not sticks. A minimap, a radial menu, a decorative ring and a stick are the same shape.

## Decision

**1. Vision without OpenCV.** A gradient Hough transform in numpy: blur `[1,2,1]`, take the gradient,
threshold at the 97th percentile with an absolute floor, and let every edge pixel vote for a centre
along its gradient line at every candidate radius. The centre is where the votes meet; the radius is
the weighted median distance of the aligned edges; the score is *angular coverage* — how much of the
perimeter actually has an edge — which is what separates a ring from an arc or a corner.

**2. Two findings from real rasterisation, both fixed with a test.** (a) Thresholding a hard-edged
circle keeps only its axis-aligned edges, because diagonal edges spread over two pixels and fall
under the percentile: coverage measured 20/36 bins and the third ring was filtered out. A 3×3
binomial blur before the gradient fixes the staircase. (b) The gradient line tolerance cannot be a
constant: an 8-bit gradient is quantized to a couple of degrees, which is 6 px sideways at r = 190.
The tolerance now scales with radius (`max(2.5, 0.10 · d)`).

**3. Echo is the discriminator, and it is a separate pass.** `detect_sticks(probe=...)` pokes each
candidate and records the response. A real stick answers; a painted ring returns 0. This is why the
renderer paints decoys *identically* to sticks — if vision could tell them apart the test would prove
nothing. Confidence combines support and echo (`0.6 · support + 0.4 · echo/0.5`), and `ranked()` puts
echo-confirmed regions first.

**4. Nothing becomes input configuration without an explicit confirmation.** `StickLayout.confirm`
is the only path to `to_dual_stick()`, which refuses an unconfirmed layout. That is the FR's "user
confirms on the paused frame" expressed as a type, not a comment: the order is left → `move`, right →
`aim`, pointers 0/1/2, radius from the fit, deadzone from the caller (FR-13.6 measures it).

## How robust is it, really?

One clean frame proves the pipeline, not the detector. `testerd bench-sticks` renders a difficulty
ladder — each parameter is a property a real HUD has — and measures recall, decoy rejection and error
per rung. Boundary rungs are informational: they say where detection stops, and never fail the run.

| Rung | Result |
|---|---|
| clean (the frame above) | 2/2 found, 0.7 px, decoy rejected |
| translucent (α = 0.4) | 2/2, 3.2 px, decoy rejected |
| faded (ring level 72 on ~31 background) | 2/2, 2.9 px |
| minimap with 12 compass ticks | 2/2, decoy rejected — the ticks do not create a false stick |
| thumbs covering ~65° of each ring | 2/2, 1.6 px |
| two box passes (video-encode blur) | 2/2, 1.6 px, decoy rejected |
| two decoys (minimap + compass) | 2/2, both decoys rejected |
| **faint ring (level 46)** | **0/2 — invisible to the edge threshold** |
| **α = 0.22** | **0/2** |
| thumbs covering ~150° | 2/2, 2.1 px — still above the 50 % support rule |
| floating joystick (no ring at rest) | 0/0 accepted, marked unsupported rather than guessed |

Bisecting the ring brightness gives a **contrast floor of level 62 against a ~31 background** (2 px
tolerance): the ring must be roughly twice the background luminance before both sticks are reliably
accepted. That number is a property of the edge floor, the support threshold and the pre-blur, so the
bench reports it with the background it was measured against instead of presenting it as universal.
Across supported rungs: vision 100 %, echo 100 %, 5/5 decoy cases rejected, zero false positives,
p95 167 ms for both passes.

## Evidence

`testerd sim-sticks` on a 1080×1920 synthetic paused frame with two 190 px sticks and a 90 px decoy:

```
paused frame 1080x1920 | vision proposed 3 circle(s), 2 accepted
  #0  810.5,1500.5 r 188.7 support 1.00 echo 0.45    -> accept
  #1  270.5,1500.5 r 188.7 support 1.00 echo 0.45    -> accept
  #2  880.5, 240.5 r  89.2 support 1.00 echo 0.00    -> reject
  truth #1 810,1500 r190 -> offset 0.7 px, radius -1.3 px
  truth #0 270,1500 r190 -> offset 0.7 px, radius -1.3 px
  decoy at 880,240: rejected by echo
  88 ms for vision + echo passes
RESULT PASS
```

Both sticks within 0.7 px of centre and 1.3 px of radius, the decorative ring proposed by vision and
rejected by echo, and the whole two-pass detection under 100 ms — inside the reflex budget's frame
period. `--no-echo` shows what vision alone can claim (three circles, no ordering), which is the
honest failure mode: it cannot tell a minimap from a stick.

* `tests/test_sticks.py` (11): a single ring's centre/radius/coverage, a blank frame proposes nothing,
  vision alone cannot separate a decoy, echo separates it, echo-confirmed regions rank first, the
  confirmation gate (and its IndexError), `to_dual_stick` ordering and radius, evaluation against
  ground truth, determinism, and both CLI modes with and without echo.
* `tests/test_stick_bench.py` (11): the clean case is exact, five supported styles are found,
  two decoys are both rejected, boundary rows describe the cliff without failing the run, the
  contrast floor brackets the recall cliff (recall is 1 at the floor and < 1 just below it), the
  default bench counts its three kinds of case, and `bench-sticks` exits 0.
* `tests/test_dashboard.py` (4 new): the stick section draws every proposal in frame coordinates and
  inlines a JPEG preview under 200 KB, falls back to a dark rect without a frame, disappears when the
  report is missing, and `sim-sticks --frame-out` writes the PNG the page reads.

## Consequences

Positive: no OpenCV dependency, sub-100 ms on a full frame, a numeric answer to "is this a stick?",
and input configuration that cannot be created by accident. The regions it produces feed
`DualStickScheme` directly, so a new game's sticks are a paused frame and one confirmation away.

Negative: **the evidence is synthetic, though now measured across twelve rungs.** Real games differ in
ways the renderer does not: sticks that fade to *invisible* at rest (below level 62 on a 31
background, or below ~0.35 opacity, detection returns nothing — measured, not assumed), sticks drawn
in colour on a colour background where grayscale contrast is not what a designer checked, floating
joysticks with no ring until the first touch (unsupported by geometry and reported as such), and
holographic or particle effects that move between frames. Coverage is a coarse 36-bin measure: a ring
occluded beyond ~50 % is dropped, and occlusion *by the thumbs themselves*, at the exact moment of
input, is not modelled. `sim-sticks` also assumes a ground-truth echo model — on a device the probe
has to move the game, which changes the frame and can fire gameplay. The dashboard now *renders* the
proposals with a checkbox per region and emits the exact `confirm((...))` call, so the human step is
inspectable rather than abstract; but the page is still a snapshot — it cannot capture the paused frame
from a live emulator, and ticking boxes produces text to paste rather than an event the running
harness receives (that is FR-10.4, blocked on the device).

## Amendment (2026-11-20) — the rings now sit on a real HUD

The negative above said the evidence was synthetic; that is still true, but the *background* is no
longer a gradient. A twelfth rung (`hud_scene`) composes the same two rings and the two-decoy minimap
over a rendered UI-corpus HUD screen: counters in real system fonts, a health bar, a bright ABILITY
button directly under the right ring, a pause icon, and the minimap's two concentric rings at
(930, 200). Result: **both sticks accepted, 1.1 px median centre error, 1.5 px radius error, the
112 px minimap ring proposed and rejected by the echo, zero false positives, 175 ms** — on the same
numbers as the gradient frame. The case is a supported rung (not boundary) because it passes with
margin; `tests/test_stick_bench.py` asserts the minimap is *proposed* before it is rejected, so the
case cannot silently stop exercising the echo gate.

What this does not buy: the HUD is still rendered, the rings are still painted by our own code, and
the echo is still ground truth. A phone screenshot with compression, a moving camera and a thumb
mid-drag remains the missing frame.
