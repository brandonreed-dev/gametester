# ADR-010 — Calibrate the scheme; never trust the profile's stick numbers

**Status:** Accepted · 2026-11-19

## Context

A profile declares a stick's centre, radius and dead zone, and a response type. Those numbers are
guesses until measured: a 0.12 dead zone in the template is wrong for most games, and a `linear`
label hides a curve that is anything but. FR-13.6 asks for all three parameters to be fitted from
input echo in ≤ 10 s, within 10 % of ground truth.

Two properties of the problem drove the design:

* **The knee cannot be found by thresholding.** Just above the dead zone the game's response is
  tiny (`((0.19−0.18)/0.82)^1.6 ≈ 0.0005`). Any usable threshold lands tens of points too high —
  a threshold-based detector would report 0.24 for a true 0.18, a 33 % error.
* **Nothing can be measured below the minimum hold.** With a 120 ms minimum hold and a 70 ms test
  press, every reading is zero — which the first implementation reported as "no response".

## Decision

Fit the model, don't detect its features:

```
response(m) = 0                                             if m ≤ deadzone
            = ((m − deadzone) / (1 − deadzone))^gamma        otherwise
```

1. **Minimum hold first**, by bisection on "did it register at all" (full deflection, 7 steps over
   [0, 160 ms] → 1.25 ms resolution). The curve scan then uses `max(70 ms, min_hold + 15 ms)` so
   every sample is measurable.
2. **Dead zone + gamma jointly**, by grid search over `deadzone` (0.002 steps). For each candidate,
   `gamma` is solved in closed form from log-log least squares through the origin; the candidate with
   the lowest SSE over **all** samples — including the zeros — wins. The zeros are what pin the knee.
3. **Budget is a first-class output.** Every probe costs `probe_cost_ms + hold_ms`; exceeding 10 s
   aborts with `reason="budget_exceeded"` rather than silently returning a guess. Typical run: 44
   probes, 5.7–8.4 s.
4. **The result is applied, not just printed.** `StickCalibration.to_stick_config()` writes dead zone,
   gamma and minimum hold into `StickConfig`; `DualStickScheme.deflection_for_output()` inverts the
   curve so a caller can command *"60 % speed"* instead of *"0.6 deflection"*, and `fire()` never
   presses shorter than the calibrated minimum.

The probe is a `Callable[[deflection, hold_ms], response]`, so the same code runs against telemetry
on a device and against `simulated_stick_probe` in CI.

## Consequences

Positive: measured recovery of all four test points is within 1.4 % (dead zone and gamma exact to
three decimals, hold within 0.6 ms), and between **3.3 % and 8.9 %** with ±0.01 measurement noise
depending on the seed — inside the 10 % acceptance, though not with much room on the worst seed.
`testerd sim-calibrate` exits non-zero when any parameter or the budget misses.

Negative: the model assumes a monotone response along one axis and a dead zone below 0.5; a game with
per-axis or non-monotone curves needs a richer model. The scan uses one hold duration, so a game
whose response grows with hold time will be fitted at that hold.

## Alternatives rejected

| Option | Why not |
|---|---|
| Threshold the response to find the dead zone | measured 33 % error just above the knee |
| Fit gamma at a fixed dead zone from the profile | the profile is exactly what is being calibrated |
| Measure the curve before the minimum hold | every sample reads zero (found the hard way) |
| Return partial values when the budget runs out | a plausible-looking wrong dead zone is worse than a clear failure |
| Per-axis calibration | without evidence of axis asymmetry it doubles the probe cost |

## Verification

* `tests/test_calibration.py` (11): four ground-truth sets, two noise levels, no-response, budget
  exhaustion, linear-curve cases, write-back to `StickConfig`.
* `tests/test_schemes.py` (+5): curve inversion, `move_output`, centring, minimum fire hold.
* `testerd sim-calibrate --noise 0.01` → worst error 3.3 %, exit 0.
