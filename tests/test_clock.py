"""Clock alignment tests: min filtering, drift, and series separation."""
from __future__ import annotations

import pytest

from testerd.device.clock import ClockModel

TRUE_OFFSET = 123.4


def test_min_filter_ignores_transport_jitter():
    clock = ClockModel(window_s=60)
    jitter_ms = [0.0, 3.0, 1.0, 9.0, 2.0, 30.0, 0.5]
    for i, jitter in enumerate(jitter_ms):
        host = 1_700_000_000_000.0 + i * 33.0
        frame = host - TRUE_OFFSET - jitter
        clock.add_frame_sample(host, frame)

    assert clock.frame_offset_ms() == pytest.approx(TRUE_OFFSET, abs=0.01)
    assert clock.frame_uncertainty_ms() > 0.0


def test_drift_is_estimated_from_the_lower_envelope():
    clock = ClockModel(window_s=600)
    base = 1_700_000_000_000.0
    for i in range(60):
        host = base + i * 1000.0
        clock.add_frame_sample(host, host - (50.0 + i * 1.0))

    assert clock.frame_drift_ms_per_s() == pytest.approx(1.0, abs=0.05)


def test_input_and_frame_series_are_independent():
    clock = ClockModel()
    for i in range(5):
        clock.add_input_sample(host_send_ms=1000.0 + i, guest_event_ms=120.0 + i)

    assert clock.input_offset_ms() == pytest.approx(880.0)
    assert clock.frame_offset_ms() == 0.0
    assert clock.guest_event_to_host_ms(120.0) == pytest.approx(1000.0)


def test_old_samples_fall_out_of_the_window():
    clock = ClockModel(window_s=2.0)
    clock.add_frame_sample(0.0, -10.0)
    clock.add_frame_sample(10_000.0, 9_990.0)

    assert clock.frame_offset_ms() == pytest.approx(10.0)
    assert clock.summary()["frame_samples"] == 1.0


def test_conversions_round_trip():
    clock = ClockModel()
    for i in range(4):
        clock.add_frame_sample(50_000.0 + i, 40_000.0 + i)  # offset 10s

    guest = 41_000.0
    host = clock.guest_frame_to_host_ms(guest)
    assert host == pytest.approx(guest + clock.frame_offset_ms())
    assert clock.host_to_guest_frame_ms(host) == pytest.approx(guest)
