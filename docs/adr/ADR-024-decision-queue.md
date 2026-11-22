# ADR-024 — A decision is a ticket, not a call

**Status:** Accepted · 2026-11-19

## Context

ADR-021 makes a swap a transaction and reports `downtime_s`. FR-12.8's acceptance is *"swap ≤ 5 s
**with zero dropped decisions**"* — the second half had no implementation. During a swap the slot
answers nothing, so every model question the semantic tier asks in that window needs a defined
outcome. "Dropped" is easy to make true by redefining it; the point is to make it impossible.

## Decision

**1. `submit()` returns a ticket.** The ticket holds request, payload, submission time, the generation
at submission, status, the generation that actually served it, the wait, and the result. A caller can
audit what happened to its question without reading logs.

**2. Park, don't block and don't drop.** If the slot is serving and no swap is in progress, the
decision executes immediately. Otherwise the ticket is marked `parked` and appended to a FIFO. After
a swap that left the slot serving, `pump()` replays the queue in order. Nothing else is a terminal
state: a ticket is `served`, `failed`, or `queued`.

**3. `dropped` is reported and always zero.** `QueueStats.dropped` is a property, not a counter — it
cannot drift. The only loss-like state is `pending`, and it is printed: a queue that hides parked
tickets would satisfy "zero dropped" by losing them quietly.

**4. Order survives the swap.** FIFO, always. A later decision overtaking an earlier one changes what
the model sees first, and therefore what it answers — a swap must not reorder the conversation.

**5. Results carry the generation that produced them.** A decision parked before a swap is answered
by the *new* model; the ticket says `served_generation: 2`. Silently attributing it to the bundle that
was loading would be a correctness bug no latency metric could reveal. A caller that cares compares
`submitted_generation` with `served_generation`.

**6. A failed swap answers at the model that is actually serving.** After a rollback the queue pumps
against the restored generation. Only when the slot is down do tickets stay `queued` — visible, and
served the moment a runtime comes back (a later `pump()` is enough).

**7. One failing handler does not wedge the queue.** The exception is caught, the ticket becomes
`failed` with `type: message`, and the next decision is served normally. A model returning garbage is
a decision-level problem, not a queue-level one.

**8. Concurrency is declared, not threaded.** In a real harness, requests arrive from another thread
during the swap. Here they arrive through `swap(inflight=...)`, which submits them while the queue is
known to be mid-swap. The queue passes through the same states either way; the difference is that the
test is deterministic.

**9. The tier reaches the queue through one adapter.** `QueuedGroundingModel` implements
`ground(frame, intent, repair)` by submitting a `ground` ticket and resolving it: served → the dict,
anything else → `DecisionUnavailable`. The tier's existing exception path turns that into
`model_error` → abstain, so a swap during a decision parks it and the tier never dispatches a stale
answer — proven by `test_the_tier_abstains_instead_of_dispatching_when_the_slot_is_down`. Returning an
empty dict would have looked like a model refusal and put the blame on the model; an exception names
the real cause. The adapter owns its queue (one slot, one request namespace) and re-exports `swap()`
and `stats()`, so the harness has one front door to the slot.

## The scenario

```
$ testerd sim-queue
swap: serving qwen3-vl-4b · gen 2 · submitted 4 · served 4 · deferred 2 · failed 0 ·
      pending 0 · dropped 0 · max wait 1.00s
  #1 ground:intent=continue  served  gen 1  0.00s
  #2 ground:intent=continue  served  gen 2  1.00s (deferred)
  #3 classify:state          served  gen 2  1.00s (deferred)
  #4 summarise:diff          served  gen 2  0.00s

$ testerd sim-queue --broken          # the 4 B bundle never warms up: rollback to the 9 B
broken: serving qwen3-vl-9b · gen 1 · … deferred 2 … max wait 4.50s
  #2 ground:intent=continue  served  gen 1  4.50s (deferred)   ← answered by the model that serves

$ testerd sim-queue --down            # neither bundle restarts
down: serving nothing · gen 1 · submitted 4 · served 1 · … pending 3 … dropped 0
  pending: 3 decision(s) held while the slot is down - nothing was dropped
```

## Consequences

Positive: "zero dropped decisions" is now a fact with a test, not a claim; deferred decisions carry
their real cost (`waited_ms`) and their real author (`served_generation`); a dead slot produces a
visible backlog rather than silence.

Negative: during a swap, decisions wait — 1 s for a warm swap, 4.5 s for a rollback, and on real
hardware as long as the load takes. That is the honest price of a transaction, and it is why the queue
reports `max_wait_ms` instead of hiding it. There is also no `expire()`: a caller that needs a deadline
must impose it above the queue, because expiring here would be dropping under another name.

## Alternatives rejected

| Option | Why not |
|---|---|
| Drop with a counter | makes the metric true and the behaviour wrong |
| Block the caller on a lock | the semantic tier would stall behind a 4 GB load |
| Execute immediately against the old runtime | it is quiesced; and results would be misattributed |
| Reorder to prefer fresh decisions | changes what the model sees first |
| Expire parked tickets | that is a drop with a nicer name |
| Threads in the test | non-deterministic, and the queue's states are what matter |

## Verification

* `tests/test_queue.py` (14): immediate serve, deferred serve on the new generation, FIFO order, stats
  and `dropped = 0`, rollback serving at the restored generation, dead-slot pending (not lost), pump
  while down, handler failure isolation, refused swap not stranding tickets, the three scenario modes,
  unknown mode, CLI exit codes.
* `tests/test_queued_model.py` (8): a served call, payload fidelity, a down slot raising with a
  pending ticket, collecting it after recovery, a failing model, generation tagging across a swap, and
  the two tier integrations — dispatch through the queue, and abstain with zero dispatches when down.
* `testerd sim-queue`, `--broken`, `--down`: all exit 0; `dropped 0` in every report.
