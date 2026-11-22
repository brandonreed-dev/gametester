"""Thin wrapper over the emulator's `EmulatorController` gRPC service.

Only the P0 surface is wrapped: status, screenshots, touch, keys and VM state. Everything else
is available through `.stub` for callers that need it, but explicit wrappers keep the rest of the
codebase free of protobuf construction details.
"""
from __future__ import annotations

import logging
from collections.abc import Iterable, Iterator, Sequence
from typing import Any

import grpc
from google.protobuf import empty_pb2

from ..config import Settings
from ..proto import emulator_controller_pb2 as pb
from ..proto import emulator_controller_pb2_grpc as pb_grpc

log = logging.getLogger(__name__)

RGBA8888 = pb.ImageFormat.RGBA8888
RGB888 = pb.ImageFormat.RGB888

_CHANNELS = {RGBA8888: 4, RGB888: 3}

# The emulator is a local process. Corporate/system HTTP proxies intercept gRPC by default and
# break loopback control, so proxy support is disabled explicitly on every channel we create.
CHANNEL_OPTIONS: tuple[tuple[str, int], ...] = (("grpc.enable_http_proxy", 0),)


def channels_for(image_format: int) -> int:
    try:
        return _CHANNELS[image_format]
    except KeyError as exc:
        raise ValueError(f"unsupported image format {image_format}; request RGBA8888 or RGB888") from exc


class EmulatorClient:
    """Client for one emulator instance."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        channel: grpc.Channel | None = None,
        stub: pb_grpc.EmulatorControllerStub | None = None,
    ) -> None:
        self.settings = settings or Settings.from_env()
        self._token = self.settings.resolved_token()
        self._channel = channel or grpc.insecure_channel(
            self.settings.endpoint, options=list(CHANNEL_OPTIONS)
        )
        self._stub = stub or pb_grpc.EmulatorControllerStub(self._channel)

    @property
    def stub(self) -> pb_grpc.EmulatorControllerStub:
        return self._stub

    def _metadata(self) -> tuple[tuple[str, str], ...] | None:
        if not self._token:
            return None
        # The emulator's -grpc-use-token mode expects the token as a bearer credential.
        return (("authorization", f"Bearer {self._token}"),)

    # -- status ------------------------------------------------------------------------
    def status(self) -> pb.EmulatorStatus:
        return self._stub.getStatus(
            empty_pb2.Empty(),
            timeout=self.settings.timeout_s,
            metadata=self._metadata(),
        )

    # -- screenshots -------------------------------------------------------------------
    def screenshot(
        self,
        width: int = 0,
        height: int = 0,
        image_format: int = RGBA8888,
        display: int = 0,
    ) -> pb.Image:
        request = pb.ImageFormat(format=image_format, width=width, height=height, display=display)
        return self._stub.getScreenshot(
            request,
            timeout=self.settings.timeout_s,
            metadata=self._metadata(),
        )

    def stream_screenshots(
        self,
        width: int = 0,
        height: int = 0,
        image_format: int = RGBA8888,
        display: int = 0,
    ) -> Iterator[pb.Image]:
        """Open the frame stream. The iterator ends when the stream ends or the channel closes."""
        request = pb.ImageFormat(format=image_format, width=width, height=height, display=display)
        return self._stub.streamScreenshot(request, metadata=self._metadata())

    # -- input -------------------------------------------------------------------------
    def send_touches(self, points: Sequence[Any], display: int = 0) -> None:
        """Send one multi-touch frame.

        `points` are `TouchPoint`-like objects with `identifier`, `x`, `y`, `pressure`,
        `major` and `minor`. A point with `pressure == 0` releases that identifier.
        """
        event = pb.TouchEvent(display=display)
        for point in points:
            event.touches.add(
                identifier=int(point.identifier),
                x=int(point.x),
                y=int(point.y),
                pressure=int(point.pressure),
                touch_major=int(getattr(point, "major", 5)),
                touch_minor=int(getattr(point, "minor", 5)),
            )
        self._stub.sendTouch(
            event,
            timeout=self.settings.timeout_s,
            metadata=self._metadata(),
        )

    def send_key(
        self,
        keycode: int,
        event_type: int = pb.KeyboardEvent.KeyEventType.keypress,
        code_type: int = pb.KeyboardEvent.KeyCodeType.Evdev,
    ) -> None:
        event = pb.KeyboardEvent(codeType=code_type, eventType=event_type, keyCode=keycode)
        self._stub.sendKey(event, timeout=self.settings.timeout_s, metadata=self._metadata())

    def send_keys(self, keycodes: Iterable[int]) -> None:
        for keycode in keycodes:
            self.send_key(keycode)

    # -- lifecycle ---------------------------------------------------------------------
    def set_vm_state(self, state: str | int) -> None:
        if isinstance(state, str):
            state = getattr(pb.VmRunState, state.upper())
        self._stub.setVmState(
            pb.VmRunState(state=int(state)),
            timeout=self.settings.timeout_s,
            metadata=self._metadata(),
        )

    def pause(self) -> None:
        self.set_vm_state("PAUSED")

    def resume(self) -> None:
        self.set_vm_state("RUNNING")

    def close(self) -> None:
        self._channel.close()

    def __enter__(self) -> "EmulatorClient":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
