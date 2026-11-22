"""Check results and the run verdict (the DSL's `checks:` section).

Three states, not two. A check that cannot evaluate — no log lines captured, no frames, no golden —
is **inconclusive**, and a run with an inconclusive check is not certified. Two-state pass/fail
would silently turn "we did not measure it" into "it passed".
"""
from __future__ import annotations

from dataclasses import dataclass, field

PASS = "pass"
FAIL = "fail"
INCONCLUSIVE = "inconclusive"


@dataclass(frozen=True)
class CheckResult:
    kind: str
    name: str
    status: str
    detail: str
    evidence: dict = field(default_factory=dict)

    @property
    def failed(self) -> bool:
        return self.status == FAIL

    @property
    def inconclusive(self) -> bool:
        return self.status == INCONCLUSIVE

    def as_dict(self) -> dict:
        return {
            "kind": self.kind,
            "name": self.name,
            "status": self.status,
            "detail": self.detail,
            "evidence": self.evidence,
        }


@dataclass(frozen=True)
class Verdict:
    status: str
    checks: tuple[CheckResult, ...]

    @property
    def failed(self) -> tuple[CheckResult, ...]:
        return tuple(check for check in self.checks if check.failed)

    @property
    def inconclusive(self) -> tuple[CheckResult, ...]:
        return tuple(check for check in self.checks if check.inconclusive)

    def as_dict(self) -> dict:
        return {
            "status": self.status,
            "checks": [check.as_dict() for check in self.checks],
        }

    def render(self) -> str:
        lines = [f"verdict: {self.status}"]
        for check in self.checks:
            lines.append(f"  {check.status:12s} {check.kind:11s} {check.detail}")
        return "\n".join(lines)


def aggregate(checks: list[CheckResult] | tuple[CheckResult, ...]) -> Verdict:
    """A failure dominates; otherwise an inconclusive check blocks certification."""
    checks = tuple(checks)
    if any(check.failed for check in checks):
        status = FAIL
    elif not checks or any(check.inconclusive for check in checks):
        status = INCONCLUSIVE
    else:
        status = PASS
    return Verdict(status, checks)
