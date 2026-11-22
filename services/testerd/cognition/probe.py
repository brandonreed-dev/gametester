"""Coordinate convention probe (FR-5.3).

Models disagree about the origin: most return top-left, many vision backbones return bottom-left.
A contract can declare the convention, but the declaration is a claim — the probe tests it.

The probe asks the model to ground a marker whose position is known exactly, then compares the answer
under both conventions. The convention with the smaller error wins, provided it is inside the
tolerance; otherwise the answer is "unknown" and the tier must not dispatch.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

# Not centred: a marker on the diagonal would be ambiguous between the two conventions.
MARKER_NORM = (0.25, 0.2)


@dataclass(frozen=True)
class ProbeResult:
    ok: bool
    observed: str  # top_left | bottom_left | unknown
    error_px: float
    reason: str

    def as_dict(self) -> dict:
        return {
            "ok": self.ok,
            "observed": self.observed,
            "error_px": round(self.error_px, 2),
            "reason": self.reason,
        }


class CoordinateProbe:
    def __init__(
        self,
        model,
        frame,
        *,
        marker_norm: tuple[float, float] = MARKER_NORM,
        tolerance_px: float = 10.0,
        intent: str = "the small calibration marker",
    ) -> None:
        self._model = model
        self._frame = frame
        self.marker_norm = marker_norm
        self.tolerance_px = float(tolerance_px)
        self.intent = intent

    def _errors(self, x_norm: float, y_norm: float) -> tuple[float, float]:
        width = float(self._frame.width)
        height = float(self._frame.height)
        expected_x = self.marker_norm[0] * width
        expected_y = self.marker_norm[1] * height
        error_top_left = math.hypot(x_norm * width - expected_x, y_norm * height - expected_y)
        error_bottom_left = math.hypot(
            x_norm * width - expected_x, (1.0 - y_norm) * height - expected_y
        )
        return error_top_left, error_bottom_left

    def run(self) -> ProbeResult:
        try:
            payload = self._model.ground(self._frame, self.intent, repair=False)
        except Exception:
            return ProbeResult(False, "unknown", math.inf, "probe_model_error")

        target = payload.get("target") if isinstance(payload, dict) else None
        if not isinstance(target, dict):
            return ProbeResult(False, "unknown", math.inf, "probe_no_target")

        try:
            x_norm = float(target["x"])
            y_norm = float(target["y"])
        except (KeyError, TypeError, ValueError):
            return ProbeResult(False, "unknown", math.inf, "probe_bad_coordinates")

        if not (0.0 <= x_norm <= 1.0 and 0.0 <= y_norm <= 1.0):
            return ProbeResult(False, "unknown", math.inf, "probe_out_of_range")

        error_top_left, error_bottom_left = self._errors(x_norm, y_norm)
        if min(error_top_left, error_bottom_left) > self.tolerance_px:
            return ProbeResult(
                False, "unknown", min(error_top_left, error_bottom_left), "probe_inconclusive"
            )

        observed = "top_left" if error_top_left <= error_bottom_left else "bottom_left"
        return ProbeResult(True, observed, min(error_top_left, error_bottom_left), "ok")
