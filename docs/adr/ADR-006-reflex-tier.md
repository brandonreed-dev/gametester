# ADR-006 — Reflex tier: fit, then solve, then schedule

**Status:** Accepted · 2026-11-19

## Context

A frame lasts 33 ms and the loop's own latency is 45–90 ms, so a tap aimed at where a target *is*
arrives where it *was*. The emulator offers no scheduled delivery (`Touch.expiration` is a slot
lifetime, not a timestamp), so all timing is host-side. SM-1 asks for ≥ 90 % hits on a moving target
at 30 fps.

That single goal hides three different questions: **what is it doing**, **where will it be**, and
**when must the input leave**. Answering them in one function would make each untestable.

Two facts were measured, not assumed:

* **The tracker has ~0 px of lag.** The textbook alpha-beta steady-state offset is
  `(1-α)/β · T` ≈ 53 ms at 30 fps, and using it *lowered* the hit rate (66 % vs 81 % naive), because
  this tracker re-predicts with the converged velocity every frame, which cancels the ramp offset.
  Measured lag on both targets: **2.0 px / 1.1 px**.
* **A sinusoid fit needs frequency refinement.** A 120-point grid alone leaves enough frequency error
  to shift the phase by tens of pixels; a shrinking local search around the best frequency brings the
  residual under 1 px and the mean aim error to 2.4 px.

## Decision

Four layers, each independently testable, wired by one per-frame call:

| Layer | File | Contract |
|---|---|---|
| History | `motor/motion.py` | confirmed tracker snapshots → bounded per-track samples |
| Motion model | `motor/motion.py` | constant-velocity WLS *or* per-axis sinusoid; chosen by residual (periodic must be 40 % better) |
| Intercept | `motor/intercept.py` | aim at `position(now + L)`; immediate if reliable, else the earliest reliable phase in the horizon, else infeasible |
| Scheduler | `motor/scheduler.py` | absolute deadlines, slack, APM window, pointer ownership, drop-late / delay-over-budget |
| Loop | `motor/reflex.py` | select target → fit → solve → schedule, with a per-target cooldown |

Rules that fall out of it:

1. **Latency is measured and injected**, never derived from the filter's shape. `filter_lag_ms`
   exists for trackers that really lag; it is 0 for this one, and a test asserts that.
2. **Every tap has an absolute execution time and a slack window.** A tap that cannot start within
   ±80 ms of its deadline is dropped, not queued — a late tap is a wrong tap.
3. **The APM ceiling delays; it does not drop.** The product constraint is a rate, not a loss of
   intent.
4. **Pointers are allocated at execution, never at scheduling time**, and only from free ids.
5. **The scheduler's thread is the only thread that touches the injector.** Press/release stay on one
   call stack, which is what makes the release guarantee cheap.

## Consequences

Positive: the acceptance criterion passes with margin, and it is a unit test, not a demo.

```
sinusoid  taps=59 hits=59 rate=100.0% mean_err=2.4px p90=4.2px  (periodic: 58/59 fits)
linear    taps=59 hits=59 rate=100.0% mean_err=1.5px p90=2.6px  (constant velocity: 58/59)
same sinusoid, compensation off: 81.4%, mean error 14.1px
same sinusoid at 90 ms latency: 100.0%
```

Negative: the Python fitter costs ~2 ms per frame, which is over the reflex budget — the production
path needs the compiled model. The horizon search assumes the target keeps its periodic phase; a
target that changes direction unpredictably falls back to constant velocity with a short window, and
the cooldown limits how often a bad prediction can be acted on.

## Alternatives rejected

| Option | Why not |
|---|---|
| Constant-acceleration Kalman filter | more state and tuning for a case the residual-based model choice already covers |
| FFT frequency estimation | needs a power-of-two window and a stable signal; grid + shrinking refinement reaches 1e-3 Hz more simply |
| Sleep until the deadline on a scheduler thread | contends with the frame loop and drifts; checking absolute deadlines per frame keeps the loop deterministic |
| Drop taps that exceed the APM ceiling | silently loses shots; delaying preserves both the ceiling and the intent |
| Analytic alpha-beta lag compensation | measured lag is ~0; the derived 53 ms correction cut the hit rate by a third |
| Schedule a pointer id up front | holds a finger open across idle frames and makes overlapping calls unsafe |

## Verification

* `tests/test_motion_intercept.py` (12), `tests/test_scheduler.py` (12), `tests/test_reflex_sim.py` (10).
* `testerd sim-reflex` runs the whole chain and **exits non-zero below 90 %** — usable as a CI gate.
* `test_tracker_lag_is_negligible_...` fails first if the tracker gains lag, so the `filter_lag_ms=0`
  assumption cannot rot silently.
* Reproducibility test: identical taps for identical seeds.
