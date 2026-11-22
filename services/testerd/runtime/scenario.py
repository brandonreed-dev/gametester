"""Swap scenario: cold load, a refused mid-episode swap, then a real swap (FR-12.8, SM-7).

A 9 B bundle is loaded cold, a human-mode swap is attempted mid-episode and refused, and then the
slot moves to the 4 B bundle. In `slow` mode the cold load alone takes 4.2 s, so the swap lands at
5.8 s and is reported over the 5 s budget; in `broken` mode the 4 B bundle never becomes healthy and
the slot rolls back to the 9 B it was already serving.
"""
from __future__ import annotations

from dataclasses import dataclass

from .fake import FakeClock, FakeRuntime
from .queue import DecisionQueue, QueueStats, Ticket
from .swap import Slot, SwapPolicy, SwapResult

BOOTSTRAP = "qwen3-vl-9b"
TARGET = "qwen3-vl-4b"
MODES = ("fast", "slow", "broken")


@dataclass
class SwapScenario:
    mode: str
    steps: tuple[SwapResult, ...]
    serving: str | None
    generation: int
    elapsed_s: float

    def as_dict(self) -> dict:
        return {
            "mode": self.mode,
            "steps": [step.as_dict() for step in self.steps],
            "serving": self.serving,
            "generation": self.generation,
            "elapsed_s": round(self.elapsed_s, 3),
        }

    def summary(self) -> str:
        return (
            f"{self.mode}: {len(self.steps)} swap(s) · serving {self.serving or 'nothing'} "
            f"· gen {self.generation} · t={self.elapsed_s:.2f}s"
        )


@dataclass
class QueueScenario:
    mode: str
    swaps: tuple[SwapResult, ...]
    tickets: tuple[Ticket, ...]
    stats: QueueStats
    serving: str | None
    generation: int
    elapsed_s: float

    def as_dict(self) -> dict:
        return {
            "mode": self.mode,
            "swaps": [swap.as_dict() for swap in self.swaps],
            "tickets": [ticket.as_dict() for ticket in self.tickets],
            "stats": self.stats.as_dict(),
            "serving": self.serving,
            "generation": self.generation,
            "elapsed_s": round(self.elapsed_s, 3),
        }

    def summary(self) -> str:
        return (
            f"{self.mode}: serving {self.serving or 'nothing'} · gen {self.generation} · "
            f"{self.stats.summary()}"
        )


def run_queue_scenario(mode: str = "swap") -> QueueScenario:
    """Decisions before, during and after a swap — in a healthy slot, a rollback, and a dead one.

    `inflight` stands in for the semantic tier asking a question while the slot is quiesced. In a
    threaded harness those requests arrive from another thread; declaring them makes the ordering
    deterministic without changing which states the queue passes through.
    """
    if mode not in ("swap", "broken", "down"):
        raise ValueError(f"mode must be swap, broken or down, not {mode!r}")

    clock = FakeClock()
    runtime = FakeRuntime(clock)
    slot = Slot(
        runtime,
        SwapPolicy(budget_s=5.0, health_timeout_s=3.0),
        clock=clock,
        sleeper=clock.sleep,
        human_mode=True,
    )
    queue = DecisionQueue(
        slot,
        lambda request, payload, generation: f"{request}@{generation}",
        clock=clock,
    )

    boot, _ = queue.swap(BOOTSTRAP)
    queue.submit("ground:intent=continue")

    target = TARGET if mode != "broken" else "qwen3-vl-2b"
    if mode == "broken":
        runtime.broken.add(target)
    elif mode == "down":
        runtime.broken.update({target, BOOTSTRAP})
    swap, _ = queue.swap(
        target, inflight=["ground:intent=continue", ("classify:state", {"frame": 42})]
    )
    queue.submit("summarise:diff")

    return QueueScenario(
        mode=mode,
        swaps=(boot, swap),
        tickets=tuple(queue.tickets()),
        stats=queue.stats(),
        serving=slot.bundle if slot.serving else None,
        generation=slot.generation,
        elapsed_s=clock(),
    )


def queue_expectations_met(scenario: QueueScenario) -> bool:
    stats = scenario.stats
    if stats.dropped != 0 or stats.submitted != len(scenario.tickets):
        return False
    if scenario.mode == "swap":
        return (
            stats.served == 4
            and stats.deferred == 2
            and stats.pending == 0
            and stats.by_generation == {1: 1, 2: 3}
            and scenario.serving == TARGET
        )
    if scenario.mode == "broken":
        return (
            scenario.swaps[-1].status == "rolled_back"
            and stats.served == 4
            and stats.pending == 0
            and stats.by_generation == {1: 4}
            and scenario.serving == BOOTSTRAP
        )
    return (
        scenario.swaps[-1].status == "failed"
        and stats.served == 1
        and stats.pending == 3
        and scenario.serving is None
    )


def run_swap_scenario(mode: str = "fast", *, budget_s: float = 5.0) -> SwapScenario:
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}, not {mode!r}")

    clock = FakeClock()
    runtime = FakeRuntime(
        clock,
        start_s=4.2 if mode == "slow" else 0.4,
        warmup_s=1.6 if mode == "slow" else 0.6,
        broken=(TARGET,) if mode == "broken" else (),
    )
    slot = Slot(
        runtime,
        SwapPolicy(budget_s=budget_s, health_timeout_s=3.0),
        clock=clock,
        sleeper=clock.sleep,
        human_mode=True,
    )

    steps = (
        slot.swap(BOOTSTRAP),  # nothing is serving yet: a cold load, not a swap
        slot.swap(TARGET, mid_episode=True),  # a human is playing: refused, nothing touched
        slot.swap(TARGET),  # the real swap
    )
    return SwapScenario(
        mode=mode,
        steps=steps,
        serving=slot.bundle,
        generation=slot.generation,
        elapsed_s=clock(),
    )
