"""A grounding model that answers through the decision queue (FR-12.8).

The tier calls `model.ground(frame, intent, repair=...)` and knows nothing about swaps; this adapter
makes that call a ticket. That is the whole point: the tier's repair/abstain logic (ADR-010) keeps
working unchanged, and a decision asked during a swap waits instead of vanishing.

Two behaviours are deliberate:

* **The queue belongs to the adapter.** It is constructed here, so one adapter owns one slot and one
  request namespace. A shared queue with a handler that guesses from `request` would be a dispatcher
  nobody asked for.
* **Failure is an exception, not a silent empty answer.** A slot that is down raises
  `DecisionUnavailable`, which the tier already treats as `model_error` → abstain. An empty dict
  would instead look like a model that refused, and the report would blame the model.
"""
from __future__ import annotations

import time

from ..runtime.queue import DecisionQueue, QueueStats, Ticket
from ..runtime.swap import Slot, SwapResult


class DecisionUnavailable(RuntimeError):
    """The queue could not answer now: the slot is down or the model call failed."""

    def __init__(self, ticket: Ticket) -> None:
        self.ticket = ticket
        self.status = ticket.status
        detail = ticket.error or "the model slot is not serving"
        super().__init__(f"decision {ticket.status}: {detail}")


class QueuedGroundingModel:
    """Drop-in `GroundingModel` whose calls are queued, parked and generation-tagged."""

    def __init__(self, model, slot: Slot, *, clock=time.monotonic) -> None:
        self.model = model
        self.queue = DecisionQueue(slot, self._serve, clock=clock)
        self.last_ticket: Ticket | None = None

    def _serve(self, request: str, payload: dict, generation: int):
        if request != "ground":
            raise KeyError(f"unknown request {request!r}")
        return self.model.ground(payload["frame"], payload["intent"], repair=payload["repair"])

    def submit(self, frame, intent: str, repair: bool = False) -> Ticket:
        """Non-blocking variant, for callers that can pump and collect the result themselves."""
        return self.queue.submit(
            "ground", {"frame": frame, "intent": intent, "repair": bool(repair)}
        )

    def ground(self, frame, intent: str, repair: bool = False) -> dict:
        return self.resolve(self.submit(frame, intent, repair))

    def resolve(self, ticket: Ticket) -> dict:
        if ticket.status != "served":
            raise DecisionUnavailable(ticket)
        self.last_ticket = ticket
        return ticket.result

    def swap(self, bundle: str, **kwargs) -> SwapResult:
        return self.queue.swap(bundle, **kwargs)[0]

    def stats(self) -> QueueStats:
        return self.queue.stats()
