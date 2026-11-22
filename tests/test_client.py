"""Integration tests against an in-process fake `EmulatorController` server.

These prove the client, protobuf construction and frame decoding without needing an
emulator. They are the contract tests for the P0 surface.
"""
from __future__ import annotations

from concurrent import futures

import grpc
import pytest
from google.protobuf import empty_pb2

from testerd.conformance.checks import Expectations
from testerd.conformance.runner import ConformanceRunner
from testerd.config import Settings
from testerd.device.frames import pixels_from_raw
from testerd.device.grpc_client import (
    CHANNEL_OPTIONS,
    RGB888,
    RGBA8888,
    EmulatorClient,
    channels_for,
)
from testerd.device.input import TouchPoint
from testerd.proto import emulator_controller_pb2 as pb
from testerd.proto import emulator_controller_pb2_grpc as pb_grpc

WIDTH, HEIGHT = 4, 2
BASE_TS = 1_700_000_000_000_000


class FakeEmulator(pb_grpc.EmulatorControllerServicer):
    def __init__(self) -> None:
        self.touch_events: list[pb.TouchEvent] = []
        self.key_events: list[pb.KeyboardEvent] = []
        self.vm_states: list[int] = []

    def getStatus(self, request, context):  # noqa: N802 - gRPC naming
        return pb.EmulatorStatus(version="fake-1.0", uptime=4242, booted=True, heartbeat=7)

    def getScreenshot(self, request, context):  # noqa: N802
        return self._image(seq=0, ts=BASE_TS)

    def streamScreenshot(self, request, context):  # noqa: N802
        for index in range(3):
            yield self._image(seq=index, ts=BASE_TS + index * 33_000)

    def sendTouch(self, request, context):  # noqa: N802
        self.touch_events.append(request)
        return empty_pb2.Empty()

    def sendKey(self, request, context):  # noqa: N802
        self.key_events.append(request)
        return empty_pb2.Empty()

    def setVmState(self, request, context):  # noqa: N802
        self.vm_states.append(request.state)
        return empty_pb2.Empty()

    @staticmethod
    def _image(seq: int, ts: int) -> pb.Image:
        # Raw buffers are bottom-up: first row is the bottom of the screen.
        rows = []
        for row in range(HEIGHT):
            value = 255 if row == 0 else 0
            rows.append(bytes([value, 0, 0, 255]) * WIDTH)
        return pb.Image(
            format=pb.ImageFormat(format=pb.ImageFormat.RGBA8888, width=WIDTH, height=HEIGHT),
            image=b"".join(rows),
            seq=seq,
            timestampUs=ts,
        )


@pytest.fixture()
def fake():
    servicer = FakeEmulator()
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=4))
    pb_grpc.add_EmulatorControllerServicer_to_server(servicer, server)
    port = server.add_insecure_port("127.0.0.1:0")
    server.start()

    channel = grpc.insecure_channel(f"127.0.0.1:{port}", options=list(CHANNEL_OPTIONS))
    settings = Settings(endpoint=f"127.0.0.1:{port}", timeout_s=2.0)
    client = EmulatorClient(settings, channel=channel)
    try:
        yield servicer, client
    finally:
        client.close()
        server.stop(0)


def test_status(fake):
    _, client = fake
    status = client.status()

    assert status.version == "fake-1.0"
    assert status.booted is True
    assert status.uptime == 4242


def test_screenshot_is_decoded_and_flipped(fake):
    _, client = fake
    image = client.screenshot()

    assert image.seq == 0
    assert image.timestampUs == BASE_TS

    channels = channels_for(image.format.format)
    pixels = pixels_from_raw(image.image, image.format.width, image.format.height, channels)

    assert pixels.shape == (HEIGHT, WIDTH, 4)
    assert pixels[0, 0, 0] == 0, "top row must be the dark row after flipping"
    assert pixels[HEIGHT - 1, 0, 0] == 255


def test_stream_yields_frames_in_order(fake):
    _, client = fake
    images = list(client.stream_screenshots(width=WIDTH, height=HEIGHT))

    assert len(images) == 3
    assert [image.seq for image in images] == [0, 1, 2]
    assert images[1].timestampUs - images[0].timestampUs == 33_000


def test_send_touches_builds_multitouch_event(fake):
    servicer, client = fake
    client.send_touches(
        [TouchPoint(2, 10, 20, pressure=1024), TouchPoint(3, 11, 21, pressure=0)],
        display=0,
    )

    assert len(servicer.touch_events) == 1
    event = servicer.touch_events[0]
    assert len(event.touches) == 2
    assert [t.identifier for t in event.touches] == [2, 3]
    assert [t.pressure for t in event.touches] == [1024, 0]
    assert (event.touches[0].x, event.touches[0].y) == (10, 20)


def test_send_key(fake):
    servicer, client = fake
    client.send_key(4)  # KEYCODE_BACK

    assert len(servicer.key_events) == 1
    assert servicer.key_events[0].keyCode == 4


def test_vm_state_pause_and_resume(fake):
    servicer, client = fake
    client.pause()
    client.resume()

    assert servicer.vm_states == [pb.VmRunState.PAUSED, pb.VmRunState.RUNNING]


def test_channel_mapping():
    assert channels_for(RGBA8888) == 4
    assert channels_for(RGB888) == 3
    with pytest.raises(ValueError):
        channels_for(pb.ImageFormat.PNG)


def test_conformance_runner_tap_uses_a_fixed_pointer(fake):
    servicer, client = fake
    runner = ConformanceRunner(client, Expectations(), tap_pointer=7, tap_hold_ms=20)
    taps = []

    runner._tap((100.0, 200.0), taps)

    assert len(taps) == 1
    assert taps[0].pointer == 7
    assert taps[0].x == 100.0
    assert taps[0].y == 200.0
    assert taps[0].sent_epoch_ms > 0

    points = [touch for event in servicer.touch_events for touch in event.touches]
    assert points, "no touch reached the emulator"
    assert all(point.identifier == 7 for point in points)
    assert points[0].pressure > 0
    assert points[-1].pressure == 0
