"""Reflex acceptance: the SM-1 criterion — hit a moving target at 30 fps.

The simulation is the whole chain, unmocked: tracker, motion fit, intercept solver, scheduler,
touch injector. Only the screen and the clock are synthetic.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from testerd.device.input import TouchInjector
from testerd.motor.reflex import ReflexController
from testerd.motor.scheduler import GestureScheduler
from testerd.motor.simulation import (
    LINEAR_SCREEN,
    SimulationConfig,
    default_linear,
    default_sinusoid,
    run_simulation,
)


@pytest.fixture(scope="module")
def sinusoid_result():
    return run_simulation(default_sinusoid(), SimulationConfig())


@pytest.fixture(scope="module")
def linear_result():
    return run_simulation(
        default_linear(LINEAR_SCREEN),
        SimulationConfig(screen=LINEAR_SCREEN),
    )


@pytest.fixture(scope="module")
def naive_sinusoid_result():
    return run_simulation(default_sinusoid(), SimulationConfig(compensate=False))


def test_sinusoid_target_meets_the_90_percent_criterion(sinusoid_result):
    assert sinusoid_result.tap_count >= 20
    assert sinusoid_result.hit_rate >= 0.9
    assert sinusoid_result.mean_error_px < 6.0
    assert sinusoid_result.p90_error_px < 10.0


def test_oscillating_target_is_fitted_as_periodic(sinusoid_result):
    models = sinusoid_result.controller_stats["model_counts"]
    assert models.get("periodic", 0) >= 40


def test_linear_target_meets_the_90_percent_criterion(linear_result):
    assert linear_result.tap_count >= 20
    assert linear_result.hit_rate >= 0.95
    assert linear_result.mean_error_px < 5.0


def test_latency_compensation_beats_aiming_at_the_current_position(sinusoid_result, naive_sinusoid_result):
    assert naive_sinusoid_result.hit_rate < sinusoid_result.hit_rate
    assert naive_sinusoid_result.mean_error_px > 3.0 * sinusoid_result.mean_error_px


def test_compensation_holds_at_ninety_milliseconds_of_latency():
    result = run_simulation(default_sinusoid(), SimulationConfig(latency_ms=90.0))
    assert result.hit_rate >= 0.9


def test_tracker_lag_is_negligible_so_it_need_not_be_compensated(sinusoid_result, linear_result):
    # This is the assumption behind `filter_lag_ms=0`; if the tracker changes, this fails first.
    assert sinusoid_result.tracker_lag_px < 4.0
    assert linear_result.tracker_lag_px < 4.0


def test_every_scheduled_tap_was_executed(sinusoid_result):
    assert sinusoid_result.decisions == sinusoid_result.tap_count
    assert sinusoid_result.scheduler_stats["executed"] == sinusoid_result.tap_count
    assert sinusoid_result.scheduler_stats["missed"] == 0
    assert sinusoid_result.scheduler_stats["failed"] == 0


def test_results_are_reproducible():
    first = run_simulation(default_sinusoid(), SimulationConfig(duration_s=4.0))
    second = run_simulation(default_sinusoid(), SimulationConfig(duration_s=4.0))
    assert [tap.t_exec_ms for tap in first.taps] == [tap.t_exec_ms for tap in second.taps]
    assert first.hit_rate == second.hit_rate


def test_controller_cools_down_between_shots():
    injector = TouchInjector(object(), max_apm=100_000, sleep=lambda _seconds: None)
    scheduler = GestureScheduler(injector)
    controller = ReflexController(
        scheduler,
        latency_ms=45.0,
        hit_radius_px=20.0,
        screen_size=(1080.0, 600.0),
        min_interval_ms=160.0,
    )

    decisions = []
    for frame in range(7):
        now_ms = frame * 1000.0 / 30.0
        track = SimpleNamespace(
            id=1,
            x=100.0 + 10.0 * frame,
            y=300.0,
            vx=300.0,
            vy=0.0,
            speed=300.0,
            radius=8.0,
            confirmed=True,
        )
        decisions.append(controller.update(now_ms, [track]))

    assert sum(1 for decision in decisions if decision is not None) == 1
    assert controller.stats.cooldown == 1


def test_controller_ignores_a_stationary_target():
    injector = TouchInjector(object(), max_apm=100_000, sleep=lambda _seconds: None)
    scheduler = GestureScheduler(injector)
    controller = ReflexController(scheduler, screen_size=(1080.0, 600.0))

    for frame in range(10):
        now_ms = frame * 1000.0 / 30.0
        track = SimpleNamespace(
            id=1, x=500.0, y=300.0, vx=0.0, vy=0.0, speed=0.0, radius=8.0, confirmed=True
        )
        assert controller.update(now_ms, [track]) is None

    assert controller.stats.no_target >= 1
