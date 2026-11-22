"""Motion models and intercept solving."""
from __future__ import annotations

import math
from types import SimpleNamespace

import pytest

from testerd.motor.intercept import hit_probability, naive_solution, solve_intercept
from testerd.motor.motion import (
    ConstantVelocityModel,
    PeriodicModel,
    Sample,
    TrackHistory,
    fit_constant_velocity,
    fit_motion,
    fit_periodic,
)

DT = 1000.0 / 30.0


def line_samples(vx: float = 200.0, vy: float = 0.0, count: int = 20, x0: float = 100.0, y0: float = 300.0):
    return [Sample(i * DT, x0 + vx * i * DT / 1000.0, y0 + vy * i * DT / 1000.0) for i in range(count)]


def sine_samples(amplitude: float = 150.0, period_s: float = 2.0, count: int = 45, cx: float = 540.0, cy: float = 300.0):
    omega = 2.0 * math.pi / period_s
    return [Sample(i * DT, cx + amplitude * math.sin(omega * i * DT / 1000.0), cy) for i in range(count)]


# -- fitting ------------------------------------------------------------------------------

def test_constant_velocity_fit_recovers_velocity():
    model, rms = fit_constant_velocity(line_samples(vx=200.0, vy=-120.0))
    assert model.vx == pytest.approx(200.0, rel=1e-6)
    assert model.vy == pytest.approx(-120.0, rel=1e-6)
    assert rms < 1e-6


def test_periodic_fit_recovers_frequency_and_amplitude():
    model, rms = fit_periodic(sine_samples(amplitude=150.0, period_s=2.0))
    assert model is not None
    assert model.frequency_hz == pytest.approx(0.5, abs=0.01)
    amplitude = math.hypot(model.ax, model.bx)
    assert amplitude == pytest.approx(150.0, rel=0.02)
    assert rms < 1.0


def test_fit_motion_selects_periodic_for_oscillator():
    model, rms, kind = fit_motion(sine_samples())
    assert kind == "periodic"
    assert rms < 2.0


def test_fit_motion_selects_constant_velocity_for_straight_line():
    model, rms, kind = fit_motion(line_samples())
    assert kind == "constant_velocity"
    assert model.vx == pytest.approx(200.0, rel=0.01)


def test_fit_motion_falls_back_to_linear_when_history_is_short():
    model, rms, kind = fit_motion(line_samples(count=4))
    assert kind == "constant_velocity"


# -- intercept ----------------------------------------------------------------------------

def test_intercept_aims_where_the_target_will_be():
    model = ConstantVelocityModel(t0_ms=0.0, x0=100.0, y0=300.0, vx=250.0, vy=0.0)
    solution = solve_intercept(model, now_ms=1000.0, latency_ms=50.0, hit_radius_px=20.0,
                               screen_width=1080.0, screen_height=600.0)
    assert solution.feasible
    assert solution.reason == "lead"
    assert solution.t_exec_ms == pytest.approx(1000.0)
    assert solution.x == pytest.approx(100.0 + 250.0 * 1.05)
    assert solution.y == pytest.approx(300.0)


def test_intercept_waits_for_a_slow_phase_when_a_lead_shot_is_unreliable():
    # Peak speed is 300 * 2*pi*1.25 = 2356 px/s: a 12 ms timing error is ~28 px of miss.
    model = PeriodicModel(
        t0_ms=0.0, frequency_hz=1.25,
        cx=500.0, ax=0.0, bx=300.0,
        cy=300.0, ay=0.0, by=0.0,
    )
    solution = solve_intercept(model, now_ms=0.0, latency_ms=0.0, hit_radius_px=5.0,
                               screen_width=1080.0, screen_height=600.0)
    assert solution.feasible
    assert solution.reason == "wait_for_slow_phase"
    assert 175.0 <= solution.t_land_ms <= 205.0
    speed = math.hypot(*model.velocity_at(solution.t_land_ms))
    assert speed < 500.0


def test_intercept_reports_off_screen_prediction():
    model = ConstantVelocityModel(t0_ms=0.0, x0=-500.0, y0=300.0, vx=0.0, vy=0.0)
    solution = solve_intercept(model, now_ms=0.0, latency_ms=30.0, hit_radius_px=20.0,
                               screen_width=1080.0, screen_height=600.0)
    assert not solution.feasible
    assert solution.reason == "prediction_off_screen"


def test_hit_probability_is_monotonic_and_bounded():
    assert hit_probability(20.0, 0.0) == 1.0
    assert hit_probability(20.0, 1e-9) == 1.0
    assert hit_probability(20.0, 1e6) < 1e-6
    values = [hit_probability(20.0, sigma) for sigma in (1.0, 5.0, 10.0, 20.0)]
    assert values == sorted(values, reverse=True)
    assert hit_probability(0.0, 1.0) == 0.0


def test_a_slow_target_is_judged_more_reliable_than_a_fast_one():
    slow = solve_intercept(ConstantVelocityModel(0.0, 500.0, 300.0, 50.0, 0.0), 0.0, 40.0, 20.0, 1080.0, 600.0)
    fast = solve_intercept(ConstantVelocityModel(0.0, 100.0, 300.0, 900.0, 0.0), 0.0, 40.0, 20.0, 1080.0, 600.0)
    assert slow.hit_probability > fast.hit_probability


def test_naive_solution_aims_at_the_current_position():
    model = ConstantVelocityModel(t0_ms=0.0, x0=100.0, y0=300.0, vx=500.0, vy=0.0)
    solution = naive_solution(model, now_ms=1000.0, hit_radius_px=20.0, screen_width=1080.0, screen_height=600.0)
    assert solution.t_exec_ms == pytest.approx(1000.0)
    assert solution.x == pytest.approx(600.0)


# -- history ------------------------------------------------------------------------------

def test_track_history_ingests_confirmed_tracks_only():
    history = TrackHistory(max_age_ms=100.0)
    history.ingest([SimpleNamespace(id=1, x=10.0, y=20.0, confirmed=True)], 0.0)
    history.ingest([SimpleNamespace(id=2, x=0.0, y=0.0, confirmed=False)], 10.0)
    assert history.ids() == [1]
    history.ingest([SimpleNamespace(id=1, x=12.0, y=21.0, confirmed=True)], 50.0)
    assert len(history.samples(1)) == 2
    history.ingest([SimpleNamespace(id=1, x=13.0, y=22.0, confirmed=True)], 200.0)
    assert len(history.samples(1)) == 1
