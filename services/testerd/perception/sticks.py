"""Stick-region detection (FR-13.7): geometry proposes, echo disposes, a human confirms.

A paused frame is enough to find *circles*, but a minimap, a radial menu and a decorative ring are
also circles. The discriminator is not visual, it is behavioural: poke the candidate and see whether
the game moves. So detection is two stages —

1. **Vision** finds ring candidates with a gradient Hough transform (numpy only, no OpenCV): every
   strong edge votes along its gradient line, the accumulator peaks at circle centres, and each peak
   is scored by how much of its perimeter actually has an edge (angular coverage).
2. **Echo** probes each candidate and records the response. A stick that is real answers; a painted
   ring does not.

Neither stage is allowed to write input configuration on its own: `StickLayout.confirm(indices)` is a
separate, explicit step, because FR-13.7 says the user confirms on the paused frame.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np

from ..motor.schemes import DualStickConfig, StickConfig


@dataclass(frozen=True)
class CircleCandidate:
    x: float
    y: float
    radius: float
    support: float  # angular coverage of the perimeter, 0..1
    score: float


@dataclass(frozen=True)
class StickProposal:
    x: float
    y: float
    radius: float
    support: float
    confidence: float
    echo: float | None = None

    @property
    def echo_confirmed(self) -> bool:
        return self.echo is not None and self.echo > 0.0

    def to_stick_config(self, **kwargs) -> StickConfig:
        return StickConfig(center=(self.x, self.y), radius=self.radius, **kwargs)


@dataclass(frozen=True)
class StickLayout:
    """Proposals from a paused frame, plus the indices a human accepted."""

    proposals: tuple[StickProposal, ...]
    accepted: tuple[int, ...] = ()
    confirmed: bool = False

    def sticks(self) -> tuple[StickProposal, ...]:
        return tuple(self.proposals[index] for index in self.accepted)

    def ranked(self) -> tuple[StickProposal, ...]:
        """Echo-confirmed first, then by confidence — the order a reviewer should look at."""
        return tuple(sorted(self.proposals, key=lambda p: (p.echo_confirmed, p.confidence), reverse=True))

    def confirm(self, indices) -> "StickLayout":
        chosen = tuple(sorted({int(index) for index in indices}))
        for index in chosen:
            if index < 0 or index >= len(self.proposals):
                raise IndexError(f"proposal {index} outside 0..{len(self.proposals) - 1}")
        return replace(self, accepted=chosen, confirmed=True)

    def confident_indices(self) -> tuple[int, ...]:
        """Convenience for the scenario and CLI: every echo-confirmed proposal."""
        return tuple(index for index, p in enumerate(self.proposals) if p.echo_confirmed)

    def to_dual_stick(self, *, deadzone: float = 0.12, update_hz: float = 30.0) -> DualStickConfig:
        if not self.confirmed:
            raise ValueError("confirm the layout before turning it into input configuration")
        sticks = sorted(self.sticks(), key=lambda p: p.x)
        if len(sticks) < 2:
            raise ValueError("dual_stick needs two accepted regions")
        move, aim = sticks[0], sticks[-1]
        return DualStickConfig(
            move=StickConfig(center=(move.x, move.y), radius=move.radius, deadzone=deadzone),
            aim=StickConfig(center=(aim.x, aim.y), radius=aim.radius, deadzone=deadzone),
            update_hz=update_hz,
        )


def _gray(pixels) -> np.ndarray:
    array = getattr(pixels, "pixels", pixels)
    data = np.asarray(array, dtype=np.float32)
    if data.ndim == 3:
        data = data[..., :3].mean(axis=2)
    return data


def _downscale(gray: np.ndarray, factor: int) -> np.ndarray:
    if factor <= 1:
        return gray
    height = (gray.shape[0] // factor) * factor
    width = (gray.shape[1] // factor) * factor
    cropped = gray[:height, :width]
    return cropped.reshape(height // factor, factor, width // factor, factor).mean(axis=(1, 3))


def _blur3(gray: np.ndarray) -> np.ndarray:
    """Separable [1,2,1] blur: turns the staircase of a rasterised circle into a real gradient."""
    padded = np.pad(gray, 1, mode="edge")
    rows = (padded[:-2] + 2.0 * padded[1:-1] + padded[2:]) / 4.0
    return (rows[:, :-2] + 2.0 * rows[:, 1:-1] + rows[:, 2:]) / 4.0


def _accumulate(gray: np.ndarray, radii: np.ndarray, edge_percentile: float, edge_floor: float):
    gray = _blur3(gray)
    gy, gx = np.gradient(gray)
    magnitude = np.hypot(gx, gy)
    threshold = max(edge_floor, float(np.percentile(magnitude, edge_percentile)))
    ys, xs = np.nonzero(magnitude >= threshold)
    weights = magnitude[ys, xs]
    ux = gx[ys, xs] / weights
    uy = gy[ys, xs] / weights

    accumulator = np.zeros_like(gray, dtype=np.float32)
    height, width = gray.shape
    for radius in radii:
        for sign in (-1.0, 1.0):
            cx = np.rint(xs + sign * ux * radius).astype(np.int32)
            cy = np.rint(ys + sign * uy * radius).astype(np.int32)
            inside = (cx >= 0) & (cx < width) & (cy >= 0) & (cy < height)
            np.add.at(accumulator, (cy[inside], cx[inside]), weights[inside])
    return accumulator, gx, gy, magnitude, xs, ys, ux, uy, weights
def _box_blur(accumulator: np.ndarray, radius: int = 2) -> np.ndarray:
    if radius <= 0:
        return accumulator
    padded = np.pad(accumulator, radius, mode="constant")
    window = 2 * radius + 1
    cumulative = np.pad(padded.cumsum(axis=0).cumsum(axis=1), ((1, 0), (1, 0)))
    height, width = accumulator.shape
    total = (
        cumulative[window : window + height, window : window + width]
        - cumulative[:height, window : window + width]
        - cumulative[window : window + height, :width]
        + cumulative[:height, :width]
    )
    return total / float(window * window)


def _weighted_median(values: np.ndarray, weights: np.ndarray) -> float:
    order = np.argsort(values)
    ordered = values[order]
    cumulative = np.cumsum(weights[order])
    return float(ordered[np.searchsorted(cumulative, cumulative[-1] / 2.0)])


def _score_peak(
    cx: float,
    cy: float,
    gx: np.ndarray,
    gy: np.ndarray,
    xs: np.ndarray,
    ys: np.ndarray,
    weights: np.ndarray,
    radius_lo: float,
    radius_hi: float,
) -> tuple[float, float] | None:
    """Radius and angular support for one candidate centre."""
    px = xs - cx
    py = ys - cy
    distance = np.hypot(px, py)
    band = (distance >= radius_lo) & (distance <= radius_hi)
    if not band.any():
        return None
    px, py, distance = px[band], py[band], distance[band]
    weights = weights[band]
    gx_band = gx[ys[band], xs[band]]
    gy_band = gy[ys[band], xs[band]]
    # An edge on the ring points at (or away from) the centre: its gradient line passes through it.
    # The tolerance scales with radius, because an 8-bit gradient is quantized to ~2 degrees and a
    # 2 degree error at 190 px is already 6 px sideways.
    alignment = np.abs(gx_band * py - gy_band * px) / np.maximum(np.hypot(gx_band, gy_band), 1e-6)
    aligned = alignment <= np.maximum(2.5, 0.10 * distance)
    if aligned.sum() < 12:
        return None
    distance, weights = distance[aligned], weights[aligned]
    radius = _weighted_median(distance, weights)
    on_ring = np.abs(distance - radius) <= max(2.0, radius * 0.08)
    if on_ring.sum() < 8:
        return None
    angles = np.arctan2(py[aligned][on_ring], px[aligned][on_ring])
    bins = np.unique(((angles + np.pi) / (2 * np.pi) * 36).astype(np.int32).clip(0, 35))
    return radius, len(bins) / 36.0


def find_circles(
    pixels,
    *,
    min_radius: float = 36.0,
    max_radius: float = 200.0,
    working_width: int = 540,
    max_candidates: int = 4,
    min_support: float = 0.5,
    edge_percentile: float = 97.0,
    edge_floor: float = 12.0,
) -> tuple[CircleCandidate, ...]:
    """Gradient-Hough ring detection on one frame, coordinates in full resolution."""
    gray = _gray(pixels)
    width = gray.shape[1]
    factor = max(1, int(round(width / float(working_width))))
    small = _downscale(gray, factor)
    rmin = max(3.0, min_radius / factor)
    rmax = max(rmin + 2.0, max_radius / factor)

    radii = np.arange(rmin * 0.85, rmax * 1.1, max(1.0, (rmax - rmin) / 28.0))
    accumulator, gx, gy, _, xs, ys, _, _, weights = _accumulate(
        small, radii, edge_percentile, edge_floor
    )
    smooth = _box_blur(accumulator, radius=2)

    flat = smooth.ravel()
    order = np.argsort(flat)[::-1]
    # The shortlist is fixed, not `max_candidates * k`: a big stick can own dozens of near-duplicate
    # peaks, and a hard cap would starve the third ring of a three-stick frame.
    min_distance = max(4.0, rmin * 1.2)
    peaks: list[tuple[float, float, float]] = []
    for index in order[:256]:
        cy, cx = divmod(int(index), smooth.shape[1])
        if flat[index] <= 0:
            break
        if all((cx - px) ** 2 + (cy - py) ** 2 >= min_distance**2 for px, py, _ in peaks):
            peaks.append((float(cx), float(cy), float(flat[index])))
        if len(peaks) >= 32:
            break

    candidates: list[CircleCandidate] = []
    for cx, cy, peak in peaks:
        scored = _score_peak(cx, cy, gx, gy, xs, ys, weights, rmin * 0.75, rmax * 1.2)
        if scored is None:
            continue
        radius, support = scored
        if radius < rmin * 0.8 or radius > rmax * 1.2 or support < min_support:
            continue
        candidates.append(
            CircleCandidate(
                x=round(cx * factor + (factor - 1) / 2.0, 1),
                y=round(cy * factor + (factor - 1) / 2.0, 1),
                radius=round(radius * factor, 1),
                support=round(support, 3),
                score=round(peak, 1),
            )
        )
        if len(candidates) >= max_candidates:
            break

    return tuple(sorted(candidates, key=lambda c: c.support, reverse=True))


def detect_sticks(
    pixels,
    *,
    probe=None,
    min_radius: float = 36.0,
    max_radius: float = 200.0,
    max_candidates: int = 4,
    min_support: float = 0.5,
    echo_scale: float = 0.5,
) -> StickLayout:
    """Circles → proposals. With `probe`, each candidate is poked and its echo recorded."""
    proposals = []
    for candidate in find_circles(
        pixels,
        min_radius=min_radius,
        max_radius=max_radius,
        max_candidates=max_candidates,
        min_support=min_support,
    ):
        echo = (
            None
            if probe is None
            else round(float(probe(candidate.x, candidate.y, candidate.radius)), 4)
        )
        confidence = (
            candidate.support
            if echo is None
            else 0.6 * candidate.support + 0.4 * min(1.0, echo / echo_scale)
        )
        proposals.append(
            StickProposal(
                x=candidate.x,
                y=candidate.y,
                radius=candidate.radius,
                support=candidate.support,
                confidence=round(confidence, 3),
                echo=echo,
            )
        )
    return StickLayout(tuple(proposals))

def render_stick_frame(
    width: int = 1080,
    height: int = 1920,
    sticks=((270.0, 1500.0, 190.0), (810.0, 1500.0, 190.0)),
    decoys=((880.0, 240.0, 90.0),),
    *,
    noise: float = 2.0,
    seed: int = 7,
) -> np.ndarray:
    """A paused game frame with thumbsticks and (optionally) decorative rings that do not echo."""
    rng = np.random.default_rng(seed)
    base = 26.0 + 10.0 * np.linspace(0.0, 1.0, height)[:, None]
    image = np.repeat(base, width, axis=1) + rng.normal(0.0, noise, (height, width))

    def paint(cx: float, cy: float, radius: float, thickness: float, level: float) -> None:
        x0 = max(0, int(cx - radius - thickness - 2))
        x1 = min(width, int(cx + radius + thickness + 3))
        y0 = max(0, int(cy - radius - thickness - 2))
        y1 = min(height, int(cy + radius + thickness + 3))
        ys, xs = np.mgrid[y0:y1, x0:x1]
        distance = np.hypot(xs - cx, ys - cy)
        patch = image[y0:y1, x0:x1]
        patch[np.abs(distance - radius) <= thickness / 2.0] = level
        patch[distance <= radius * 0.30] = level * 0.7

    for cx, cy, radius in sticks:
        paint(cx, cy, radius, 7.0, 120.0)
    # Decoys are painted exactly like sticks on purpose: vision cannot tell them apart, only echo can.
    for cx, cy, radius in decoys:
        paint(cx, cy, radius, 7.0, 120.0)

    gray = np.clip(image, 0, 255).astype(np.uint8)
    return np.repeat(gray[:, :, None], 3, axis=2)


def stick_echo(
    sticks,
    *,
    deadzone: float = 0.15,
    gamma: float = 1.25,
    probe_offset: float = 0.6,
):
    """Ground-truth echo for a simulated game: only real sticks answer a poke."""
    import math

    def probe(x: float, y: float, radius: float) -> float:
        px = x + probe_offset * radius
        best = 0.0
        for sx, sy, sr in sticks:
            deflection = math.hypot(px - sx, y - sy) / sr
            if deadzone < deflection <= 1.0:
                best = max(best, ((deflection - deadzone) / (1.0 - deadzone)) ** gamma)
        return min(1.0, best)

    return probe


def evaluate_layout(layout: StickLayout, truth, *, center_tolerance: float = 0.05) -> dict:
    """Match accepted sticks to ground truth; used by `sim-sticks` for its acceptance.

    Tolerance is a fraction of the true radius: a centre within 5 % of the radius is a usable stick.
    """
    matched = []
    used: set[int] = set()
    for proposal in layout.sticks():
        for index, (sx, sy, sr) in enumerate(truth):
            if index in used:
                continue
            offset = ((proposal.x - sx) ** 2 + (proposal.y - sy) ** 2) ** 0.5
            if offset <= center_tolerance * sr and abs(proposal.radius - sr) / sr <= 0.15:
                used.add(index)
                matched.append((index, round(offset, 1), round(proposal.radius - sr, 1)))
                break
    return {
        "matched": len(matched),
        "missing": [index for index in range(len(truth)) if index not in used],
        "matches": matched,
        "accepted": len(layout.sticks()),
        "proposed": len(layout.proposals),
    }

