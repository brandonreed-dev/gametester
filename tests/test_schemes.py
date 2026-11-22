"""Control schemes: primitives per genre, without leaking fingers."""
from __future__ import annotations

import pytest

from testerd.device.input import TouchInjector
from testerd.motor.schemes import (
    DualStickConfig,
    DualStickScheme,
    StickConfig,
    SwipeLanesConfig,
    SwipeLanesScheme,
    TapOnlyScheme,
    create_scheme,
)


class RecordingTransport:
    def __init__(self) -> None:
        self.batches: list[list] = []

    def send_touches(self, points, display: int = 0) -> None:
        self.batches.append(list(points))

    def last(self) -> list:
        return self.batches[-1] if self.batches else []


def make_injector():
    transport = RecordingTransport()
    return TouchInjector(transport, max_apm=100_000, sleep=lambda _seconds: None), transport


def make_sticks():
    config = DualStickConfig(
        move=StickConfig(center=(220.0, 700.0), radius=100.0, deadzone=0.15),
        aim=StickConfig(center=(860.0, 700.0), radius=100.0, deadzone=0.10),
        fire_hold_ms=40.0,
    )
    injector, transport = make_injector()
    return DualStickScheme(injector, config), injector, transport


# -- tap_only ------------------------------------------------------------------------------

def test_tap_only_taps_and_releases():
    injector, transport = make_injector()
    scheme = TapOnlyScheme(injector, hold_ms=70.0)

    scheme.tap(100.0, 200.0)

    assert len(transport.batches) == 2
    assert transport.batches[0][0].pressure == 1024
    assert transport.batches[1][0].pressure == 0
    assert injector.active_pointers == {}


# -- dual_stick ----------------------------------------------------------------------------

def test_move_presses_the_pinned_pointer_at_the_deflected_point():
    scheme, injector, transport = make_sticks()

    assert scheme.move(1.0, 0.0)

    assert set(injector.active_pointers) == {0}
    point = transport.batches[0][0]
    assert point.identifier == 0
    assert point.x == pytest.approx(320.0)
    assert point.y == pytest.approx(700.0)


def test_deadzone_holds_the_stick_at_center():
    scheme, _, transport = make_sticks()
    scheme.move(0.05, 0.05)  # magnitude 0.07 < 0.15

    point = transport.batches[0][0]
    assert point.x == pytest.approx(220.0)
    assert point.y == pytest.approx(700.0)


def test_stick_updates_are_rate_limited():
    scheme, _, _ = make_sticks()
    scheme.move(0.5, 0.0, now_ms=0.0)

    assert not scheme.move(1.0, 0.0, now_ms=10.0)  # under 33 ms
    assert scheme.move(1.0, 0.0, now_ms=40.0)


def test_both_sticks_and_a_fire_tap_use_separate_fingers():
    scheme, injector, transport = make_sticks()
    scheme.move(0.0, -1.0)
    scheme.aim(1.0, 0.0)

    assert set(injector.active_pointers) == {0, 1}

    point = scheme.fire()
    assert point == (960.0, 700.0)
    assert set(injector.active_pointers) == {0, 1}  # the fire finger was released
    assert transport.last()[0].identifier == 2
    assert transport.last()[0].pressure == 0


def test_release_all_closes_both_sticks():
    scheme, injector, transport = make_sticks()
    scheme.move(1.0, 0.0)
    scheme.aim(-1.0, 0.0)

    scheme.release_all()

    assert injector.active_pointers == {}
    released = {point.identifier for batch in transport.batches[-2:] for point in batch}
    assert released == {0, 1}


def test_vectors_are_clipped_to_the_unit_circle():
    scheme, _, transport = make_sticks()
    scheme.move(3.0, 4.0)  # magnitude 5 -> clipped to (0.6, 0.8)

    point = transport.batches[0][0]
    assert point.x == pytest.approx(280.0)
    assert point.y == pytest.approx(780.0)


# -- swipe_lanes ---------------------------------------------------------------------------

def make_lanes():
    injector, transport = make_injector()
    config = SwipeLanesConfig(center=(240.0, 200.0), lane_offset=100.0, duration_ms=100.0, steps_hz=60)
    return SwipeLanesScheme(injector, config), injector, transport


