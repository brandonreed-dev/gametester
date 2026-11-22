"""The defect record and its triage view (FR-9.8, FR-9.9).

`cls` is the class a person triages by (crash, block, visual, perf) plus `ux` — the class FR-7.5
insists on for human-mode failures, because a human playing badly is a finding about the interface,
not a defect in the build. `is_defect` draws that line, and the report keeps the two lists apart.
"""
from __future__ import annotations

from dataclasses import dataclass, field

CLASSES = ("crash", "block", "visual", "perf", "ux")
SEVERITIES = ("blocker", "major", "minor", "info")
_RANK = {name: index for index, name in enumerate(SEVERITIES)}


@dataclass(frozen=True)
class Defect:
    defect_id: str
    signature: str
    title: str
    cls: str
    severity: str
    confidence: str  # high | medium | low
    occurrences: int = 1
    first_seen_ms: float | None = None
    last_seen_ms: float | None = None
    owner: str = ""
    evidence: dict = field(default_factory=dict)
    repro: dict = field(default_factory=dict)

    @property
    def is_defect(self) -> bool:
        """Human-mode UX findings are reported, but they are not build defects (FR-7.5)."""
        return self.cls != "ux"

    def as_dict(self) -> dict:
        return {
            "id": self.defect_id,
            "signature": self.signature,
            "title": self.title,
            "class": self.cls,
            "severity": self.severity,
            "confidence": self.confidence,
            "occurrences": self.occurrences,
            "first_seen_ms": self.first_seen_ms,
            "last_seen_ms": self.last_seen_ms,
            "owner": self.owner,
            "evidence": self.evidence,
            "repro": self.repro,
            "is_defect": self.is_defect,
        }

    def line(self) -> str:
        count = f" x{self.occurrences}" if self.occurrences > 1 else ""
        return f"{self.severity:7s} {self.cls:6s} {self.confidence:6s} {self.title}{count}"


@dataclass(frozen=True)
class DefectReport:
    run_id: str
    mode: str
    defects: tuple[Defect, ...] = ()
    notes: tuple[str, ...] = ()

    @property
    def build_defects(self) -> tuple[Defect, ...]:
        return tuple(defect for defect in self.defects if defect.is_defect)

    @property
    def ux_findings(self) -> tuple[Defect, ...]:
        return tuple(defect for defect in self.defects if not defect.is_defect)

    @property
    def clean(self) -> bool:
        """No *build* defects. UX findings from human-mode runs do not fail a build (FR-7.5)."""
        return not self.build_defects

    @property
    def blocked(self) -> bool:
        return any(defect.severity == "blocker" for defect in self.build_defects)

    def by_class(self) -> dict[str, list[Defect]]:
        grouped: dict[str, list[Defect]] = {}
        for defect in self.defects:
            grouped.setdefault(defect.cls, []).append(defect)
        return grouped

    def by_severity(self) -> dict[str, int]:
        counts = {name: 0 for name in SEVERITIES}
        for defect in self.build_defects:
            counts[defect.severity] += 1
        return counts

    def as_dict(self) -> dict:
        return {
            "run_id": self.run_id,
            "mode": self.mode,
            "clean": self.clean,
            "blocked": self.blocked,
            "counts": {
                "defects": len(self.build_defects),
                "ux_findings": len(self.ux_findings),
                "by_severity": self.by_severity(),
            },
            "defects": [defect.as_dict() for defect in self.build_defects],
            "ux_findings": [defect.as_dict() for defect in self.ux_findings],
            "notes": list(self.notes),
        }

    def render(self) -> str:
        defects = self.build_defects
        head = (
            f"{self.run_id} [{self.mode}] · {len(defects)} defect(s)"
            if defects
            else f"{self.run_id} [{self.mode}] · clean"
        )
        if defects:
            counts = ", ".join(
                f"{count} {name}" for name, count in self.by_severity().items() if count
            )
            head += f" ({counts})"
        lines = [head]
        lines += [f"  {defect.line()}" for defect in defects]
        if self.ux_findings:
            lines.append(f"  ux findings (not defects): {len(self.ux_findings)}")
            lines += [f"    {defect.line()}" for defect in self.ux_findings]
        lines += [f"  note: {note}" for note in self.notes]
        return "\n".join(lines)


def sort_defects(defects) -> tuple[Defect, ...]:
    """Blockers first, then by class order, then the most frequent, then by id for determinism."""
    class_rank = {name: index for index, name in enumerate(CLASSES)}
    return tuple(
        sorted(
            defects,
            key=lambda defect: (
                _RANK.get(defect.severity, len(_RANK)),
                class_rank.get(defect.cls, len(class_rank)),
                -defect.occurrences,
                defect.defect_id,
            ),
        )
    )
