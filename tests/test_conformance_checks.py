"""Conformance checks over synthetic captures."""
from __future__ import annotations

import numpy as np
import pytest

from testerd.conformance.checks import (
    Capture,
    Expectations,
    TapRecord,
    VisionSample,
    run_checks,
)
from testerd.device.frames import Frame
from testerd.telemetry.messages import TelemetryMessage

EPOCH = 1_700_000_000_000.0
DISPLAY = (1080, 2400)
CAPTURE_WIDTH = 480


def message(index: int, message_type: str, epoch_ms: float, **fields) -> TelemetryMessage:
    data = {"type": message_type, "protocol": 1, "schema": "test"}
    data.update(fields)
    return TelemetryMessage(
        type=message_type,
        data=data,
        received_monotonic=epoch_ms / 1000.0,
        received_epoch_ms=epoch_ms,
        index=index,
    )


def a_frame() -> Frame:
    pixels = np.zeros((4, CAPTURE_WIDTH, 4), dtype=np.uint8)
    return Frame(
        index=0,
        seq=0,
        timestamp_us=int(EPOCH * 1000),
        width=CAPTURE_WIDTH,
        height=4,
        channels=4,
        pixels=pixels,
        received_monotonic=1.0,
        received_epoch_ms=EPOCH,
    )


def healthy_capture(
    states: int = 31,
    declared_hz: int = 30,
    echoes: bool = True,
    vision_offset_px: float = 0.0,
    caps_before_state: bool = True,
) -> Capture:
    messages: list[TelemetryMessage] = []
    messages.append(
        message(
            0,
            "hello",
            EPOCH,
            engine="unity",
            engine_version="6000.3.1f1",
            build_id="abc123",
            game_version="0.1.0",
            variant="B",
            clock={"uptime_ms": 5000, "utc_ms": EPOCH},
        )
    )

    capabilities = message(
        1,
        "capabilities",
        EPOCH + 5,
        entities=True,
        entity_velocity=True,
        entity_hitbox=True,
        ui_affordances=True,
        frame_timing=True,
        input_echo=True,
        marks=True,
        max_entities=64,
        state_hz=declared_hz,
        display={"width": DISPLAY[0], "height": DISPLAY[1]},
    )

    interval = 1000.0 / declared_hz
    state_messages = []
    for index in range(states):
        position_x = 100.0 + index * 10.0
        state_messages.append(
            message(
                2 + index,
                "state",
                EPOCH + 20 + index * interval,
                t_mono_ms=1000.0 + index * interval,
                scene="conformance",
                state="steady",
                player={"pos": [position_x, 500.0], "hp": 100.0},
                ui={"screen": "conformance"},
            )
        )

    if caps_before_state:
        messages.append(capabilities)
        messages.extend(state_messages)
    else:
        messages.extend(state_messages)
        messages.append(capabilities)

    messages.append(message(50, "perf", EPOCH + 100, frame_ms=16.6, fps=60.0))
    messages.append(message(51, "perf", EPOCH + 1100, frame_ms=16.7, fps=59.0))
    messages.append(message(52, "mark", EPOCH + 200, t_mono_ms=1200.0, label="flash_start"))

    taps: list[TapRecord] = []
    if echoes:
        sent = EPOCH + 400
        messages.append(
            message(53, "input_echo", sent + 20, event_time_ms=100, action="DOWN", x=540, y=1680, pointer=7)
        )
        messages.append(
            message(54, "input_echo", sent + 90, event_time_ms=160, action="UP", x=540, y=1680, pointer=7)
        )
        taps.append(TapRecord(7, 540, 1680, sent / 1000.0, sent))

    scale = CAPTURE_WIDTH / DISPLAY[0]
    vision = [
        VisionSample(
            t_ms=EPOCH + 20 + index * interval,
            x=(100.0 + index * 10.0) * scale + vision_offset_px,
            y=500.0 * scale,
        )
        for index in range(states)
    ]

    return Capture(
        messages=messages,
        frames=[a_frame()],
        vision=vision,
        taps=taps,
        ingest_stats={"messages": len(messages), "parse_errors": 0, "invalid_messages": 0},
    )


def find(report, name: str):
    for check in report.checks:
        if check.name == name:
            return check
    raise AssertionError(f"check {name!r} not found")


def test_healthy_capture_passes_every_check():
    report = run_checks(healthy_capture())

    assert report.ok, report.render()
    assert all(check.ok for check in report.checks), report.render()


def test_missing_hello_fails_handshake():
    capture = healthy_capture()
    capture.messages = [m for m in capture.messages if m.type != "hello"]

    report = run_checks(capture)

    assert not report.ok
    assert not find(report, "handshake").ok


def test_wrong_engine_fails_handshake():
    report = run_checks(healthy_capture(), Expectations(engine="unreal"))
    assert not find(report, "handshake").ok


def test_low_state_rate_fails():
    capture = healthy_capture(states=31, declared_hz=30)
    # Same states, but they claim a 10 Hz cadence.
    for index, state in enumerate([m for m in capture.messages if m.type == "state"]):
        state.data["t_mono_ms"] = 1000.0 + index * 100.0

    report = run_checks(capture)

    assert not report.ok
    assert not find(report, "state rate").ok


def test_capabilities_after_state_fails():
    report = run_checks(healthy_capture(caps_before_state=False))
    assert not find(report, "capabilities").ok


def test_tap_without_echo_fails():
    capture = healthy_capture(echoes=False)
    capture.taps = [TapRecord(7, 540, 1680, 1.0, EPOCH + 400)]

    report = run_checks(capture)

    assert not report.ok
    assert not find(report, "input echo").ok


def test_vision_offset_beyond_tolerance_fails():
    report = run_checks(healthy_capture(vision_offset_px=100.0))

    assert not find(report, "vision agreement").ok


def test_ingest_errors_fail():
    capture = healthy_capture()
    capture.ingest_stats = {"messages": 10, "parse_errors": 2, "invalid_messages": 0}

    report = run_checks(capture)

    assert not find(report, "ingest health").ok


def test_report_renders_and_serializes():
    report = run_checks(healthy_capture())
    rendered = report.render()
    payload = report.as_dict()

    assert "Conformance: unity" in rendered
    assert "checks passed" in rendered
    assert payload["ok"] is True
    assert payload["engine"] == "unity"
    assert len(payload["checks"]) == 10
    assert payload["stats"]["screen_scale"] == pytest.approx(CAPTURE_WIDTH / DISPLAY[0], abs=1e-4)