def test_swipe_lanes_swipes_from_center_to_the_lane():
    scheme, injector, transport = make_lanes()

    end = scheme.swipe("left")

    assert end == (140.0, 200.0)
    assert injector.active_pointers == {}
    assert transport.batches[0][0].x == pytest.approx(240.0)
    assert transport.last()[0].x == pytest.approx(140.0)
    assert transport.last()[0].pressure == 0


def test_swipe_quantization():
    assert SwipeLanesScheme.quantize(1.0, 0.1) == "right"
    assert SwipeLanesScheme.quantize(-0.2, -1.0) == "up"
    assert SwipeLanesScheme.quantize(0.4, 0.6) == "down"
    assert SwipeLanesScheme.quantize(-0.9, 0.1) == "left"


def test_swipe_towards_uses_the_quantized_direction():
    scheme, _, transport = make_lanes()
    end = scheme.swipe_towards(0.1, 0.9)
    assert end == (240.0, 300.0)
    assert len(transport.batches) >= 6


def test_unknown_direction_and_scheme_are_rejected():
    scheme, _, _ = make_lanes()
    with pytest.raises(ValueError):
        scheme.swipe("diagonal")
    with pytest.raises(ValueError):
        create_scheme("nope", None)
    with pytest.raises(ValueError):
        create_scheme("dual_stick", None)  # config required


def test_create_scheme_builds_tap_only_without_config():
    injector, _ = make_injector()
    assert isinstance(create_scheme("tap_only", injector), TapOnlyScheme)


# -- calibrated response ----------------------------------------------------------------------

def make_calibrated_sticks(fire_hold_ms: float = 40.0, min_hold_ms: float = 0.0, sleep=None):
    config = DualStickConfig(
        move=StickConfig(center=(220.0, 700.0), radius=100.0, deadzone=0.2, response_gamma=2.0),
        aim=StickConfig(
            center=(860.0, 700.0),
            radius=100.0,
            deadzone=0.0,
            min_hold_ms=min_hold_ms,
        ),
        fire_hold_ms=fire_hold_ms,
    )
    injector, transport = make_injector()
    if sleep is not None:
        injector = TouchInjector(transport, max_apm=100_000, sleep=sleep)
    return DualStickScheme(injector, config), injector, transport


def test_deflection_inverts_the_response_curve():
    scheme, _, _ = make_calibrated_sticks()

    assert scheme.deflection_for_output(0.0) == 0.0
    assert scheme.deflection_for_output(1.0) == pytest.approx(1.0)
    # output 0.25 -> shaped 0.5 -> deflection 0.2 + 0.8 * 0.5
    assert scheme.deflection_for_output(0.25) == pytest.approx(0.6)
    assert scheme.deflection_for_output(4.0) == pytest.approx(1.0)


def test_move_output_commands_the_game_response_not_the_deflection():
    scheme, _, transport = make_calibrated_sticks()

    scheme.move_output(0.25, 0.0)

    point = transport.batches[0][0]
    assert point.x == pytest.approx(280.0)  # 220 + 0.6 * 100
    assert point.y == pytest.approx(700.0)


def test_zero_output_centres_the_stick():
    scheme, _, transport = make_calibrated_sticks()
    scheme.move_output(0.0, 0.0)
    point = transport.batches[0][0]
    assert (point.x, point.y) == pytest.approx((220.0, 700.0))


def test_fire_hold_respects_the_calibrated_minimum():
    sleeps: list[float] = []
    scheme, _, _ = make_calibrated_sticks(fire_hold_ms=40.0, min_hold_ms=120.0, sleep=sleeps.append)
    scheme.aim(1.0, 0.0)

    scheme.fire()

    assert sleeps[-1] == pytest.approx(0.120)


def test_stick_config_validates_calibrated_fields():
    with pytest.raises(ValueError):
        StickConfig(center=(0.0, 0.0), response_gamma=0.0)
    with pytest.raises(ValueError):
        StickConfig(center=(0.0, 0.0), min_hold_ms=-1.0)
