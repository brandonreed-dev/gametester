# ADR-012 — The planner is a state machine, and recovery is a ladder

**Status:** Accepted · 2026-11-19

## Context

SM-4 asks for the tutorial and level 1 to complete unattended; FR-6.3 asks a planted softlock to
trigger backtrack, then abort with a reproduction. Those are incompatible with a "do the plan" loop:
a plan that cannot tell "not yet" from "never" will either spin or give up.

Three properties mattered while building it:

* **Verification must be data.** A goal whose "done" is Python cannot be written in a profile.
* **Time belongs to the goal, not to the queue.** A goal declared at the start but reached ten
  minutes later must not be born expired.
* **Backtracking must leave the parent able to pass.** "Drop the failed goal" is not backtracking;
  it is a permanent dead end.

All three showed up as bugs caught by tests before the scenario worked: timeouts started at *push*
time (every goal inherited the first goal's elapsed time), backtracking popped the failed child and
left the parent unpassable (guaranteed abort twenty seconds later), and a completed goal needed an
extra tick per nesting level to close its parents.

## Decision

**1. Goals are a tree, evaluated depth-first.** Children run before their parent; a goal with
children passes when all of them have, so its own `verify` is optional. Leaves must have a spec.

**2. `tick(now_ms, observation) -> StepResult` is the whole engine.** At most one action per tick;
no threads, no sleeping. The real 1–2 Hz planner loop and a test both call the same function with a
virtual clock.

**3. Verify specs are data:** `{event: name, <field>: value}`, `{vision: state_or_label}`,
`{all: [...]}`, `{any: [...]}`. `vision` means "the current state-graph node", which the oracle layer
(FR-9.3) can replace without changing a profile.

**4. Recovery is a fixed ladder.**
1. **Retry** `goal.retries` times; the strategy is told the attempt number so it can vary.
2. **Backtrack** up to `max_backtracks`: call `restore`, reset the parent's children and re-activate
   them, and give the parent a fresh clock.
3. **Abort** with a repro record: goal, reason, attempts, backtracks, the last 40 actions and every
   episode.

**5. The DSL is validated before anything starts**, with the key path in the message
(`goals[0].timeout: '12x' is not a duration`). Durations accept `ms`, `s`, `m`, `h`; a bare number is
milliseconds. Check kinds are validated and carried through; executing them belongs to the oracle
layer.

**6. Parents close in the same tick** as their last child, so nesting depth does not cost planner
cycles.

## Consequences

Positive: `sim-goals` completes tutorial + level 1 in **11 s** of virtual time, and the softlocked run
**retries, backtracks (re-running `reach_level`), then aborts at 60 s** with a repro naming
`complete_level`. The failure path is a test, not a hope.

Negative: a goal tree can only express outcomes that resolve to an observation; open-ended goals
("have fun") need the semantic tier. Backtracking is only as good as the injected checkpoint — the
engine calls `restore` and trusts the caller to mean it.

## Alternatives rejected

| Option | Why not |
|---|---|
| Flat goal list | no meaningful backtrack target; recovery degrades to abort |
| Retry the same action | not a recovery policy; the strategy gets no new information |
| Backtrack = pop the failed goal | makes the parent unpassable (observed: guaranteed abort) |
| Timeouts measured from activation of the whole tree | a late goal inherits elapsed time and is born expired (observed) |
| A thread per goal | the planner is 1–2 Hz; a state machine is easier to test and to pause |
| Executing checks in the engine | oracles are P5 and need frames/telemetry, not just observations |

## Verification

* `tests/test_planner.py` (15): verification forms, pass/retry/abort, activation-time clocks, chained
  parents, checkpoints, terminal state, and the two end-to-end scenarios.
* `tests/test_dsl.py` (32): the shipped template, durations, every required field, duplicate ids,
  nested goals, check kinds, and precise error paths.
* `testerd sim-goals` (done in 11 s) and `testerd sim-goals --softlock` (aborted with repro) both
  exit 0 only when their expected outcome happens; `testerd run-spec` exits 2 on an invalid file.
