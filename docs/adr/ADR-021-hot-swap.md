# ADR-021 — A swap is a transaction, not a restart

**Status:** Accepted · 2026-11-19

## Context

FR-12.8: hot-swap with quiesce → load → warmup → atomic swap and `generation++`, no mid-episode swap
in `human` mode, SM-7 = swap ≤ 5 s with zero dropped decisions. The registry knows *which* bundle to
use (ADR-016) and the bench says which is better (ADR-015); neither says how the running server stops
being one model and becomes another without the pipeline noticing a half-swapped slot.

## Decision

**1. One object owns the truth.** `Slot` holds `runtime`, `bundle`, `serving` and `generation`.
Nothing else records what is being served, so there is no second copy to disagree.

**2. Four phases, each measured.** `quiesce` (stop the old process), `load` (`start` blocks until
spawned — a real server returns when the port listens), `warmup` (poll `healthy()` until a trivial
request answers), `rollback` when needed. `SwapResult.phases` reports seconds per phase, which is what
makes "swap took 5.8 s" diagnosable rather than mysterious.

**3. Atomicity is the generation.** `bundle` and `generation` are assigned together, after the health
probe, so any reader sees either the old pair or the new one. A caller that captured `generation`
before a model call uses `Slot.stale(generation)` to discard the answer — that is what "zero dropped
decisions" means mechanically: nothing computed against the old bundle is silently used as if it came
from the new one.

**4. The budget is a metric, not a veto.** A swap that takes 8 s still serves the new model — aborting
at 5.1 s would throw away a successful load. It reports `within_budget: False`, and the caller treats
that as an SM-7 failure.

**5. Failure degrades to the model that worked.** An unhealthy new bundle, or one whose identity does
not match, triggers a restart of the previous bundle: `rolled_back`, generation unchanged. Only when
the previous bundle cannot restart either is the slot down (`failed`).

**6. Refusals are free.** `mid_episode=True` with `human_mode=True` returns `refused` in 0.00 s without
touching the runtime; swapping to the bundle already serving returns `noop`.

**7. The identity check is best-effort.** After warmup, what the server *reports* serving must contain,
or be contained by, the requested bundle — normalised, shorter side at least four characters. This
catches llama.cpp's real failure mode (a failed swap that keeps the old model loaded) while accepting
servers that suffix their identity. An unparseable identity is not a contradiction.

## The scenario

```
fast     swapped     qwen3-vl-9b   1.00s  gen 1  [quiesce=0.00s load=0.40s warmup=0.60s]
         refused     qwen3-vl-4b   0.00s  gen 1  []                                    ← human playing
         swapped     qwen3-vl-4b   1.00s  gen 2  [quiesce=0.00s load=0.40s warmup=0.60s]
slow     swapped     qwen3-vl-4b   5.80s  gen 2  … OVER the 5s budget                   ← SM-7 failure
broken   rolled_back qwen3-vl-4b   4.50s  gen 1  … did not become healthy within 3s; restored qwen3-vl-9b
```

## Consequences

Positive: a failed promotion cannot take the slot down; the timeline explains where the seconds went;
the human-mode rule is enforced where the swap happens rather than trusted to every caller.

Negative: slot downtime is real — about a second here, seconds on real hardware with a 9 GB load — so
the orchestrator must **hold** decisions during a swap rather than drop them. That queue is not built
yet; until it is, `downtime_s` is the number that says how long a decision had to wait. The identity
check is heuristic: it can miss a same-family rename (`qwen3-vl-4b` vs `qwen3-vl-4b-instruct` report
the same way), which is why it is a guard, not a proof.

## Alternatives rejected

| Option | Why not |
|---|---|
| Restart the harness around each swap | loses device state and warm caches; minutes, not seconds |
| Swap without warmup | the first decision after the swap pays the load, mid-episode |
| Keep both models resident | VRAM budget (FR-12.11) exists because they do not fit |
| No rollback | a bad promotion would cost the slot that was working |
| Abort the swap at the budget | discards a load that is about to succeed |
| Trust `generation` without `stale()` | in-flight answers would be attributed to the wrong model |

## Verification

* `tests/test_swap.py` (18): cold load, atomic swap, noop, over-budget reporting, rollback, failed
  rollback, human-mode refusal, autonomous mid-episode swap, identity mismatch and suffix match,
  stop failure, generation monotonicity, staleness, the three scenario modes, CLI exit codes.
* `testerd sim-swap`, `--slow` (exit 1) and `--broken` (exit 0, rolled back).
