"""Scheme calibration (FR-13.6): deadzone, response curve, minimum hold."""
from __future__ import annotations

import pytest

from testerd.motor.calibration import StickCalibrator, simulated_stick_probe
from testerd.motor.schemes import StickConfig

TOLERANCE = 0.10


def assert_close(fitted, truth, tolerance=TOLERANCE):
    assert fitted is not None
    assert abs(fitted - truth) <= tolerance * max(abs(truth), 1e-6), (fitted, truth)


@pytest.mark.parametrize(
    "deadzone,gamma,min_hold",
    [
        (0.18, 1.6, 45.0),
        (0.10, 1.0, 30.0),
        (0.30, 2.2, 80.0),
        (0.12, 1.0, 120.0),
    ],
)
def test_calibration_recovers_ground_truth(deadzone, gamma, min_hold):
    result = StickCalibrator(
        simulated_stick_probe(deadzone, gamma, min_hold)
    ).calibrate()

    assert result.ok, result.reason
    assert_close(result.deadzone, deadzone)
    assert_close(result.response_gamma, gamma)
    assert_close(result.min_hold_ms, min_hold)
    assert result.curve_r2 >= 0.99
    assert result.elapsed_ms <= 10_000.0


@pytest.mark.parametrize("noise,seed", [(0.005, 4), (0.01, 7)])
def test_calibration_tolerates_measurement_noise(noise, seed):
    result = StickCalibrator(
        simulated_stick_probe(0.18, 1.6, 45.0, noise=noise, seed=seed)
    ).calibrate()

    assert result.ok, result.reason
    assert_close(result.deadzone, 0.18)
    assert_close(result.response_gamma, 1.6)
    assert_close(result.min_hold_ms, 45.0)


def test_no_response_is_reported_not_guessed():
    result = StickCalibrator(lambda deflection, hold_ms: 0.0).calibrate()
    assert not result.ok
    assert result.reason == "no_response"
    assert result.deadzone is None
    assert result.response_gamma is None
    assert result.min_hold_ms is None


def test_budget_is_enforced():
    result = StickCalibrator(
        simulated_stick_probe(0.18, 1.6, 45.0), probe_cost_ms=6_000.0
    ).calibrate()
    assert not result.ok
    assert result.reason == "budget_exceeded"
    assert result.elapsed_ms > 10_000.0


def test_curve_fit_is_linear_when_the_game_is_linear():
    result = StickCalibrator(simulated_stick_probe(0.2, 1.0, 40.0)).calibrate()
    assert result.response_gamma == pytest.approx(1.0, abs=0.05)


def test_linear_hold_is_detected_as_zero():
    result = StickCalibrator(simulated_stick_probe(0.2, 1.0, 0.0)).calibrate()
    assert result.ok, result.reason
    assert result.min_hold_ms == pytest.approx(0.0, abs=1e-6)


# -- applying a calibration -------------------------------------------------------------------

def test_calibration_is_written_back_to_the_stick_config():
    base = StickConfig(center=(220.0, 1720.0), radius=170.0, deadzone=0.12)
    result = StickCalibrator(simulated_stick_probe(0.22, 1.8, 55.0)).calibrate()

    calibrated = result.to_stick_config(base)
    assert calibrated.center == base.center
    assert calibrated.radius == base.radius
    assert calibrated.deadzone == pytest.approx(0.22, abs=0.01)
    assert calibrated.response_gamma == pytest.approx(1.8, abs=0.1)
    assert calibrated.min_hold_ms == pytest.approx(55.0, abs=3.0)
