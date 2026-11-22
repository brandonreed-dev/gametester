"""Grounding contracts as data (FR-5.6).

A contract is a YAML file under `models/contracts/`. Family-specific contracts override prompts and
parsers; they never widen the safety rules, so `GroundingContract` only imports the fields that the
pipeline enforces and keeps the rest as `raw`.

Missing fields fall back to the generic contract, so a family file can be three lines long and still
inherit a sane confidence floor and a repair budget.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

CONTRACTS_DIR = Path(__file__).resolve().parents[3] / "models" / "contracts"
GENERIC_PATH = CONTRACTS_DIR / "generic-grounding.yaml"

VALID_SPACES = ("top_left", "bottom_left")


@dataclass(frozen=True)
class GroundingContract:
    id: str
    coord_mode: str  # model_declared | top_left | bottom_left
    min_confidence: float
    repair_retries: int
    forbid_labels: tuple[str, ...]
    require_target: bool
    raw: dict = field(default_factory=dict, repr=False)

    @property
    def pinned_space(self) -> str | None:
        return self.coord_mode if self.coord_mode in VALID_SPACES else None

    @classmethod
    def from_dict(cls, data: dict, *, base: "GroundingContract | None" = None) -> "GroundingContract":
        base = base or cls.generic()
        safety = data.get("safety", {}) or {}
        repair = data.get("repair", {}) or {}

        coord_space = data.get("coord_space")
        coord_mode = str(coord_space or data.get("coord_normalisation") or base.coord_mode)
        if coord_mode not in VALID_SPACES and coord_mode != "model_declared":
            raise ValueError(f"unknown coordinate convention {coord_mode!r}")

        min_confidence = float(safety.get("min_confidence", base.min_confidence))
        if not 0.0 <= min_confidence <= 1.0:
            raise ValueError("min_confidence must be in [0, 1]")

        retries = int(repair.get("retries", base.repair_retries))
        if retries < 0:
            raise ValueError("repair.retries must be >= 0")

        forbid = safety.get("forbid_actions_on", base.forbid_labels)
        if not isinstance(forbid, (list, tuple)):
            raise ValueError("forbid_actions_on must be a list")

        merged = dict(base.raw)
        merged.update(data)
        return cls(
            id=str(data.get("id", base.id)),
            coord_mode=coord_mode,
            min_confidence=min_confidence,
            repair_retries=retries,
            forbid_labels=tuple(str(label) for label in forbid),
            require_target=bool(safety.get("require_target_for_actions", base.require_target)),
            raw=merged,
        )

    @classmethod
    def load(cls, path: str | Path, *, base: "GroundingContract | None" = None) -> "GroundingContract":
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        if not isinstance(data, dict):
            raise ValueError(f"contract {path} must be a mapping")
        return cls.from_dict(data, base=base)

    @classmethod
    def generic(cls) -> "GroundingContract":
        data = yaml.safe_load(GENERIC_PATH.read_text(encoding="utf-8")) or {}
        safety = data.get("safety", {}) or {}
        repair = data.get("repair", {}) or {}
        return cls(
            id=str(data.get("id", "generic-grounding")),
            coord_mode=str(data.get("coord_normalisation", "model_declared")),
            min_confidence=float(safety.get("min_confidence", 0.55)),
            repair_retries=int(repair.get("retries", 1)),
            forbid_labels=tuple(str(label) for label in safety.get("forbid_actions_on", ())),
            require_target=bool(safety.get("require_target_for_actions", True)),
            raw=data,
        )

    @classmethod
    def for_model(cls, name: str) -> "GroundingContract":
        """Family contract if one exists, else the generic fallback."""
        generic = cls.generic()
        candidate = CONTRACTS_DIR / f"{name}.yaml"
        if candidate.exists():
            return cls.load(candidate, base=generic)
        return generic
