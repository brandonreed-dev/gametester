"""Session behaviour (FR-7.4): pauses, idles, retries and the rage-quit threshold.

The acceptance criterion is statistical (±20 % on idle and retry rates), so the simulator is a small
state machine driven by the persona's probabilities, and the report compares what happened with what was
declared. A session that never idles when the persona says 2 % is a bug even if every tap was perfect.
"""
from __future__ import annotations

import random
from dataclasses import dataclass

from .timing import idle_ms, pause_ms, reaction_ms


@dataclass(frozen=True)
class SessionStats:
    steps: int
    idles: int
    retries: int
    pauses: int
    failures: int
    quit_early: bool
    duration_ms: float
    idle_rate: float
    retry_rate: float
    pause_share: float

    def as_dict(self) -> dict:
        return {
            "steps": self.steps,
            "idles": self.idles,
            "retries": self.retries,
            "pauses": self.pauses,
            "failures": self.failures,
            "quit_early": self.quit_early,
            "duration_ms": round(self.duration_ms, 1),
            "idle_rate": round(self.idle_rate, 4),
            "retry_rate": round(self.retry_rate, 4),
            "pause_share": round(self.pause_share, 4),
        }


def simulate_session(
    persona,
    rng: random.Random,
    *,
    steps: int = 40,
    failure_rate: float = 0.1,
) -> SessionStats:
    elapsed = 0.0
    idles = retries = pauses = failures = 0
    quit_early = False
    consecutive = 0

    for _ in range(steps):
        elapsed += reaction_ms(persona, rng)
        if rng.random() < persona.idle_probability:
            idles += 1
            elapsed += idle_ms(persona, rng)
        if rng.random() < 0.25:  # a transition happened before this action
            pauses += 1
            elapsed += pause_ms(persona, rng)

        if rng.random() < failure_rate:
            failures += 1
            consecutive += 1
            if consecutive >= persona.rage_quit_failures:
                quit_early = True
                break
            if rng.random() < persona.retry_probability:
                retries += 1
                elapsed += reaction_ms(persona, rng, elapsed_s=elapsed / 1000.0)
        else:
            consecutive = 0

    duration = elapsed / 1000.0
    denominator = max(1, steps)
    return SessionStats(
        steps=steps,
        idles=idles,
        retries=retries,
        pauses=pauses,
        failures=failures,
        quit_early=quit_early,
        duration_ms=elapsed,
        idle_rate=idles / denominator,
        retry_rate=retries / denominator,
        pause_share=pauses / denominator,
    )
