# ADR-032 — Human-likeness is data, and plausibility is enforced

**Status:** Accepted · 2026-11-19

## Context

P4 asks for two modes — `optimal` for coverage, `human` for realism — and for personas as data
(FR-7.1) with measurable acceptance: reaction median within ±15 % of the declared value (FR-7.2),
path and tap-duration histograms that match the spec (FR-7.3), idle/retry within ±20 % (FR-7.4), a
calibration round-trip within 10 % (FR-7.6), and a hard APM ceiling no model output can exceed
(FR-7.7).

## Decision

**1. A persona is a dataclass of numbers with units and ranges.** Every field is validated on load
(`PersonaError` names the field), so a negative reaction time fails immediately instead of producing
impossible input three hours into a soak. `Persona.optimal()` is the *same shape* with the noise
removed — mode is data, not a branch.

**2. Reaction time is log-normal, Hick-scaled and fatigue-drifting.** `median · lognormal(σ)` plus
`hick_ms_per_bit · log2(choices)`, multiplied by `1 + fatigue_per_minute · minutes`. The scenario
measures the median of 2000 samples against the declared value; the acceptance is ±15 %.

**3. Movement follows Fitts, paths follow Bézier.** `a + b·log2(1 + D/W)` for duration, a quadratic
curve whose control point is pushed sideways by `path_jitter_px`, and an overshoot on fast flicks that
settles back. Points are clamped to the screen, which is what a thumb does at the edge.

**4. Guardrails live in the scheduler, not the policy.** `Guardrails.admit(t)` enforces the minimum
interval and a rolling-minute APM ceiling, counts every refusal by reason, and reports the peak rate it
ever admitted. A model that emits a burst gets input it can actually cause, and the run says how many
actions were refused.

**5. Calibration fits two numbers, not five.** From `(target, landing)` pairs and action intervals it
recovers per-axis tap sigma and the interval median. Hick slopes and fatigue rates are left at the
base persona's values because a session that could not distinguish them would be fitting noise.

**6. The scenario is the acceptance test.** `sim-persona` generates taps from a persona, measures the
realized sigma, median reaction and calibration round-trip, and drives the guardrails with a cadence
above the ceiling. It exits non-zero if any acceptance is missed.

**7. The schemes read the persona's physical limits, not its policy.** `drag_merge` jitters its landing
with `tap_sigma_px` and bends its path with `path_jitter_px`; `rhythm_multitouch` jitters note times by
`timing_sigma_ms`; `tilt_steer` smooths with `tilt_smoothing` and adds `tilt_noise_deg`. None of them
decide *what* to do, so an `optimal` persona (zero noise, zero smoothing) drives all three deterministically.

## The other three schemes

`drag_merge`, `rhythm_multitouch` and `tilt_steer` are the P4 half of FR-13.2, and each has one
invariant the scenario checks:

| Scheme | Invariant | Implementation |
|---|---|---|
| `drag_merge` | one pointer for the whole gesture, ≥ 8 moves, releases with pressure 0 | press → quadratic path (12 samples, persona jitter and path bend) → release |
| `rhythm_multitouch` | simultaneous notes use **distinct fingers** | a finger per lane, timing jitter from `timing_sigma_ms`, notes sorted by planned time |
| `tilt_steer` | the trace is smoothed and bounded | EMA from `tilt_smoothing`, Gaussian noise from `tilt_noise_deg`, deadzone, clamp at `max_deg` |

`create_scheme` dispatches all six names; `tilt_steer` takes `send=<callable>` because it writes a
sensor value rather than a touch. The scenario exercises each once and prints the result — `drag 12
moves · rhythm 3 finger(s) · tilt max step 12.05 deg` — and `expectations_met` fails if a drag leaks a
pointer, a rhythm collision occurs, or the tilt step exceeds the persona's smoothing.

## Evidence

```
persona default · 600 taps · 1080x1920
  tap sigma     6.00 declared ·  5.96 realized ( 0.6% off)
  reaction     380.0 ms declared · 382.9 ms measured ( 0.8% off)
  calibration   5.96 px fitted from 600 taps ( 0.6% off)
  guardrails   240 accepted · 60 refused {'apm_cap': 60} · peak 240 APM <= cap 240
  session      120 steps · idle 1.7% · retry 0.8% · quit early False
  optimal      sigma 0.00 px · reaction 0 ms · apm cap 2000
```

Three acceptance criteria in one run: sigma and calibration inside 1 %, reaction inside 1 %, and the
ceiling never exceeded (60 of 300 actions at 10 Hz were refused for APM; none for the interval floor).

## Consequences

Positive: `human` and `optimal` runs share every code path and differ only in a data object; every
acceptance in P4's first four requirements is executable; the APM ceiling cannot be bypassed by a model
because it is enforced at dispatch.

Negative: **calibration from a real recording still needs the device**, so the fit is proven on
generated taps. The session model is a state machine with probabilities, not a model of attention: it
reproduces idle and retry rates, not *why* a player looked away. And FR-13.6/13.7 — the scheme
calibration probe and auto-detection of stick regions — are not built; the schemes accept calibrated
values but do not yet fit them.

## Alternatives rejected

| Option | Why not |
|---|---|
| Fixed delays per action | no distribution, so no histogram to match |
| Noise on every action without Fitts | near and far targets would take the same time |
| Guardrails inside the policy | a model can emit anything; the gate must be outside it |
| Fit sigma, Hick and fatigue from one session | three parameters from one regression is noise-fitting |
| A separate `human` code path | two behaviours drift; one code path with different data does not |

## Verification

* `tests/test_persona.py` (13): persona validation and defaults, `optimal` zeroing, reaction median
  ±15 %, Hick and fatigue monotonicity, Fitts scaling, tap sigma ±10 % with on-screen clamping, a
  bounded Bézier swipe, guardrail interval and ceiling refusals, calibration's minimum sample and
  10 % round-trip, idle rate ±20 %, rage-quit, and the scenario plus CLI.
* `tests/test_p4_schemes.py` (8): a drag uses one pointer and releases it, a persona-jittered drag
  lands within 20 % of its sigma, simultaneous rhythm notes take distinct fingers, timing jitter stays
  within the persona's bounds and stays ordered, bad lanes and duplicate fingers are rejected, tilt is
  smoothed and clamped, the deadzone zeroes small angles, `optimal` tilts instantly, and `create_scheme`
  dispatches all six names.
* `testerd sim-persona`: the table above, exit 0.
