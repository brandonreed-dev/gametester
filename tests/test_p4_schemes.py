"""P4 control schemes: drag-merge, rhythm multitouch, tilt steer (FR-13.2, FR-13.3, FR-13.8)."""
from __future__ import annotations

import math
import random

import pytest

from testerd.device.input import TouchInjector
from testerd.motor.schemes import (
    DragMergeScheme,
    RhythmConfig,
    RhythmScheme,
    TiltConfig,
    TiltSteerScheme,
    create_scheme,
)
from testerd.persona.model import Persona


class RecordingTransport:
    def __init__(self) -> None:
        self.batches: list[list] = []

    def send_touches(self, points, display: int = 0) -> None:
        self.batches.append(list(points))


def make_injector():
    transport = RecordingTransport()
    return TouchInjector(transport, max_apm=100_000, sleep=lambda _s: None), transport


def test_a_drag_uses_one_pointer_and_releases_it():
    injector, transport = make_injector()
    scheme = DragMergeScheme(injector, steps=10)

    landing = scheme.drag((100.0, 600.0), (700.0, 300.0))

    assert landing == (700.0, 300.0)
    assert injector.active_pointers == {}
    moved = [batch[0].x for batch in transport.batches[1:-1]]
    assert len(moved) == 10
    assert min(moved) >= 100.0 and max(moved) <= 700.0
    assert transport.batches[-1][0].pressure == 0


def test_a_drag_with_a_persona_lands_within_the_declared_sigma():
    injector, _ = make_injector()
    scheme = DragMergeScheme(injector)
    persona = Persona(tap_sigma_px=5.0)
    rng = random.Random(3)
    target = (700.0, 300.0)

    squared = []
    for _ in range(400):
        landing = scheme.drag((100.0, 600.0), target, persona=persona, rng=rng)
        squared.append(((landing[0] - target[0]) ** 2 + (landing[1] - target[1]) ** 2) / 2)

    sigma = math.sqrt(sum(squared) / len(squared))
    assert abs(sigma - 5.0) / 5.0 <= 0.20


def test_rhythm_simultaneous_notes_use_distinct_fingers():
    injector, transport = make_injector()
    scheme = RhythmScheme(injector)

    played = scheme.hits([(1000.0, 0), (1000.0, 2)])

    assert {finger for _, _, finger in played} == {0, 2}
    assert len(transport.batches) == 4  # two taps, each a press and a release
    assert injector.active_pointers == {}


def test_rhythm_timing_stays_within_the_persona_sigma_and_orders_notes():
    injector, _ = make_injector()
    scheme = RhythmScheme(injector)
    persona = Persona(timing_sigma_ms=30.0)
    rng = random.Random(7)
    notes = [(1000.0 + 200.0 * index, index % 4) for index in range(40)]

    played = scheme.hits(notes, persona=persona, rng=rng)

    deviations = [actual - planned for actual, planned, _ in played]
    assert max(abs(value) for value in deviations) < 150.0
    assert [planned for _, planned, _ in played] == sorted(planned for planned, _ in notes)
    assert abs(sum(deviations) / len(deviations)) < 15.0


def test_rhythm_rejects_a_bad_lane_and_duplicate_fingers():
    injector, _ = make_injector()
    scheme = RhythmScheme(injector)

    with pytest.raises(ValueError, match="lane 9"):
        scheme.hits([(0.0, 9)])
    with pytest.raises(ValueError, match="own finger"):
        RhythmConfig(lanes=((0.0, 0.0), (1.0, 1.0)), fingers=(1, 1))


def test_tilt_smoothing_limits_the_step_and_clamps():
    sent: list[float] = []
    persona = Persona(tilt_smoothing=0.8, tilt_noise_deg=0.5)
    scheme = TiltSteerScheme(sent.append, persona=persona, rng=random.Random(5))

    angles = scheme.steer([1.0] * 40)

    steps = [abs(angles[index] - angles[index - 1]) for index in range(1, len(angles))]
    bound = 30.0 * (1 - 0.8) + 4 * 0.5
    assert max(steps) <= bound
    assert max(angles) <= 30.0


def test_tilt_deadzone_and_optimal_persona():
    sent: list[float] = []
    scheme = TiltSteerScheme(sent.append, config=TiltConfig(deadzone_deg=2.0))
    angles = scheme.steer([0.01, 0.02, 0.03])
    assert angles == [0.0, 0.0, 0.0]

    optimal = TiltSteerScheme(sent.append, persona=Persona.optimal())
    assert optimal.steer([-1.0])[0] == pytest.approx(-30.0)


def test_create_scheme_dispatches_the_new_names():
    injector, _ = make_injector()

    assert isinstance(create_scheme("drag_merge", injector), DragMergeScheme)
    assert isinstance(create_scheme("rhythm_multitouch", injector), RhythmScheme)
    with pytest.raises(ValueError, match="send"):
        create_scheme("tilt_steer", injector)
    tilt = create_scheme("tilt_steer", injector, send=lambda value: None)
    assert isinstance(tilt, TiltSteerScheme)
    with pytest.raises(ValueError, match="rhythm_multitouch"):
        create_scheme("nope", injector)
