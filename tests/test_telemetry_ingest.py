"""Telemetry ingest: parsing, validation, UDP and TCP delivery."""
from __future__ import annotations

import json
import socket
import time

import pytest

from testerd.telemetry.ingest import TelemetryIngest
from testerd.telemetry.messages import parse

EPOCH = 1_700_000_000_000.0


def state_payload(t_mono_ms: float = 1000.0) -> dict:
    return {
        "type": "state",
        "protocol": 1,
        "schema": "test",
        "t_mono_ms": t_mono_ms,
        "scene": "level_01",
        "player": {"pos": [100.0, 200.0], "hp": 100},
    }


def test_parse_and_validate_a_state_message():
    message = parse(json.dumps(state_payload()), 1.0, EPOCH)

    assert message.type == "state"
    assert message.t_mono_ms == 1000.0
    assert message.validate() == []


def test_validation_reports_missing_fields_and_unknown_types():
    sparse = parse('{"type":"state","protocol":1}', 1.0, EPOCH)
    problems = sparse.validate()
    assert any("t_mono_ms" in problem for problem in problems)
    assert any("scene" in problem for problem in problems)

    unknown = parse('{"type":"bogus","protocol":1}', 1.0, EPOCH)
    assert "unknown type" in unknown.validate()[0]

    wrong_protocol = parse(json.dumps({**state_payload(), "protocol": 2}), 1.0, EPOCH)
    assert any("unsupported protocol" in problem for problem in wrong_protocol.validate())


def test_display_size_is_exposed():
    payload = {
        "type": "capabilities",
        "protocol": 1,
        "entities": True,
        "ui_affordances": True,
        "frame_timing": True,
        "input_echo": True,
        "marks": True,
        "display": {"width": 1080, "height": 2400},
    }
    message = parse(json.dumps(payload), 1.0, EPOCH)

    assert message.display == (1080, 2400)
    assert message.validate() == []


def test_udp_ingest_receives_a_datagram():
    with TelemetryIngest(udp_port=0, tcp_port=None) as ingest:
        assert ingest.udp_port
        sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sender.sendto(json.dumps(state_payload(2000.0)).encode(), ("127.0.0.1", ingest.udp_port))
            message = ingest.wait_for("state", timeout=2.0)
        finally:
            sender.close()

        assert message is not None
        assert message.t_mono_ms == 2000.0
        assert ingest.counts["state"] == 1


def test_tcp_ingest_splits_newline_delimited_messages():
    with TelemetryIngest(udp_port=None, tcp_port=0) as ingest:
        assert ingest.tcp_port
        connection = socket.create_connection(("127.0.0.1", ingest.tcp_port), timeout=2.0)
        try:
            first = json.dumps({"type": "mark", "protocol": 1, "t_mono_ms": 1, "label": "a"})
            second = json.dumps({"type": "mark", "protocol": 1, "t_mono_ms": 2, "label": "b"})
            connection.sendall((first + "\n" + second + "\n").encode())

            message_a = ingest.wait_for("mark", predicate=lambda m: m.get("label") == "a", timeout=2.0)
            message_b = ingest.wait_for("mark", predicate=lambda m: m.get("label") == "b", timeout=2.0)
        finally:
            connection.close()

        assert message_a is not None
        assert message_b is not None
        assert ingest.connections >= 1


def test_malformed_and_invalid_messages_are_counted_not_raised():
    with TelemetryIngest(udp_port=0, tcp_port=None) as ingest:
        assert ingest.udp_port
        sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sender.sendto(b"this is not json", ("127.0.0.1", ingest.udp_port))
            sender.sendto(
                json.dumps({"type": "state", "protocol": 1}).encode(),
                ("127.0.0.1", ingest.udp_port),
            )

            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                if ingest.parse_errors >= 1 and ingest.invalid_messages >= 1:
                    break
                time.sleep(0.02)
        finally:
            sender.close()

        assert ingest.parse_errors == 1
        assert ingest.invalid_messages == 1
        assert ingest.stats()["parse_errors"] == 1


def test_wait_for_times_out():
    with TelemetryIngest(udp_port=0, tcp_port=None) as ingest:
        started = time.monotonic()
        message = ingest.wait_for("hello", timeout=0.2)
        elapsed = time.monotonic() - started

    assert message is None
    assert elapsed >= 0.15
