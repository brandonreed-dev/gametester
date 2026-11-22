"""Reaction-time and movement-time distributions (FR-7.2, FR-7.3).

Reaction time is log-normal around a declared median (human latencies are right-skewed), grows with the
number of choices by Hick's law, and drifts with fatigue across a session. Movement time follows Fitts's
law: `a + b · log2(1 + D/W)`.

The tests assert the *measured* median against the declared one within ±15 %, which is FR-7.2's
acceptance — a distribution that looks plausible but lands 30 % off is a bug, not a personality.
"""
from __future__ import annotations

import math
import random


def reaction_ms(
    persona, rng: random.Random, *, choices: int = 1, elapsed_s: float = 0.0
) -> float:
    """One reaction time, in milliseconds."""
    if persona.reaction_median_ms <= 0:
        base = 0.0
    elif persona.reaction_sigma <= 0:
        base = persona.reaction_median_ms
    else:
        base = rng.lognormvariate(math.log(persona.reaction_median_ms), persona.reaction_sigma)
    hick = persona.hick_ms_per_bit * math.log2(max(1, int(choices)))
    fatigue = 1.0 + persona.fatigue_per_minute * max(0.0, elapsed_s) / 60.0
    return max(0.0, (base + hick) * fatigue)


def movement_ms(persona, rng: random.Random, *, distance_px: float, width_px: float) -> float:
    """Fitts's law with multiplicative jitter (log-normal, like reaction time)."""
    bits = math.log2(1.0 + max(1.0, distance_px) / max(1.0, width_px))
    base = persona.fitts_a_ms + persona.fitts_b_ms * bits
    if persona.hold_sigma > 0 and base > 0:
        base *= rng.lognormvariate(0.0, persona.hold_sigma)
    return max(0.0, base)


def hold_ms(persona, rng: random.Random) -> float:
    if persona.hold_median_ms <= 0:
        return 0.0
    if persona.hold_sigma <= 0:
        return persona.hold_median_ms
    return rng.lognormvariate(math.log(persona.hold_median_ms), persona.hold_sigma)


def pause_ms(persona, rng: random.Random) -> float:
    """A reading pause after a scene transition (FR-7.4)."""
    if persona.pause_after_transition_ms <= 0:
        return 0.0
    if persona.pause_sigma <= 0:
        return persona.pause_after_transition_ms
    return rng.lognormvariate(
        math.log(persona.pause_after_transition_ms), persona.pause_sigma
    )


def idle_ms(persona, rng: random.Random) -> float:
    if persona.idle_median_ms <= 0:
        return 0.0
    return rng.lognormvariate(math.log(persona.idle_median_ms), 0.6)
