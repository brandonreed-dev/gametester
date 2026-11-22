"""Scheduler guardrails (FR-7.7): plausibility is enforced, not requested.

The policy may emit anything; the guardrail decides what actually becomes input. A hard APM ceiling
over a rolling minute and a minimum interval between taps cannot be exceeded by a model, a mis-tuned
persona, or a retry storm — and every refusal is counted with its reason, so a run that hits the ceiling
says so instead of looking calm.
"""
from __future__ import annotations

from collections import Counter, deque

WINDOW_MS = 60_000.0


class Guardrails:
    def __init__(self, persona) -> None:
        self.apm_cap = float(persona.apm_cap)
        self.min_interval_ms = float(persona.min_interval_ms)
        self._accepted: deque[float] = deque()
        self.last_ms: float | None = None
        self.accepted = 0
        self.refused = Counter()
        self.max_apm_observed = 0.0

    def admit(self, t_ms: float) -> tuple[bool, str]:
        if self.last_ms is not None and t_ms - self.last_ms < self.min_interval_ms:
            self.refused["min_interval"] += 1
            return False, "min_interval"

        cutoff = t_ms - WINDOW_MS
        while self._accepted and self._accepted[0] < cutoff:
            self._accepted.popleft()
        if len(self._accepted) + 1 > self.apm_cap:
            self.refused["apm_cap"] += 1
            return False, "apm_cap"

        self._accepted.append(t_ms)
        self.last_ms = t_ms
        self.accepted += 1
        # Actions in the last minute, projected to a rate.
        self.max_apm_observed = max(self.max_apm_observed, float(len(self._accepted)))
        return True, "ok"

    def as_dict(self) -> dict:
        return {
            "accepted": self.accepted,
            "refused": dict(self.refused),
            "max_apm_observed": round(self.max_apm_observed, 1),
            "apm_cap": self.apm_cap,
            "min_interval_ms": self.min_interval_ms,
        }
