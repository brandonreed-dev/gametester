"""Persona scenario: declare, sample, measure, calibrate, guard (FR-7.2, FR-7.6, FR-7.7).

The scenario exists to make the acceptance criteria executable. It generates taps from a declared
persona, measures what came out, fits a persona back from the taps, and drives the guardrails with an
adversarial cadence. If the realized sigma is 30 % off the declared one, or the calibration round-trip
misses by more than 10 %, the scenario fails — the same numbers the spec asks for.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass

from .calibrate import fit_persona
from .guardrails import Guardrails
from .model import Persona
from .path import humanize_tap
from .session import simulate_session
from .timing import reaction_ms

WIDTH, HEIGHT = 1080, 1920


class _RecordingInjector:
    """Counts what a scheme did, without a device."""

    def __init__(self) -> None:
        self.presses = 0
        self.moves = 0
        self.releases = 0
        self.fingers: list[int] = []

    def press(self, x, y, pointer_id=None):
        self.presses += 1

    def move(self, pointer_id, x, y):
        self.moves += 1

    def release(self, pointer_id):
        self.releases += 1

    def tap(self, x, y, hold_ms=60.0, pointer_id=None):
        self.fingers.append(int(pointer_id or 0))

    def release_all(self):
        return None


def scheme_report(persona: Persona, rng) -> dict:
    """Exercise the three P4 schemes once each and describe what they did."""
    from ..motor.schemes import DragMergeScheme, RhythmScheme, TiltSteerScheme

    injector = _RecordingInjector()
    DragMergeScheme(injector, steps=12).drag(
        (100.0, 600.0), (700.0, 300.0), persona=persona, rng=rng
    )
    drag = {"presses": injector.presses, "moves": injector.moves, "releases": injector.releases}

    rhythm_injector = _RecordingInjector()
    played = RhythmScheme(rhythm_injector).hits(
        [(1000.0, 0), (1000.0, 2), (1200.0, 1)], rng=rng
    )
    rhythm = {
        "notes": len(played),
        "fingers": sorted({finger for _, _, finger in played}),
        # A collision is two notes at the same planned time on the same finger.
        "collisions": len({(planned, finger) for _, planned, finger in played}) != len(played),
    }

    tilt_scheme = TiltSteerScheme(lambda value: None, persona=persona, rng=rng)
    angles = tilt_scheme.steer([1.0] * 20 + [-1.0] * 20)
    steps = [abs(angles[index] - angles[index - 1]) for index in range(1, len(angles))]
    tilt = {
        "max_step_deg": round(max(steps), 2),
        "max_angle_deg": round(max(abs(value) for value in angles), 2),
        "smoothed": max(steps) < 30.0,
    }
    return {"drag_merge": drag, "rhythm_multitouch": rhythm, "tilt_steer": tilt}



@dataclass(frozen=True)
class PersonaScenario:
    persona: Persona
    taps: int
    declared_sigma_px: float
    realized_sigma_px: float
    declared_reaction_ms: float
    measured_reaction_ms: float
    calibration_sigma_px: float
    calibration_samples: int
    guardrails: dict
    session: dict
    schemes: dict = None  # filled by run_persona_scenario; None keeps the dataclass test-friendly

    @property
    def sigma_error(self) -> float:
        if self.declared_sigma_px <= 0:
            return 0.0
        return abs(self.realized_sigma_px - self.declared_sigma_px) / self.declared_sigma_px

    @property
    def reaction_error(self) -> float:
        if self.declared_reaction_ms <= 0:
            return 0.0
        return abs(self.measured_reaction_ms - self.declared_reaction_ms) / self.declared_reaction_ms

    @property
    def calibration_error(self) -> float:
        if self.declared_sigma_px <= 0:
            return 0.0
        return abs(self.calibration_sigma_px - self.declared_sigma_px) / self.declared_sigma_px

    def as_dict(self) -> dict:
        return {
            "persona": self.persona.as_dict(),
            "taps": self.taps,
            "sigma": {
                "declared": round(self.declared_sigma_px, 3),
                "realized": round(self.realized_sigma_px, 3),
                "error": round(self.sigma_error, 4),
            },
            "reaction": {
                "declared_ms": round(self.declared_reaction_ms, 1),
                "measured_ms": round(self.measured_reaction_ms, 1),
                "error": round(self.reaction_error, 4),
            },
            "calibration": {
                "sigma_px": round(self.calibration_sigma_px, 3),
                "samples": self.calibration_samples,
                "error": round(self.calibration_error, 4),
            },
            "guardrails": self.guardrails,
            "session": self.session,
            "schemes": self.schemes or {},
        }

    def summary(self) -> str:
        return "\n".join(
            [
                f"persona {self.persona.name} · {self.taps} taps · {WIDTH}x{HEIGHT}",
                f"  tap sigma    {self.declared_sigma_px:5.2f} declared · "
                f"{self.realized_sigma_px:5.2f} realized ({self.sigma_error * 100:4.1f}% off)",
                f"  reaction     {self.declared_reaction_ms:5.1f} ms declared · "
                f"{self.measured_reaction_ms:5.1f} ms measured ({self.reaction_error * 100:4.1f}% off)",
                f"  calibration  {self.calibration_sigma_px:5.2f} px fitted from "
                f"{self.calibration_samples} taps ({self.calibration_error * 100:4.1f}% off)",
                f"  guardrails   {self.guardrails['accepted']} accepted · "
                f"{sum(self.guardrails['refused'].values())} refused "
                f"{self.guardrails['refused']} · peak {self.guardrails['max_apm_observed']:.0f} APM "
                f"<= cap {self.guardrails['apm_cap']:.0f}",
                f"  session      {self.session['steps']} steps · "
                f"idle {self.session['idle_rate'] * 100:.1f}% · "
                f"retry {self.session['retry_rate'] * 100:.1f}% · "
                f"quit early {self.session['quit_early']}",
            ]
            + (
                [
                    f"  schemes      drag {self.schemes['drag_merge']['moves']} moves · "
                    f"rhythm {len(self.schemes['rhythm_multitouch']['fingers'])} finger(s) · "
                    f"tilt max step {self.schemes['tilt_steer']['max_step_deg']} deg",
                ]
                if self.schemes
                else []
            )
        )


def run_persona_scenario(
    *, seed: int = 7, taps: int = 600, reactions: int = 2000
) -> PersonaScenario:
    persona = Persona()
    rng = random.Random(seed)

    targets = [
        (rng.uniform(100, WIDTH - 100), rng.uniform(100, HEIGHT - 100)) for _ in range(taps)
    ]
    touches = [humanize_tap(target, persona, rng, width=WIDTH, height=HEIGHT) for target in targets]

    squared = []
    for target, touch in zip(targets, touches):
        dx = touch.down[0] - target[0]
        dy = touch.down[1] - target[1]
        squared.append((dx * dx + dy * dy) / 2.0)
    realized = math.sqrt(sum(squared) / len(squared))

    samples = sorted(reaction_ms(persona, rng) for _ in range(reactions))
    measured_median = samples[len(samples) // 2]

    calibration = fit_persona(
        [(target, touch.down) for target, touch in zip(targets, touches)],
        intervals_ms=[reaction_ms(persona, rng) for _ in range(taps)],
    )

    guardrails = Guardrails(persona)
    for index in range(300):  # 100 ms cadence: above the interval floor, above the APM ceiling
        guardrails.admit(index * 100.0)

    session = simulate_session(persona, rng, steps=120, failure_rate=0.12)
    schemes = scheme_report(persona, rng)

    return PersonaScenario(
        persona=persona,
        taps=taps,
        declared_sigma_px=persona.tap_sigma_px,
        realized_sigma_px=realized,
        declared_reaction_ms=persona.reaction_median_ms,
        measured_reaction_ms=measured_median,
        calibration_sigma_px=calibration.residual_rms_px,
        calibration_samples=calibration.samples,
        guardrails=guardrails.as_dict(),
        session=session.as_dict(),
        schemes=schemes,
    )


def expectations_met(scenario: PersonaScenario) -> bool:
    """FR-7.2 (reaction ±15 %), FR-7.6 (calibration ±10 %), FR-7.7 (cap never exceeded)."""
    guardrails = scenario.guardrails
    schemes = scenario.schemes or {}
    drag = schemes.get("drag_merge", {})
    rhythm = schemes.get("rhythm_multitouch", {})
    tilt = schemes.get("tilt_steer", {})
    return (
        scenario.sigma_error <= 0.10
        and scenario.reaction_error <= 0.15
        and scenario.calibration_error <= 0.10
        and guardrails["max_apm_observed"] <= guardrails["apm_cap"]
        and guardrails["refused"].get("apm_cap", 0) > 0
        and guardrails["refused"].get("min_interval", 0) == 0
        and drag.get("presses", 0) == drag.get("releases", -1) == 1
        and drag.get("moves", 0) >= 8
        and rhythm.get("collisions") is False
        and tilt.get("smoothed") is True
    )
