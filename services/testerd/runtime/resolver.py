"""Slot resolution from measurements (FR-12.6, FR-12.11).

The registry says what a role *needs*; this decides which installed bundle provides it, using the
numbers the harness has actually measured — grounding accuracy, OCR exactness, latency, swap time and
a VRAM estimate — instead of the model's name or its size.

Two rules matter more than the ranking:

* **A slot budget is a constraint, not a preference.** A bundle measured at 17 s cannot fill a role
  that must swap in 5 s, however accurate it is. It is refused with the measurement as the reason.
* **Composition is a real answer.** When no single bundle satisfies `[image, json, ocr]`, two bundles
  (a VLM and an OCR model) can, and the decision says so rather than failing.

Every candidate carries where its numbers came from; an unmeasured bundle is not silently trusted with
a role, it is marked and ranked last.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

REQUIREMENTS = {"image": "vision", "vision": "vision", "text": "text", "json": "json", "ocr": "ocr"}

_PREFERENCE = {
    "grounding_accuracy": lambda c: -c.accuracy if c.accuracy is not None else 0.0,
    "accuracy": lambda c: -max(c.accuracy or 0.0, c.ocr_accuracy or 0.0),
    "ocr_accuracy": lambda c: -c.ocr_accuracy if c.ocr_accuracy is not None else 0.0,
    "json_accuracy": lambda c: -c.json_accuracy if c.json_accuracy is not None else 0.0,
    "reasoning_quality": lambda c: -max(c.json_accuracy or 0.0, c.accuracy or 0.0),
    "p95_latency": lambda c: c.p95_ms if c.p95_ms is not None else float("inf"),
    "swap_time": lambda c: c.swap_s if c.swap_s is not None else float("inf"),
}


@dataclass(frozen=True)
class Candidate:
    alias: str
    capabilities: frozenset[str]
    accuracy: float | None = None  # grounding hit rate
    ocr_accuracy: float | None = None  # OCR exact rate
    json_accuracy: float | None = None  # text-only actionable rate
    p95_ms: float | None = None
    swap_s: float | None = None
    vram_mb: float | None = None
    ctx: int | None = None
    measured: bool = False
    discovered: bool = True
    notes: str = ""

    def as_dict(self) -> dict:
        return {
            "alias": self.alias,
            "capabilities": sorted(self.capabilities),
            "accuracy": round(self.accuracy, 4) if self.accuracy is not None else None,
            "ocr_accuracy": round(self.ocr_accuracy, 4) if self.ocr_accuracy is not None else None,
            "json_accuracy": round(self.json_accuracy, 4) if self.json_accuracy is not None else None,
            "p95_ms": round(self.p95_ms, 1) if self.p95_ms is not None else None,
            "swap_s": round(self.swap_s, 2) if self.swap_s is not None else None,
            "vram_mb": round(self.vram_mb) if self.vram_mb is not None else None,
            "ctx": self.ctx,
            "measured": self.measured,
            "discovered": self.discovered,
            "notes": self.notes,
        }


@dataclass(frozen=True)
class SlotDecision:
    slot: str
    policy: str
    chosen: str | None
    composition: tuple[str, ...]
    rejected: tuple[tuple[str, str], ...] = ()
    scores: tuple[tuple[str, float], ...] = ()

    @property
    def ok(self) -> bool:
        return self.chosen is not None or bool(self.composition)

    def as_dict(self) -> dict:
        return {
            "slot": self.slot,
            "policy": self.policy,
            "chosen": self.chosen,
            "composition": list(self.composition),
            "rejected": [{"alias": alias, "reason": reason} for alias, reason in self.rejected],
            "scores": [{"alias": alias, "score": round(score, 4)} for alias, score in self.scores],
            "ok": self.ok,
        }

    def summary(self) -> str:
        if self.chosen:
            head = f"{self.slot}: {self.chosen}"
        elif self.composition:
            head = f"{self.slot}: composed {', '.join(self.composition)}"
        else:
            head = f"{self.slot}: unresolved"
        if self.rejected:
            head += f" · refused {len(self.rejected)}"
        return head


class SlotResolver:
    """Resolve slots against measured candidates."""

    def __init__(self, candidates: list[Candidate]) -> None:
        self.candidates = {candidate.alias: candidate for candidate in candidates}
    def resolve(self, slots: dict) -> list[SlotDecision]:
        return [self.resolve_slot(name, spec or {}) for name, spec in slots.items()]

    def resolve_slot(self, name: str, spec: dict) -> SlotDecision:
        policy = str(spec.get("policy", "pinned"))
        requires = {REQUIREMENTS.get(str(item).lower(), str(item).lower()) for item in spec.get("requires", [])}
        constraints = dict(spec.get("constraints") or {})
        prefer = list(spec.get("prefer") or [])
        raw_candidates = spec.get("candidates") or []
        if isinstance(raw_candidates, str):
            # `candidates: auto` is a scalar in YAML; iterating it would yield "a", "u", "t", "o".
            raw_candidates = [raw_candidates]
        if "auto" in raw_candidates and "policy" not in spec:
            # `candidates: auto` with no policy means "resolve from everything measured".
            policy = "auto_by_score"
        pinned = [str(alias) for alias in raw_candidates if str(alias) != "auto"]

        pool = [
            candidate
            for candidate in self.candidates.values()
            if policy == "auto_by_score" and not pinned or candidate.alias in pinned
        ]
        if policy != "auto_by_score":
            pool = [self.candidates[alias] for alias in pinned if alias in self.candidates]
            for alias in pinned:
                if alias not in self.candidates:
                    pool.append(Candidate(alias, frozenset(), discovered=False, notes="not on disk"))

        rejected: list[tuple[str, str]] = []
        feasible: list[Candidate] = []
        for candidate in pool:
            reason = self._refuse(candidate, requires, constraints)
            if reason:
                rejected.append((candidate.alias, reason))
            else:
                feasible.append(candidate)

        if feasible:
            feasible.sort(key=lambda candidate: self._score(candidate, prefer))
            return SlotDecision(name, policy, feasible[0].alias, (), tuple(rejected))

        composition = self._compose(pool, requires, constraints)
        return SlotDecision(name, policy, None, composition, tuple(rejected))

    @staticmethod
    def _refuse(candidate: Candidate, requires: set[str], constraints: dict) -> str:
        if not candidate.discovered:
            # A pinned alias that is no longer on disk is a config problem, not a capability gap.
            return "not on disk (pinned alias)"
        missing = requires - candidate.capabilities
        if missing:
            return f"missing {sorted(missing)}"
        if not candidate.measured:
            return "unmeasured: no bench, OCR or swap result"
        max_vram = constraints.get("max_vram_mb")
        if max_vram is not None and candidate.vram_mb is not None and candidate.vram_mb > max_vram:
            return f"vram {candidate.vram_mb:.0f} MB > {max_vram} MB"
        min_ctx = constraints.get("min_ctx")
        if min_ctx is not None and candidate.ctx is not None and candidate.ctx < min_ctx:
            return f"ctx {candidate.ctx} < {min_ctx}"
        max_p95 = constraints.get("max_latency_ms")
        if max_p95 is not None and candidate.p95_ms is not None and candidate.p95_ms > max_p95:
            return f"p95 {candidate.p95_ms:.0f} ms > {max_p95} ms"
        max_swap = constraints.get("max_swap_s")
        if max_swap is not None and candidate.swap_s is not None and candidate.swap_s > max_swap:
            return f"swap {candidate.swap_s:.2f} s > {max_swap} s"
        return ""

    @staticmethod
    def _score(candidate: Candidate, prefer: list[str]) -> tuple:
        parts = [_PREFERENCE[key](candidate) for key in prefer if key in _PREFERENCE]
        parts.append(0 if candidate.measured else 1)
        return tuple(parts) or (0 if candidate.measured else 1,)

    @staticmethod
    def _compose(pool: list[Candidate], requires: set[str], constraints: dict) -> tuple[str, ...]:
        """Cover each requirement with its own bundle when no single one covers them all."""
        chosen: list[str] = []
        for requirement in sorted(requires):
            scored = []
            for candidate in pool:
                if requirement not in candidate.capabilities:
                    continue
                if SlotResolver._refuse(candidate, {requirement}, constraints):
                    continue
                if requirement == "ocr":
                    score = -candidate.ocr_accuracy if candidate.ocr_accuracy is not None else 0.0
                else:
                    score = -candidate.accuracy if candidate.accuracy is not None else 0.0
                scored.append((score, candidate.alias))
            if not scored:
                return ()
            scored.sort()
            if scored[0][1] not in chosen:
                chosen.append(scored[0][1])
        return tuple(chosen)

