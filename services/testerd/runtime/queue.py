"""Decisions that outlive a swap (FR-12.8: "zero dropped decisions").

`Slot` reports `downtime_s` — the window in which nothing can answer. This queue is what happens to
the questions asked during that window: they are **parked**, not dropped, and served against the
generation that is actually now running. Three properties matter, and each has a test:

1. **Nothing is dropped.** Every submitted decision ends up served, failed, or visibly pending. The
   only loss-like state is `pending`, and it is printed — a queue that silently discards would make
   "zero dropped" true by definition.
2. **Order survives the swap.** Parked decisions replay FIFO: a later request must not overtake an
   earlier one, because whatever the model sees first changes what it answers.
3. **A result is tagged with the generation that produced it.** A decision parked before a swap is
   answered by the *new* model, and the ticket says so. Silently attributing it to the old bundle
   would be a correctness bug that no latency metric would reveal.

Concurrency: in a threaded harness, requests arrive during the swap from another thread. Here they are
declared as `inflight=` so the ordering is deterministic — the queue sees exactly the same states
(`swapping`, `serving`, parked) either way.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

from .swap import Slot, SwapResult

Handler = Callable[[str, dict, int], object]


@dataclass
class Ticket:
    ticket_id: int
    request: str
    payload: dict
    submitted_ms: float
    submitted_generation: int
    status: str = "queued"  # queued | served | failed
    parked: bool = False
    served_generation: int | None = None
    waited_ms: float | None = None
    result: object | None = None
    error: str = ""

    def as_dict(self) -> dict:
        return {
            "id": self.ticket_id,
            "request": self.request,
            "status": self.status,
            "parked": self.parked,
            "submitted_generation": self.submitted_generation,
            "served_generation": self.served_generation,
            "waited_ms": round(self.waited_ms, 1) if self.waited_ms is not None else None,
            "result": self.result,
            "error": self.error,
        }

    def line(self) -> str:
        generation = (
            f"gen {self.served_generation}"
            if self.served_generation is not None
            else f"gen ? (submitted at {self.submitted_generation})"
        )
        waited = f"{self.waited_ms / 1000:.2f}s" if self.waited_ms is not None else "-"
        tag = " (deferred)" if self.parked and self.status == "served" else ""
        return f"#{self.ticket_id} {self.request:28s} {self.status:7s} {generation:20s} {waited}{tag}"


@dataclass(frozen=True)
class QueueStats:
    submitted: int
    served: int
    deferred: int
    failed: int
    pending: int
    max_wait_ms: float
    by_generation: dict[int, int] = field(default_factory=dict)

    @property
    def dropped(self) -> int:
        """Zero by construction: a decision is served, failed, or pending — never discarded.

        It is reported rather than assumed so the claim is visible in the run report, and so a future
        `expire()` (which would drop) has to make this property lie in an obvious place.
        """
        return 0

    def as_dict(self) -> dict:
        return {
            "submitted": self.submitted,
            "served": self.served,
            "deferred": self.deferred,
            "failed": self.failed,
            "pending": self.pending,
            "dropped": self.dropped,
            "max_wait_ms": round(self.max_wait_ms, 1),
            "by_generation": dict(self.by_generation),
        }

    def summary(self) -> str:
        return (
            f"submitted {self.submitted} · served {self.served} · deferred {self.deferred} · "
            f"failed {self.failed} · pending {self.pending} · dropped {self.dropped} · "
            f"max wait {self.max_wait_ms / 1000:.2f}s"
        )


class DecisionQueue:
    """Serve model decisions, or hold them until a swap finishes."""

    def __init__(self, slot: Slot, handler: Handler, *, clock=time.monotonic) -> None:
        self.slot = slot
        self.handler = handler
        self.clock = clock
        self._tickets: list[Ticket] = []
        self._queue: list[Ticket] = []
        self._next_id = 1
        self._swapping = False

    def submit(self, request: str, payload: dict | None = None) -> Ticket:
        ticket = Ticket(
            ticket_id=self._next_id,
            request=str(request),
            payload=dict(payload or {}),
            submitted_ms=self.clock(),
            submitted_generation=self.slot.generation,
        )
        self._next_id += 1
        self._tickets.append(ticket)
        if self._can_serve():
            self._execute(ticket)
        else:
            ticket.parked = True
            self._queue.append(ticket)
        return ticket

    def pump(self) -> list[Ticket]:
        """Serve parked decisions, in order, while the slot can answer."""
        served: list[Ticket] = []
        while self._queue and self._can_serve():
            ticket = self._queue.pop(0)
            self._execute(ticket)
            served.append(ticket)
        return served

    def swap(
        self, bundle: str, *, mid_episode: bool = False, inflight=()
    ) -> tuple[SwapResult, list[Ticket]]:
        """Swap the slot; decisions declared in `inflight` arrive while it is down."""
        self._swapping = True
        parked: list[Ticket] = []
        try:
            for item in inflight:
                request, payload = (item, None) if isinstance(item, str) else item
                parked.append(self.submit(request, payload))
            result = self.slot.swap(bundle, mid_episode=mid_episode)
        finally:
            self._swapping = False
        if self.slot.serving:
            self.pump()
        return result, parked

    def pending(self) -> list[Ticket]:
        return list(self._queue)

    def tickets(self) -> list[Ticket]:
        return list(self._tickets)

    def stats(self) -> QueueStats:
        served = [ticket for ticket in self._tickets if ticket.status == "served"]
        by_generation: dict[int, int] = {}
        for ticket in served:
            key = int(ticket.served_generation or 0)
            by_generation[key] = by_generation.get(key, 0) + 1
        return QueueStats(
            submitted=len(self._tickets),
            served=len(served),
            deferred=sum(1 for ticket in served if ticket.parked),
            failed=sum(1 for ticket in self._tickets if ticket.status == "failed"),
            pending=len(self._queue),
            max_wait_ms=max((ticket.waited_ms or 0.0 for ticket in served), default=0.0),
            by_generation=by_generation,
        )

    def _can_serve(self) -> bool:
        return bool(self.slot.serving) and not self._swapping

    def _execute(self, ticket: Ticket) -> None:
        generation = self.slot.generation
        try:
            ticket.result = self.handler(ticket.request, dict(ticket.payload), generation)
            ticket.served_generation = generation
            ticket.status = "served"
        except Exception as exc:  # noqa: BLE001 - one bad decision must not wedge the queue
            ticket.status = "failed"
            ticket.error = f"{type(exc).__name__}: {exc}"
        ticket.waited_ms = max(0.0, (self.clock() - ticket.submitted_ms) * 1000.0)
