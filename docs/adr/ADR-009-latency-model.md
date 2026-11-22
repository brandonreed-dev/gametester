# ADR-009 — Latency is a measurement with an expiry date

**Status:** Accepted · 2026-11-19

## Context

The lead of every predictive tap is `position(now + L)`. A hard-coded `L` is wrong the moment the
game, the emulator, the host or the thermal state changes, and wrong *silently*: the tap lands, the
target is not there, and the failure looks like bad tracking. FR-4.7 requires that the model is
consulted, never hard-coded, and that a stale model triggers recalibration or a conservative lead.

Calibration exists since P0 (`VisualOnsetProbe`, gRPC RTT). What was missing was the contract between
the measurement and its consumers.

## Decision

`LatencyModel` (motor/latency_model.py) stores the last measurement **with its timestamp** and answers
`estimate(now_ms)`:

| State | Returned | `source` |
|---|---|---|
| No measurement | `conservative_floor_ms` (25 ms) | `unmeasured` |
| Fresh (≤ 60 s) | measured value | `measured` |
| Stale (> 60 s) | `max(1.5 × measured, measured + 5)` | `conservative` |

The controller asks `latency_at(now_ms)` for every solve, records `stale_latency_uses`, and exposes
the last estimate. The policy's blind-shot guard reads the same number, so one stale value cannot
mean two different things in two code paths. `calibrate(probe, now)` takes a zero-argument callable
returning milliseconds, which keeps the reflex tests device-free.

A stale value is **over-led on purpose**: under-leading guarantees a miss when the true latency is
larger, while over-leading is a smaller, predictable error (and the solver's hit-probability model
scores a longer lead lower, so it will prefer a slower phase instead of spraying).

## Consequences

Positive: `L` has one definition, one timestamp and one staleness rule; a test can age the model by
advancing the clock. Stale usage is counted, so a soak run can assert it never exceeded a threshold.

Negative: the conservative scale is a guess (1.5×) until a drift study exists; an unmeasured run
starts at 25 ms, which is optimistically low for a cold emulator.

## Alternatives rejected

| Option | Why not |
|---|---|
| Hard-coded 45 ms | exactly the failure mode FR-4.7 names |
| Use the last value forever | stale latency is invisible and unbounded |
| Re-calibrate synchronously inside the reflex loop | probing costs hundreds of milliseconds; it would stall the loop |
| Extrapolate drift from the last two measurements | two samples cannot distinguish drift from noise |
| Keep `latency_ms` as the only input | tests and simulations need a constant, so the model is optional and the constant remains the fallback |

## Verification

* `tests/test_latency_model.py` (8): unmeasured / fresh / stale, conservative arithmetic, calibration,
  validation, controller integration, and the policy proof that a stale model aims **75 ms** ahead
  instead of 50 ms.
* `ReflexController.stats["stale_latency_uses"]` is reported by every simulation and the conformance
  report.
