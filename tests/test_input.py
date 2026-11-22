"""Input tests: release guarantee, pointer allocation and gesture sampling."""
from __future__ import annotations

import pytest

from testerd.device.input import (
    MAX_POINTERS,
    PRESSURE_UP,
    TouchInjector,
    resample_path,
)


class FakeTransport:
    def __init__(self) -> None:
        self.batches: list[list] = []

    def send_touches(self, points, display: int = 0) -> None:
        self.batches.append(list(points))

    @property
    def all_points(self):
        return [point for batch in self.batches for point in batch]


def make_injector(max_apm: int = 1000) -> tuple[FakeTransport, TouchInjector]:
    transport = FakeTransport()
    injector = TouchInjector(transport, max_apm=max_apm, sleep=lambda _seconds: None)
    return transport, injector


def test_tap_sends_down_then_up_and_releases():
    transport, injector = make_injector()

    injector.tap(100, 200, hold_ms=50)

    assert len(transport.batches) == 2
    down = transport.batches[0][0]
    up = transport.batches[1][0]

    assert down.identifier == up.identifier
    assert down.pressure > 0
    assert up.pressure == PRESSURE_UP
    assert (down.x, down.y) == (100, 200)
    assert (up.x, up.y) == (100, 200)
    assert injector.active_pointers == {}


def test_pointer_ids_are_not_reused_while_pressed():
    transport, injector = make_injector()

    first = injector.press(10, 10)
    second = injector.press(20, 20)

    assert first != second
    assert set(injector.active_pointers) == {first, second}

    injector.release_all()
    assert injector.active_pointers == {}
    assert len(transport.batches) == 4  # two presses, two releases
    assert all(batch[0].pressure == PRESSURE_UP for batch in transport.batches[2:])


def test_pointer_exhaustion_is_reported():
    _, injector = make_injector()
    for index in range(MAX_POINTERS):
        injector.press(float(index), float(index))

    with pytest.raises(RuntimeError):
        injector.press(0, 0)


def test_context_manager_releases_on_exception():
    transport = FakeTransport()

    with pytest.raises(RuntimeError, match="boom"):
        with TouchInjector(transport, sleep=lambda _s: None) as injector:
            injector.press(5, 5)
            raise RuntimeError("boom")

    assert transport.batches[-1][0].pressure == PRESSURE_UP


def test_swipe_samples_a_continuous_path():
    transport, injector = make_injector()

    injector.swipe([(0, 0), (100, 0)], duration_ms=100, steps_hz=50)

    points = transport.all_points
    # down + (steps - 1) moves + up: the final move reaches the end, then the finger lifts there
    assert len(points) == 6  # 100 ms at 50 Hz
    assert points[0].pressure > 0
    assert points[-1].pressure == PRESSURE_UP
    xs = [p.x for p in points]
    assert xs == sorted(xs)
    assert xs[0] == pytest.approx(0.0)
    assert xs[-1] == pytest.approx(100.0)
    assert injector.active_pointers == {}


def test_swipe_rejects_bad_arguments():
    _, injector = make_injector()
    with pytest.raises(ValueError):
        injector.swipe([(0, 0)], duration_ms=100)
    with pytest.raises(ValueError):
        injector.swipe([(0, 0), (1, 1)], duration_ms=0)


def test_resample_path_is_evenly_spaced_by_arc_length():
    points = resample_path([(0, 0), (30, 0), (30, 40)], count=8)

    assert len(points) == 8
    assert points[0] == pytest.approx((0.0, 0.0))
    assert points[-1] == pytest.approx((30.0, 40.0))

    lengths = [
        ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5
        for a, b in zip(points, points[1:])
    ]
    assert max(lengths) - min(lengths) < 1e-6
