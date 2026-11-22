# ADR-008 — Safety is a gate every action passes, not a policy convention

**Status:** Accepted · 2026-11-19

## Context

FR-4.6 requires that a run cannot confirm a purchase by accident, cannot exceed the APM cap, and
stops when it keeps crashing. The APM cap and the release guarantee already live in the scheduler
(ADR-004). The other two cannot: they depend on *where* a tap lands and on how the run is going.

A policy-level check would be advisory. Every action — reflex taps, scheme swipes, scripted steps —
funnels through `GestureScheduler`, so that is the only place where "this tap must not happen" can be
true rather than intended.

Two failure modes had to be designed out:

* **Intent must be explicit.** A purchase is legitimate only when a goal *asked* for it. Inferring
  intent from coordinates lets a mis-aimed tap spend money.
* **A panic must win a race.** A tap authorized at scheduling time can still be wrong if the run
  crashed before it executed.

## Decision

`SafetyGate` (motor/safety.py) holds forbidden regions, time-limited single-use expectations, and a
crash-driven panic stop. The scheduler consults it twice:

1. **At scheduling**, `check()` is authoritative. A forbidden point returns `None` from
   `schedule_tap` and increments `rejected_safety`; an expectation is *consumed* here.
2. **At execution**, `peek()` re-evaluates **without consuming**. An action that passed at scheduling
   carries `authorized=True` and can only be revoked by a panic — otherwise the second look would
   reject the very action the first look authorized (a bug this design started with and a test now
   pins).

Panic semantics: `crash_limit` crashes inside `crash_window_ms` trip the stop; while stopped, `step`
clears pending actions and releases every pressed pointer, and `schedule_tap` refuses new ones. The
stop clears itself after `panic_cooldown_ms`. `expect(label, ttl)` is only accepted for a configured
region label, so a typo cannot silently authorize the wrong region.

## Consequences

Positive: the forbidden-region guarantee is structural — any future action source inherits it. The
scenario passes with `buy=0, expected_buys=1, during_panic=0, stuck=0, recovered=True`, and a
deliberate purchase is visible in the test as one `expect()` call.

Negative: the gate must be passed to every scheduler instance; forgetting is a silent loss of
protection. A drag must be checked along its whole path (`check_path`), which costs one check per
sample.

## Alternatives rejected

| Option | Why not |
|---|---|
| Check regions in the policy | reflex taps, schemes and scripts would each need to remember; one omission is a purchase |
| Coordinate allowlist per goal | cannot express "this tap is a purchase confirmation, and only after a dialog" |
| Consume expectations at execution only | a burst of scheduled taps could all pass the schedule check and then race for one token |
| Do not re-check at execution | a panic between scheduling and execution would still send the tap |
| Hard-block the whole scheduler after a crash | the run must be able to continue after the cooldown without a restart |

## Verification

* `tests/test_safety.py` (13): region edges, expectation single-use and expiry, peek/consume split,
  crash window, panic clear, path checks, and the four scheduler integrations (refuse, allow, revoke,
  release).
* `tests/test_scenario.py` (3): zero purchases, panic then recovery, zero stuck pointers.
* `testerd sim-safety` exits non-zero if a purchase happens, a tap executes during the panic, or a
  pointer is left down.
