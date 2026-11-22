"""Latency model (FR-4.7): measured, timestamped, stale-aware."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from testerd.device.input import TouchInjector
from testerd.motor.latency_model import LatencyModel
from testerd.motor.policy import ReflexPolicy
from testerd.motor.reflex import ReflexController
from testerd.motor.scheduler import GestureScheduler
from testerd.motor.urgency import GuardRegion, UrgencyGate

GUARD = GuardRegion(500.0, 380.0, 600.0, 440.0)


class RecordingTransport:
    def __init__(self) -> None:
        self.batches: list[list] = []

    def send_touches(self, points, display: int = 0) -> None:
        self.batches.append(list(points))


def make_scheduler():
    injector = TouchInjector(RecordingTransport(), max_apm=100_000, sleep=lambda _seconds: None)
    return GestureScheduler(injector, max_apm=1_000)


# -- model ----------------------------------------------------------------------------------

def test_unmeasured_model_is_stale_and_uses_the_floor():
    estimate = LatencyModel(conservative_floor_ms=25.0).estimate(0.0)
    assert estimate.stale
    assert estimate.source == "unmeasured"
    assert estimate.total_ms == 25.0


def test_fresh_measurement_is_used_verbatim():
    model = LatencyModel(max_age_ms=60_000.0)
    model.record(48.0, now_ms=1_000.0, components={"capture": 18.0, "render": 30.0})

    estimate = model.estimate(2_000.0)
    assert not estimate.stale
    assert estimate.source == "measured"
    assert estimate.total_ms == 48.0
    assert estimate.age_ms == pytest.approx(1_000.0)
    assert estimate.components["render"] == 30.0


def test_stale_measurement_becomes_a_conservative_lead():
    model = LatencyModel(max_age_ms=60_000.0, conservative_scale=1.5)
    model.record(40.0, now_ms=0.0)

    estimate = model.estimate(60_001.0)
    assert estimate.stale
    assert estimate.source == "conservative"
    assert estimate.total_ms == pytest.approx(60.0)


def test_calibration_records_and_returns_the_probe_value():
    model = LatencyModel()
    estimate = model.calibrate(lambda: 52.0, now_ms=10.0)
    assert estimate.source == "measured"
    assert estimate.total_ms == 52.0
    assert model.measured


def test_model_validation():
    with pytest.raises(ValueError):
        LatencyModel(max_age_ms=0.0)
    with pytest.raises(ValueError):
        LatencyModel(conservative_scale=0.5)
    with pytest.raises(ValueError):
        LatencyModel().record(-1.0, now_ms=0.0)


# -- controller integration -----------------------------------------------------------------

def test_controller_consults_the_model_and_counts_stale_uses():
    model = LatencyModel()
    model.record(50.0, now_ms=0.0)
    controller = ReflexController(make_scheduler(), latency_ms=45.0, latency_model=model)

    assert controller.latency_at(1_000.0) == pytest.approx(50.0)
    assert controller.stats.stale_latency_uses == 0

    assert controller.latency_at(70_000.0) == pytest.approx(75.0)
    assert controller.stats.stale_latency_uses == 1
    assert controller.last_latency.source == "conservative"


def test_controller_without_a_model_uses_its_constant():
    controller = ReflexController(make_scheduler(), latency_ms=42.0)
    assert controller.latency_at(999_999.0) == pytest.approx(42.0)


# -- policy uses the model ------------------------------------------------------------------

class ModelController:
    def __init__(self, scheduler, model: LatencyModel) -> None:
        self.scheduler = scheduler
        self.model = model
        self.latency_ms = 45.0
        self.filter_lag_ms = 0.0
        self.hit_radius_px = 14.0
        self.screen_size = (3000.0, 2400.0)
        self.horizon_ms = 900.0
        self.timing_sigma_ms = 12.0

    def latency_at(self, now_ms: float) -> float:
        return self.model.estimate(now_ms).total_ms


def test_interrupt_lead_grows_when_the_measurement_is_stale():
    projectile = SimpleNamespace(
        id=1, x=300.0, y=400.0, vx=1000.0, vy=0.0, speed=1000.0, radius=8.0, confirmed=True
    )

    def scheduled_x(now_ms: float) -> float:
        model = LatencyModel(max_age_ms=60_000.0, conservative_scale=1.5)
        model.record(50.0, now_ms=0.0)
        scheduler = make_scheduler()
        policy = ReflexPolicy(UrgencyGate(GUARD), ModelController(scheduler, model))
        policy.tick(now_ms, [projectile])
        return scheduler.pending[0].x

    fresh = scheduled_x(1_000.0)
    stale = scheduled_x(70_000.0)
    assert fresh == pytest.approx(300.0 + 50.0)
    assert stale == pytest.approx(300.0 + 75.0)
