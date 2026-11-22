"""Stick-detection robustness (FR-13.7): a difficulty ladder, measured.

ADR-033 proved one clean paused frame and listed what that leaves untested: translucent rings, sticks
that fade at rest, minimaps with tick marks, thumbs covering a third of the ring, video-encode blur,
and floating joysticks that have no ring until the first touch. Each of those is a renderer parameter
here, so the claim becomes a table instead of a caveat.

Per case the bench reports vision recall (rings proposed before any echo) and echo recall (regions a
poke confirms), plus false positives — a proposal matching neither a stick nor a decoy — and whether
a decoy survived to acceptance. A floating joystick case expects *zero* accepted regions and is marked
unsupported: there is no circle to find at rest, and the bench says so rather than scoring a guess.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field, replace
from statistics import median

import numpy as np

from ..perception.sticks import detect_sticks, stick_echo

CENTER_TOLERANCE = 0.06
RADIUS_TOLERANCE = 0.15


@dataclass(frozen=True)
class StickCase:
    name: str
    sticks: tuple[tuple[float, float, float], ...]
    decoys: tuple[tuple[float, float, float], ...] = ()
    width: int = 1080
    height: int = 1920
    level: float = 120.0
    thickness: float = 7.0
    alpha: float = 1.0
    ticks: int = 0
    occlusion: float = 0.0
    blur_passes: int = 0
    noise: float = 2.0
    note: str = ""
    unsupported: bool = False
    boundary: bool = False
    hud: bool = False

    @property
    def expects(self) -> int:
        return len(self.sticks)


def _blur(image: np.ndarray, passes: int) -> np.ndarray:
    result = image
    for _ in range(max(0, passes)):
        padded = np.pad(result, 1, mode="edge")
        rows = (padded[:-2] + 2.0 * padded[1:-1] + padded[2:]) / 4.0
        result = (rows[:, :-2] + 2.0 * rows[:, 1:-1] + rows[:, 2:]) / 4.0
    return result


def _paint_ring(image, background, case: StickCase, cx: float, cy: float, radius: float) -> None:
    reach = radius + case.thickness + 4.0 + (radius * 0.2 if case.ticks else 0.0)
    x0 = max(0, int(cx - reach))
    x1 = min(case.width, int(cx + reach))
    y0 = max(0, int(cy - reach))
    y1 = min(case.height, int(cy + reach))
    ys, xs = np.mgrid[y0:y1, x0:x1]
    distance = np.hypot(xs - cx, ys - cy)
    patch = image[y0:y1, x0:x1]
    local = background[y0:y1, x0:x1]
    paint = (1.0 - case.alpha) * local + case.alpha * case.level
    band = np.abs(distance - radius) <= case.thickness / 2.0
    patch[band] = paint[band]
    hub = distance <= radius * 0.30
    patch[hub] = (1.0 - case.alpha) * local[hub] + case.alpha * case.level * 0.7
    if case.ticks:
        angles = np.linspace(0.0, 2.0 * np.pi, case.ticks, endpoint=False)
        thickness = case.thickness * 0.6
        for angle in angles:
            ux, uy = np.cos(angle), np.sin(angle)
            along = (xs - cx) * ux + (ys - cy) * uy
            across = np.abs(-(xs - cx) * uy + (ys - cy) * ux)
            tick = (along >= radius * 1.06) & (along <= radius * 1.18) & (across <= thickness)
            patch[tick] = paint[tick] * 0.85


def render_case(case: StickCase) -> np.ndarray:
    """A paused frame with the case's visual properties baked in.

    The gradient frame is the synthetic control; `hud=True` composes the same rings over a real
    UI-corpus HUD screen — text, a bright button under the right ring, and two minimap rings that
    must survive as decoys rather than be accepted.
    """
    rng = np.random.default_rng(7)
    if case.hud:
        from .ui_corpus import build_screen

        hud, _screen = build_screen("hud", "medium")
        base = np.asarray(hud, dtype=np.float64)
        image = base + rng.normal(0.0, case.noise, base.shape)
        background = base
    else:
        base = 26.0 + 10.0 * np.linspace(0.0, 1.0, case.height)[:, None]
        background = np.repeat(base, case.width, axis=1)
        image = background + rng.normal(0.0, case.noise, (case.height, case.width))

    for cx, cy, radius in case.sticks + case.decoys:
        _paint_ring(image, background, case, cx, cy, radius)

    if case.occlusion > 0.0:
        for cx, cy, radius in case.sticks:
            ys, xs = np.mgrid[
                max(0, int(cy - radius)) : min(case.height, int(cy + radius)),
                max(0, int(cx - radius)) : min(case.width, int(cx + radius)),
            ]
            local_x = xs - cx
            local_y = ys - cy
            distance = np.hypot(local_x, local_y)
            angle = np.arctan2(local_y, local_x)
            span = np.pi * case.occlusion
            thumb = (distance <= radius * 1.15) & (np.abs(angle - np.pi / 2.0) <= span)
            patch = image[
                max(0, int(cy - radius)) : min(case.height, int(cy + radius)),
                max(0, int(cx - radius)) : min(case.width, int(cx + radius)),
            ]
            patch[thumb] = 44.0

    image = _blur(image, case.blur_passes)
    gray = np.clip(image, 0, 255).astype(np.uint8)
    if gray.ndim == 3:
        return gray
    return np.repeat(gray[:, :, None], 3, axis=2)


def _match(proposals, truth, center_tolerance=CENTER_TOLERANCE, radius_tolerance=RADIUS_TOLERANCE):
    used: set[int] = set()
    matches: list[tuple[int, float, float]] = []
    unmatched = []
    for proposal in proposals:
        best = None
        for index, (x, y, radius) in enumerate(truth):
            if index in used:
                continue
            offset = float(np.hypot(proposal.x - x, proposal.y - y))
            if offset <= center_tolerance * radius and abs(proposal.radius - radius) / radius <= radius_tolerance:
                if best is None or offset < best[1]:
                    best = (index, offset)
        if best is None:
            unmatched.append(proposal)
        else:
            used.add(best[0])
            matches.append((best[0], best[1], abs(proposal.radius - truth[best[0]][2])))
    missing = [index for index in range(len(truth)) if index not in used]
    return matches, unmatched, missing
@dataclass(frozen=True)
class CaseResult:
    name: str
    expects: int
    proposed: int
    vision_matched: int
    vision_missing: int
    vision_false_positives: int
    decoy_proposed: int
    accepted: int
    accepted_matched: int
    accepted_false_positives: int
    decoy_accepted: bool
    median_offset_px: float | None
    median_radius_error_px: float | None
    elapsed_ms: float
    passed: bool
    unsupported: bool = False
    boundary: bool = False
    note: str = ""

    def as_dict(self) -> dict:
        return {
            "name": self.name,
            "expects": self.expects,
            "proposed": self.proposed,
            "vision_matched": self.vision_matched,
            "vision_missing": self.vision_missing,
            "vision_false_positives": self.vision_false_positives,
            "decoy_proposed": self.decoy_proposed,
            "accepted": self.accepted,
            "accepted_matched": self.accepted_matched,
            "accepted_false_positives": self.accepted_false_positives,
            "decoy_accepted": self.decoy_accepted,
            "median_offset_px": None
            if self.median_offset_px is None
            else round(self.median_offset_px, 1),
            "median_radius_error_px": None
            if self.median_radius_error_px is None
            else round(self.median_radius_error_px, 1),
            "elapsed_ms": round(self.elapsed_ms, 1),
            "passed": self.passed,
            "unsupported": self.unsupported,
            "boundary": self.boundary,
            "note": self.note,
        }

    def render(self) -> str:
        if self.unsupported:
            status = "n/a "
        elif self.boundary:
            status = "INFO"
        else:
            status = "PASS" if self.passed else "FAIL"
        offset = "-" if self.median_offset_px is None else f"{self.median_offset_px:4.1f}px"
        radius = "-" if self.median_radius_error_px is None else f"{self.median_radius_error_px:4.1f}px"
        if self.decoy_accepted:
            decoy = "decoy ACCEPTED"
        elif self.decoy_proposed:
            decoy = "decoy rejected"
        else:
            decoy = "no decoy"
        return (
            f"{self.name:18s} {self.accepted_matched}/{self.expects} accepted | "
            f"vision {self.vision_matched}/{self.expects} | fp {self.accepted_false_positives} | "
            f"{decoy:14s} | {offset} | {radius} | {self.elapsed_ms:5.0f}ms  {status}"
        )


def _near(proposal, circles, radius_tolerance: float = 0.5) -> bool:
    for x, y, radius in circles:
        if (
            float(np.hypot(proposal.x - x, proposal.y - y)) <= radius_tolerance * radius
            and abs(proposal.radius - radius) / radius <= 0.35
        ):
            return True
    return False


def evaluate_case(case: StickCase) -> CaseResult:
    frame = render_case(case)
    started = time.perf_counter()
    vision = detect_sticks(frame)
    probed = detect_sticks(frame, probe=stick_echo(case.sticks))
    elapsed_ms = (time.perf_counter() - started) * 1000.0

    vision_matches, vision_unmatched, vision_missing = _match(vision.proposals, case.sticks)
    vision_false_positives = [p for p in vision_unmatched if not _near(p, case.decoys)]
    decoy_proposed = sum(1 for p in probed.proposals if _near(p, case.decoys))
    accepted = probed.confirm(probed.confident_indices())
    accepted_matches, accepted_unmatched, _ = _match(accepted.sticks(), case.sticks)
    accepted_false_positives = [p for p in accepted_unmatched if not _near(p, case.decoys)]
    decoy_accepted = any(_near(p, case.decoys) for p in accepted.sticks())

    if case.unsupported or case.boundary:
        # Informational rows: they describe where detection stops working, so they never fail the run.
        passed = True
    else:
        passed = (
            len(accepted_matches) == case.expects
            and len(accepted.sticks()) == case.expects
            and not accepted_false_positives
            and not decoy_accepted
        )

    offsets = [offset for _, offset, _ in accepted_matches]
    radius_errors = [error for _, _, error in accepted_matches]
    return CaseResult(
        name=case.name,
        expects=case.expects,
        proposed=len(probed.proposals),
        vision_matched=len(vision_matches),
        vision_missing=len(vision_missing),
        vision_false_positives=len(vision_false_positives),
        decoy_proposed=decoy_proposed,
        accepted=len(accepted.sticks()),
        accepted_matched=len(accepted_matches),
        accepted_false_positives=len(accepted_false_positives),
        decoy_accepted=decoy_accepted,
        median_offset_px=float(median(offsets)) if offsets else None,
        median_radius_error_px=float(median(radius_errors)) if radius_errors else None,
        elapsed_ms=elapsed_ms,
        passed=passed,
        unsupported=case.unsupported,
        boundary=case.boundary,
        note=case.note,
    )

def default_cases() -> tuple[StickCase, ...]:
    sticks = ((270.0, 1500.0, 190.0), (810.0, 1500.0, 190.0))
    minimap = ((880.0, 240.0, 90.0),)
    return (
        StickCase("clean", sticks, decoys=minimap, note="the ADR-033 frame"),
        StickCase(
            "hud_scene",
            sticks,
            decoys=((930.0, 200.0, 112.0), (930.0, 200.0, 58.0)),
            hud=True,
            note="UI-corpus HUD: counters, a bright button under the right ring, two minimap rings",
        ),
        StickCase("translucent", sticks, decoys=minimap, alpha=0.4, note="40 % opacity HUD skin"),
        StickCase("faded", sticks, level=72.0, note="stick at rest, low contrast"),
        StickCase(
            "ticked_minimap",
            sticks,
            decoys=((880.0, 240.0, 110.0),),
            ticks=12,
            note="compass ticks on the decoy only",
        ),
        StickCase(
            "thumb_occluded",
            sticks,
            occlusion=0.18,
            note="thumbs cover ~65 degrees of each ring",
        ),
        StickCase(
            "encode_blur",
            sticks,
            decoys=minimap,
            blur_passes=2,
            note="two box passes, as a video encoder would",
        ),
        StickCase(
            "two_decoys",
            sticks,
            decoys=((880.0, 240.0, 90.0), (120.0, 300.0, 80.0)),
            note="minimap and compass, neither should be accepted",
        ),
        StickCase(
            "faint_ring",
            sticks,
            level=46.0,
            boundary=True,
            note="contrast at the measured floor",
        ),
        StickCase(
            "low_alpha",
            sticks,
            alpha=0.22,
            boundary=True,
            note="22 % opacity skin",
        ),
        StickCase(
            "heavy_occlusion",
            sticks,
            occlusion=0.42,
            boundary=True,
            note="thumbs cover ~150 of 360 degrees",
        ),
        StickCase(
            "floating_joystick",
            (),
            note="no ring until the first touch; unsupported by geometry",
            unsupported=True,
        ),
    )


@dataclass(frozen=True)
class StickBench:
    results: tuple[CaseResult, ...] = field(default_factory=tuple)
    contrast: dict | None = None

    @property
    def supported(self) -> tuple[CaseResult, ...]:
        """Cases with a pass criterion: not unsupported by geometry, not informational."""
        return tuple(
            result for result in self.results if not result.unsupported and not result.boundary
        )

    @property
    def boundary(self) -> tuple[CaseResult, ...]:
        return tuple(result for result in self.results if result.boundary)

    @property
    def passed(self) -> bool:
        return all(result.passed for result in self.results)

    def vision_recall(self) -> float:
        expects = sum(result.expects for result in self.supported)
        found = sum(result.vision_matched for result in self.supported)
        return found / expects if expects else 1.0

    def echo_recall(self) -> float:
        expects = sum(result.expects for result in self.supported)
        found = sum(result.accepted_matched for result in self.supported)
        return found / expects if expects else 1.0

    def decoys_rejected(self) -> tuple[int, int]:
        proposed = sum(1 for result in self.results if result.decoy_proposed)
        rejected = sum(
            1 for result in self.results if result.decoy_proposed and not result.decoy_accepted
        )
        return rejected, proposed

    def false_positives(self) -> int:
        return sum(result.accepted_false_positives for result in self.results)

    def p95_ms(self) -> float:
        latencies = sorted(result.elapsed_ms for result in self.results)
        if not latencies:
            return 0.0
        index = max(0, min(len(latencies) - 1, int(round(0.95 * (len(latencies) - 1)))))
        return latencies[index]

    def as_dict(self) -> dict:
        rejected, proposed = self.decoys_rejected()
        return {
            "cases": [result.as_dict() for result in self.results],
            "contrast": self.contrast,
            "summary": {
                "cases": len(self.results),
                "supported": len(self.supported),
                "boundary": len(self.boundary),
                "unsupported": len(self.results) - len(self.supported) - len(self.boundary),
                "vision_recall": round(self.vision_recall(), 4),
                "echo_recall": round(self.echo_recall(), 4),
                "decoys_rejected": rejected,
                "decoys_proposed": proposed,
                "false_positives": self.false_positives(),
                "p95_ms": round(self.p95_ms(), 1),
                "passed": self.passed,
            },
        }

    def render(self) -> str:
        rejected, proposed = self.decoys_rejected()
        lines = [result.render() for result in self.results]
        if self.contrast and self.contrast.get("floor_level") is not None:
            lines.append(
                f"contrast floor: ring level {self.contrast['floor_level']:.0f} on a "
                f"~31 background (below it {self.contrast['verified_below']:.0f} fails)"
            )
        lines.append(
            f"vision {self.vision_recall() * 100:.0f}% | echo {self.echo_recall() * 100:.0f}% | "
            f"decoys {rejected}/{proposed} case(s) rejected | fp {self.false_positives()} | "
            f"p95 {self.p95_ms():.0f}ms | {len(self.results)} case(s), "
            f"{len(self.boundary)} boundary, "
            f"{len(self.results) - len(self.supported) - len(self.boundary)} unsupported"
        )
        lines.append(f"RESULT {'PASS' if self.passed else 'FAIL'}")
        return "\n".join(lines)


def contrast_floor(
    *,
    base: StickCase | None = None,
    low: float = 36.0,
    high: float = 120.0,
    tolerance: float = 2.0,
) -> dict:
    """Bisect the ring brightness at which both sticks stop being accepted.

    The answer is a property of the detector *and* the background, so it is reported with the
    background level it was measured against rather than as a universal threshold.
    """
    base = base or StickCase(
        "floor",
        sticks=((270.0, 1500.0, 190.0), (810.0, 1500.0, 190.0)),
        level=high,
    )

    def recall(level: float) -> float:
        result = evaluate_case(replace(base, level=level))
        return result.accepted_matched / result.expects if result.expects else 1.0

    samples = 0

    def measure(level: float) -> float:
        nonlocal samples
        samples += 1
        return recall(level)

    if measure(high) < 1.0:
        return {"floor_level": None, "verified_below": None, "samples": samples}
    if measure(low) >= 1.0:
        return {
            "floor_level": low,
            "verified_below": None,
            "background": 31.0,
            "samples": samples,
        }
    below, above = low, high
    while above - below > tolerance:
        middle = (below + above) / 2.0
        if measure(middle) >= 1.0:
            above = middle
        else:
            below = middle
    return {
        "floor_level": round(above, 1),
        "verified_below": round(below, 1),
        "background": 31.0,
        "samples": samples,
    }


def run_bench(cases=None, *, measure_floor: bool = True) -> StickBench:
    return StickBench(
        tuple(evaluate_case(case) for case in (cases or default_cases())),
        contrast=contrast_floor() if measure_floor else None,
    )

