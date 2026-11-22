# ADR-007 — Policy order: urgency, then recency, then defer

**Status:** Accepted · 2026-11-19

## Context

The reflex loop has 33 ms per frame and a hard 10 ms budget. Three different questions compete for
that time: *is something about to kill us*, *what just changed*, and *where will the target be*. They
have different information requirements and different failure costs:

* A projectile 200 ms from the guard must be answered from a **single frame** — there is no history
  to fit and no time to walk backwards.
* A target that reversed direction three frames ago needs **only those three frames**; fitting
  thirty averages the reversal into a straight line.
* A scene with no change needs **no action**; guessing is worse than waiting for the slow tier.

The gate also has a blind spot: on the frame a projectile appears, its velocity is not yet estimated.
A tap fired blind lands `speed × latency` away from where it was aimed — 13 px at 45 ms and 36 px at
120 ms for a 300 px/s projectile. Measured in the guard scenario: at 120 ms latency the blind shot
**missed all five projectiles**, while a one-frame wait for velocity hit **5/5**.

## Decision

One fixed order, evaluated every frame, with an explicit early exit:

1. **Urgency gate** — pure geometry (ray/AABB), no history. If a confirmed track will reach the guard
   within `horizon × (1 − urgent_score)` (300 ms by default), emit an interrupt at `PRIORITY_URGENT`
   and **return without calling the controller**. The tick is aborted, not merely deprioritised.
2. **Blind-shot guard** — if the threat is urgent only because of proximity (velocity unknown) and
   `latency > blind_interrupt_max_latency_ms` (60 ms), abort the tick *without* a tap and let the next
   frame lead properly. Reaction and accuracy are separated: the interrupt still happens on time.
3. **Recency walk** — 32×32 block means over a 2× strided luminance sample (~0.27 ms/frame), walking
   back from newest until a pair differs. The onset is passed to the controller as `since_ms`.
4. **Prediction** — the controller fits only post-onset samples *if* that leaves enough of them;
   otherwise it keeps the full window (a busy scene has an "onset" every frame).
5. **Defer** — no onset within the hot window, or the walk exhausted its 8 ms budget, returns `defer`
   for the semantic tier.

Proximity urgency is **opt-in** (`proximity_px = 0` by default): treating an object near the guard as
a threat before its velocity is known is a deliberate bias that also fires on pickups.

## Consequences

Positive: the interrupt is a same-frame decision with no fitting; the onset trims the fit exactly
when a real event happened; the failure mode at high latency is a *legitimate* one-frame delay rather
than a wasted shot.

```
latency   interrupt delay   hits
45 ms     0 frames          5/5
90 ms     2 frames          5/5   (1 frame waiting for velocity)
120 ms    2 frames          5/5   (was 0/5 before the blind-shot guard)
```

Negative: two extra knobs (`proximity_px`, `blind_interrupt_max_latency_ms`) and one more reason
string (`velocity_pending`). The gate is intentionally stateless, so a stationary object that appears
next to the guard is urgent for as long as it stays — the interrupt cooldown bounds the cost.

## Alternatives rejected

| Option | Why not |
|---|---|
| Run the controller first and let urgency override afterwards | pays the fitting cost before aborting, which is exactly the time the interrupt cannot spare |
| Fit from the whole history always | averages away direction changes; the onset exists to prevent that |
| Trim the fit to the onset unconditionally | a continuously moving scene produces an onset every frame, which starves the fitter (guarded by `onset_ignored`) |
| Fire blind at any latency | measured 0/5 hits at 120 ms; a wasted tap also consumes the target's interrupt cooldown |
| Make proximity urgency the default | it would interrupt on every pickup that spawns near the player |

## Verification

* `tests/test_urgency_policy.py` (17): geometry, gate thresholds, abort-the-tick, lead point,
  cooldown, blind-shot guard, onset forwarding, defer.
* `tests/test_recency.py` (8): onset frame (±0), ordering, budget exhaustion, bounded window.
* `tests/test_scenario.py` (6): interrupting every projectile on its spawn frame at 45 ms, 0 stuck
  pointers, farmer target still engaged, reproducible.
* `testerd sim-policy` exits non-zero when an interrupt is late, a projectile is missed, or a pointer
  is left pressed.
