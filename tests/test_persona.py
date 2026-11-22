"""Persona: distributions, paths, guardrails, calibration (FR-7.1 .. FR-7.7)."""
from __future__ import annotations

import random

import pytest

from testerd.persona.calibrate import CalibrationError, fit_persona
from testerd.persona.guardrails import Guardrails
from testerd.persona.model import Persona, PersonaError
from testerd.persona.path import humanize_swipe, humanize_tap
from testerd.persona.scenario import expectations_met, run_persona_scenario
from testerd.persona.session import simulate_session
from testerd.persona.timing import movement_ms, reaction_ms


def test_a_persona_round_trips_from_a_mapping():
    persona = Persona.from_dict({"name": "careful", "tap_sigma_px": 3.0})
    assert persona.name == "careful" and persona.tap_sigma_px == 3.0
    assert persona.reaction_median_ms == Persona().reaction_median_ms


def test_impossible_personas_are_rejected():
    with pytest.raises(PersonaError, match="reaction_median_ms"):
        Persona.from_dict({"reaction_median_ms": -5})
    with pytest.raises(PersonaError, match="tap_sigma_px"):
        Persona.from_dict({"tap_sigma_px": "lots"})
    with pytest.raises(PersonaError):
        Persona.from_dict({"apm_cap": 0})


def test_optimal_is_the_same_shape_without_noise():
    persona = Persona.optimal()
    assert persona.tap_sigma_px == 0.0
    assert persona.reaction_median_ms == 0.0
    assert persona.idle_probability == 0.0
    assert persona.apm_cap > Persona().apm_cap


def test_reaction_median_lands_within_fifteen_percent():
    persona = Persona()
    rng = random.Random(3)
    samples = sorted(reaction_ms(persona, rng) for _ in range(4000))
    median = samples[len(samples) // 2]

    assert abs(median - persona.reaction_median_ms) / persona.reaction_median_ms <= 0.15


def test_more_choices_and_fatigue_take_longer():
    persona = Persona()
    one = reaction_ms(persona, random.Random(5), choices=1)

    assert reaction_ms(persona, random.Random(5), choices=8) > one
    assert reaction_ms(persona, random.Random(5), elapsed_s=3600) > one


def test_fitts_law_scales_movement_time():
    persona = Persona()
    rng = random.Random(11)
    near = movement_ms(persona, rng, distance_px=50, width_px=48)
    far = movement_ms(persona, rng, distance_px=800, width_px=48)

    assert far > near
    assert movement_ms(Persona.optimal(), rng, distance_px=800, width_px=48) == 0.0


def test_tap_jitter_matches_the_declared_sigma_and_stays_on_screen():
    persona = Persona()
    rng = random.Random(13)
    squared = []
    for _ in range(1200):
        target = (rng.uniform(200, 800), rng.uniform(200, 800))
        touch = humanize_tap(target, persona, rng, width=1080, height=1920)
        assert 0 <= touch.down[0] <= 1079 and 0 <= touch.down[1] <= 1919
        squared.append(((touch.down[0] - target[0]) ** 2 + (touch.down[1] - target[1]) ** 2) / 2)

    sigma = (sum(squared) / len(squared)) ** 0.5
    assert abs(sigma - persona.tap_sigma_px) / persona.tap_sigma_px <= 0.10

    corner = humanize_tap((0.0, 0.0), persona, rng, width=1080, height=1920)
    assert corner.down[0] >= 0 and corner.down[1] >= 0


def test_a_swipe_is_a_bounded_bezier():
    persona = Persona()
    touch = humanize_swipe((100, 900), (900, 900), persona, random.Random(17), width=1080, height=1920)

    assert touch.kind == "swipe"
    assert len(touch.moves) == 8
    assert touch.duration_ms > 0
    assert all(0 <= sample.x <= 1079 and 0 <= sample.y <= 1919 for sample in touch.moves)


def test_guardrails_enforce_interval_and_ceiling():
    persona = Persona()
    rails = Guardrails(persona)

    accepted, _ = rails.admit(0.0)
    refused, reason = rails.admit(10.0)
    assert accepted and not refused and reason == "min_interval"

    for index in range(1, 400):
        rails.admit(index * 100.0)

    assert rails.max_apm_observed <= persona.apm_cap
    assert rails.refused["apm_cap"] > 0


def test_calibration_refuses_a_tiny_sample_and_recovers_sigma():
    with pytest.raises(CalibrationError):
        fit_persona([((0, 0), (0, 0))] * 5)

    rng = random.Random(19)
    persona = Persona(tap_sigma_px=9.0)
    taps = []
    for _ in range(600):
        target = (rng.uniform(100, 900), rng.uniform(100, 900))
        touch = humanize_tap(target, persona, rng, width=1080, height=1920)
        taps.append((target, touch.down))

    calibration = fit_persona(taps, intervals_ms=[400.0] * 600)

    assert abs(calibration.residual_rms_px - 9.0) / 9.0 <= 0.10
    assert calibration.interval_median_ms == 400.0
    assert calibration.persona.reaction_median_ms == 400.0


def test_a_session_idles_at_roughly_the_declared_rate():
    persona = Persona(idle_probability=0.2, retry_probability=0.0)
    stats = simulate_session(persona, random.Random(23), steps=2000, failure_rate=0.0)

    assert 0.16 <= stats.idle_rate <= 0.24


def test_rage_quit_stops_the_session():
    persona = Persona(rage_quit_failures=3, retry_probability=0.0)
    stats = simulate_session(persona, random.Random(29), steps=200, failure_rate=1.0)

    assert stats.quit_early is True
    assert stats.failures == 3


def test_the_scenario_meets_its_expectations_and_the_cli_agrees():
    scenario = run_persona_scenario(seed=7, taps=400)

    assert expectations_met(scenario)
    assert scenario.calibration_samples == 400

    from testerd.cli import main

    assert main(["sim-persona"]) == 0
