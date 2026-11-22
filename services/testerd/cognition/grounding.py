"""Strict grounding parse (FR-5.3, FR-5.4).

No raw model coordinate is ever dispatched. The model's JSON is validated against the contract's
shape, its coordinates are converted from the probe's convention into capture pixels, and anything
outside `[0, 1]` is a **parse failure** — not a clamped tap. A clamp turns "the model is confused"
into "tap the corner of the screen", which is exactly the accident this layer exists to prevent.
"""
from __future__ import annotations

from dataclasses import dataclass

ACTIONS = ("tap", "hold", "swipe", "none")
MAX_LABEL = 64


class ParseError(ValueError):
    """The payload does not satisfy the contract. Retry with repair, then abstain."""


class ModelOutputError(ValueError):
    """The model answered, but not with a JSON object. Repairable, like a parse error."""


class NoTarget(ParseError):
    """The model reported `action: none` — a legitimate abstention, not a failure."""


@dataclass(frozen=True)
class SemanticAction:
    kind: str
    x: float  # capture pixels, canonical (top-left origin)
    y: float
    label: str
    confidence: float
    normalized: tuple[float, float]  # canonical [0,1], top-left origin
    space: str  # the model's convention, for diagnostics

    def as_dict(self) -> dict:
        return {
            "kind": self.kind,
            "x": round(self.x, 2),
            "y": round(self.y, 2),
            "label": self.label,
            "confidence": round(self.confidence, 4),
            "normalized": [round(self.normalized[0], 4), round(self.normalized[1], 4)],
            "space": self.space,
        }


def _number(value, name: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ParseError(f"{name}_not_a_number")
    value = float(value)
    if not low <= value <= high:
        raise ParseError(f"{name}_out_of_range")
    return value

def to_pixels(
    x_norm: float, y_norm: float, width: float, height: float, space: str
) -> tuple[float, float]:
    if space == "bottom_left":
        return (x_norm * width, (1.0 - y_norm) * height)
    if space == "top_left":
        return (x_norm * width, y_norm * height)
    raise ValueError(f"unknown coordinate convention {space!r}")


def parse_output(payload, frame, space: str, *, require_target: bool = True) -> SemanticAction:
    if not isinstance(payload, dict):
        raise ParseError("payload_not_an_object")

    action = payload.get("action")
    if action not in ACTIONS:
        raise ParseError("unknown_action")
    if action == "none":
        raise NoTarget("model_abstained")

    if "confidence" not in payload:
        # Distinct from "not a number": several small VLMs answer with coordinates and no
        # confidence at all, and the safety gate must not invent one.
        raise ParseError("confidence_missing")
    confidence = _number(payload.get("confidence"), "confidence", 0.0, 1.0)

    target = payload.get("target")
    if target is None:
        if require_target:
            raise ParseError("missing_target")
        raise NoTarget("no_target")

    if not isinstance(target, dict):
        raise ParseError("target_not_an_object")

    x_norm = _number(target.get("x"), "x", 0.0, 1.0)
    y_norm = _number(target.get("y"), "y", 0.0, 1.0)

    label = target.get("label") or action
    if not isinstance(label, str):
        raise ParseError("label_not_a_string")
    label = label.strip()[:MAX_LABEL] or action

    x, y = to_pixels(x_norm, y_norm, frame.width, frame.height, space)
    # `normalized` is canonical (top-left) like `x`/`y`, so no consumer has to know the model's
    # convention. `space` records what the model used.
    canonical_y = 1.0 - y_norm if space == "bottom_left" else y_norm
    return SemanticAction(
        kind=action,
        x=x,
        y=y,
        label=label,
        confidence=confidence,
        normalized=(x_norm, canonical_y),
        space=space,
    )
