"""Hot-swap: quiesce -> load -> warmup -> atomic swap (FR-12.8, SM-7).

The slot is the only thing that knows what is being served. `bundle` and `generation` change
together, and only after the new runtime answers a health probe, so nothing ever observes a
half-swapped slot: either the old model is serving, or the new one is, or the slot is down.

A swap that cannot warm up restarts the previous bundle. Degrading to the model that was working
beats leaving a dead slot, and the result says `rolled_back` rather than pretending it succeeded.

The 5 s budget is a *metric*, not a veto: a swap that takes 8 s still ends up serving the new model
(it is real progress), but `within_budget` is False and the caller must treat that as a failure of
SM-7. Callers that captured `generation` before a model call can use `Slot.stale()` to discard
results computed against a bundle that has since been replaced.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Protocol


class Runtime(Protocol):
    """What a slot needs from a model server (llama.cpp, Ollama, ...)."""

    name: str

    def start(self, bundle: str) -> None:
        """Start serving `bundle`. May block while the process spawns and the model loads."""

    def healthy(self) -> bool:
        """True once the server answers a trivial request."""

    def failure(self) -> str | None:
        """Why the server will never become healthy (it exited), or None while it still might."""

    def identity(self) -> str | None:
        """What the server reports it is serving, or None when it does not say."""

    def stop(self) -> None:
        """Stop serving; the next `start` is a cold load."""


@dataclass(frozen=True)
class SwapPolicy:
    budget_s: float = 5.0
    health_timeout_s: float = 30.0
    poll_s: float = 0.05


@dataclass(frozen=True)
class SwapResult:
    status: str  # swapped | noop | refused | rolled_back | failed
    requested: str
    previous: str | None
    bundle: str | None  # what is being served now (None while the slot is down)
    generation: int
    elapsed_s: float
    phases: tuple[tuple[str, float], ...]
    reason: str
    budget_s: float

    @property
    def ok(self) -> bool:
        return self.status in ("swapped", "noop")

    @property
    def within_budget(self) -> bool:
        return self.elapsed_s <= self.budget_s

    @property
    def downtime_s(self) -> float:
        """How long the slot could not answer a decision (0 for noop and refused)."""
        return self.elapsed_s

    def as_dict(self) -> dict:
        return {
            "status": self.status,
            "requested": self.requested,
            "previous": self.previous,
            "bundle": self.bundle,
            "generation": self.generation,
            "elapsed_s": round(self.elapsed_s, 3),
            "phases": [[name, round(seconds, 3)] for name, seconds in self.phases],
            "reason": self.reason,
            "budget_s": self.budget_s,
            "within_budget": self.within_budget,
        }

    def summary(self) -> str:
        over = "" if self.within_budget else f" · OVER the {self.budget_s:g}s budget"
        return f"{self.status} {self.requested} in {self.elapsed_s:.2f}s · gen {self.generation}{over}"


def _normalise(text: str) -> str:
    return "".join(ch for ch in text.lower() if ch.isalnum())


class Slot:
    """One model slot: one runtime process, one bundle, one generation."""

    def __init__(
        self,
        runtime: Runtime,
        policy: SwapPolicy = SwapPolicy(),
        *,
        clock=time.monotonic,
        sleeper=time.sleep,
        human_mode: bool = False,
    ) -> None:
        self.runtime = runtime
        self.policy = policy
        self.clock = clock
        self.sleeper = sleeper
        self.human_mode = human_mode
        self.bundle: str | None = None
        self.generation = 0
        self.serving = False

    def stale(self, generation: int) -> bool:
        """True when a result computed at `generation` must not be used."""
        return generation != self.generation

    def swap(self, bundle: str, *, mid_episode: bool = False) -> SwapResult:
        started = self.clock()
        previous = self.bundle
        phases: list[tuple[str, float]] = []

        def finish(status: str, reason: str) -> SwapResult:
            return SwapResult(
                status=status,
                requested=bundle,
                previous=previous,
                bundle=self.bundle,
                generation=self.generation,
                elapsed_s=max(0.0, self.clock() - started),
                phases=tuple(phases),
                reason=reason,
                budget_s=self.policy.budget_s,
            )

        def fail(reason: str) -> SwapResult:
            """The new bundle is not usable: restore the previous one, or give up."""
            if previous is None:
                self.serving = False
                return finish("failed", f"{reason}; there was no previous bundle to restore")

            mark = self.clock()
            restored = False
            try:
                try:
                    self.runtime.stop()
                except Exception:  # noqa: BLE001 - a dead process must not block the rollback
                    pass
                self.runtime.start(previous)
                restored = self._warm() is None
            except Exception as exc:  # noqa: BLE001 - rollback failures are reported, not raised
                reason = f"{reason}; restarting {previous} raised {exc}"
            phases.append(("rollback", self.clock() - mark))

            self.serving = restored
            if restored:
                return finish("rolled_back", f"{reason}; restored {previous}")
            return finish("failed", f"{reason}; {previous} would not restart either")

        if mid_episode and self.human_mode:
            return finish("refused", "mid-episode swap is not allowed in human mode")

        if self.serving and bundle == self.bundle:
            return finish("noop", f"already serving {bundle}")

        mark = self.clock()
        if self.serving:
            try:
                self.runtime.stop()
            except Exception as exc:  # noqa: BLE001 - reported as a failed swap
                self.serving = False
                return finish("failed", f"could not quiesce the runtime: {exc}")
            self.serving = False
        phases.append(("quiesce", self.clock() - mark))

        mark = self.clock()
        try:
            self.runtime.start(bundle)
        except Exception as exc:  # noqa: BLE001 - reported as a failed swap
            phases.append(("load", self.clock() - mark))
            return fail(f"the runtime refused to load {bundle}: {exc}")
        phases.append(("load", self.clock() - mark))

        mark = self.clock()
        problem = self._warm()
        phases.append(("warmup", self.clock() - mark))

        if problem:
            return fail(f"{bundle}: {problem}")
        reported = self.runtime.identity()
        if reported and not self._identity_matches(reported, bundle):
            return fail(f"the runtime reports {reported!r} after loading {bundle!r}")

        self.bundle = bundle
        self.serving = True
        self.generation += 1
        return finish("swapped", f"{bundle} is serving")

    def _warm(self) -> str | None:
        """None once healthy, else the reason it never got there.

        The exit check comes first. A process that has already exited is a fact, not a timeout — and
        anything answering on the port after that is *not* our server (a leftover from an earlier
        start, or another model entirely), so its 200 must not be trusted.
        """
        deadline = self.clock() + self.policy.health_timeout_s
        while True:
            problem = self.runtime.failure()
            if problem:
                return problem
            if self.runtime.healthy():
                return None
            if self.clock() > deadline:
                break
            self.sleeper(self.policy.poll_s)
        return f"did not become healthy within {self.policy.health_timeout_s:g}s"

    @staticmethod
    def _identity_matches(reported: str, bundle: str) -> bool:
        """Best-effort check that the server swapped rather than silently kept the old model.

        Names pass when one normalised form contains the other and the shorter is at least four
        characters — enough to catch `qwen3-vl-9b` still serving after `qwen3-vl-4b` was requested,
        loose enough to accept a server that suffixes its identity (`…-instruct@q4_k_m`). An
        unparseable identity is not treated as a contradiction.
        """
        a, b = _normalise(reported), _normalise(bundle)
        if not a or not b or a == b:
            return True
        shorter, longer = sorted((a, b), key=len)
        return len(shorter) >= 4 and shorter in longer
