"""End-to-end P0 test: doctor against a fake target that reacts to touch.

This exercises the whole P0 loop — gRPC stream → decode/flip → ring buffer → frame comparison
→ touch injection → change detection — without an emulator.
"""
from __future__ import annotations

import threading
import time
from concurrent import futures

import grpc
import pytest
from google.protobuf import empty_pb2

from testerd.config import Settings
from testerd.device.doctor import Doctor
from testerd.device.grpc_client import CHANNEL_OPTIONS, EmulatorClient
from testerd.proto import emulator_controller_pb2 as pb
from testerd.proto import emulator_controller_pb2_grpc as pb_grpc

WIDTH, HEIGHT = 8, 4
DARK, LIGHT = 40, 200


class InteractiveEmulator(pb_grpc.EmulatorControllerServicer):
    """Renders a dark screen that turns light as soon as it receives a press."""

    def __init__(self) -> None:
        self.touched = False
        self._frames_sent = 0
        self._lock = threading.Lock()

    def getStatus(self, request, context):  # noqa: N802
        return pb.EmulatorStatus(version="fake-2.0", uptime=1000, booted=True)

    def streamScreenshot(self, request, context):  # noqa: N802
        for _ in range(400):
            with self._lock:
                touched = self.touched
                self._frames_sent += 1
                seq = self._frames_sent
            yield self._frame(seq, LIGHT if touched else DARK)
            time.sleep(0.01)

    def sendTouch(self, request, context):  # noqa: N802
        for touch in request.touches:
            if touch.pressure > 0:
                with self._lock:
                    self.touched = True
        return empty_pb2.Empty()

    @staticmethod
    def _frame(seq: int, value: int) -> pb.Image:
        # A horizontal gradient, so the frame has real luminance variance rather than a flat fill.
        rows = []
        for _y in range(HEIGHT):
            row = bytearray()
            for x in range(WIDTH):
                channel = min(255, value + x * 4)
                row += bytes([channel, channel, channel, 255])
            rows.append(bytes(row))
        return pb.Image(
            format=pb.ImageFormat(format=pb.ImageFormat.RGBA8888, width=WIDTH, height=HEIGHT),
            image=b"".join(rows),
            seq=seq,
            timestampUs=int(time.time() * 1_000_000),
        )


@pytest.fixture()
def interactive_client():
    servicer = InteractiveEmulator()
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=4))
    pb_grpc.add_EmulatorControllerServicer_to_server(servicer, server)
    port = server.add_insecure_port("127.0.0.1:0")
    server.start()

    channel = grpc.insecure_channel(f"127.0.0.1:{port}", options=list(CHANNEL_OPTIONS))
    client = EmulatorClient(
        Settings(endpoint=f"127.0.0.1:{port}", timeout_s=2.0),
        channel=channel,
    )
    try:
        yield servicer, client
    finally:
        client.close()
        server.stop(0)


def test_doctor_passes_on_a_responsive_target(interactive_client):
    servicer, client = interactive_client

    report = Doctor(
        client,
        boot_timeout_s=2.0,
        frame_count=5,
        tap_response_window_s=1.5,
    ).run()

    assert report.ok, report.render()
    assert servicer.touched is True

    names = [check.name for check in report.checks]
    assert names[:4] == ["gRPC status", "device booted", "frame capture", "renders content"]
    assert "tap response" in names


def test_doctor_fails_when_nothing_is_rendered(interactive_client):
    servicer, client = interactive_client

    # Make the screen uniformly black and unresponsive by never allowing a touch to register.
    servicer.touched = False
    report = Doctor(
        client,
        boot_timeout_s=2.0,
        frame_count=5,
        blank_std_threshold=999.0,  # force the blank check to fail
        tap_response_window_s=0.3,
    ).run()

    assert report.ok is False
    blank = next(check for check in report.checks if check.name == "renders content")
    assert blank.ok is False
