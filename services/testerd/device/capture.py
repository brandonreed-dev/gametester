"""Background frame capture: gRPC stream → decode → flip → ring buffer."""
from __future__ import annotations

import logging
import threading
import time

import grpc

from ..config import Settings
from ..proto import emulator_controller_pb2 as pb
from .clock import ClockModel
from .frames import FrameRingBuffer, pixels_from_raw
from .grpc_client import EmulatorClient, RGBA8888, channels_for

log = logging.getLogger(__name__)


class FrameStream:
    """Runs the screenshot stream on a daemon thread and pushes decoded frames.

    Reconnects with a fixed backoff if the stream drops. Stops cleanly on `stop()`.
    """

    def __init__(
        self,
        client: EmulatorClient,
        buffer: FrameRingBuffer,
        settings: Settings | None = None,
        clock: ClockModel | None = None,
        *,
        width: int | None = None,
        height: int | None = None,
        image_format: int = RGBA8888,
    ) -> None:
        self.client = client
        self.buffer = buffer
        self.settings = settings or client.settings
        self.clock = clock
        self.width = self.settings.capture_width if width is None else width
        self.height = self.settings.capture_height if height is None else height
        self.image_format = image_format

        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    # -- lifecycle ---------------------------------------------------------------------
    def start(self) -> "FrameStream":
        if self._thread and self._thread.is_alive():
            return self
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="gametester-capture", daemon=True)
        self._thread.start()
        return self

    def stop(self, timeout: float = 3.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout)
            self._thread = None

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and not self._stop.is_set())

    def __enter__(self) -> "FrameStream":
        return self.start()

    def __exit__(self, *exc_info: object) -> None:
        self.stop()

    # -- worker ------------------------------------------------------------------------
    def _run(self) -> None:
        backoff = self.settings.reconnect_backoff_s
        while not self._stop.is_set():
            try:
                stream = self.client.stream_screenshots(
                    width=self.width,
                    height=self.height,
                    image_format=self.image_format,
                )
                for image in stream:
                    if self._stop.is_set():
                        break
                    self._handle(image)
            except grpc.RpcError as exc:
                if self._stop.is_set():
                    break
                log.warning("screenshot stream error: %s %s", exc.code(), exc.details())
            except Exception:  # noqa: BLE001 - the capture thread must never die silently
                if self._stop.is_set():
                    break
                log.exception("unexpected capture failure")

            if self._stop.wait(backoff):
                break

    def _handle(self, image: pb.Image) -> None:
        if not image.image:
            # The proto documents an empty image while the display is inactive.
            self.buffer.stats.empty_frames += 1
            return

        width = image.format.width or image.width
        height = image.format.height or image.height
        if width <= 0 or height <= 0:
            self.buffer.stats.decode_errors += 1
            log.warning("frame without dimensions (seq=%s)", image.seq)
            return

        try:
            channels = channels_for(image.format.format)
        except ValueError:
            self.buffer.stats.decode_errors += 1
            log.warning("unsupported image format %s", image.format.format)
            return

        try:
            pixels = pixels_from_raw(image.image, width, height, channels)
        except ValueError as exc:
            self.buffer.stats.decode_errors += 1
            log.warning("frame decode failed: %s", exc)
            return

        received_monotonic = time.monotonic()
        received_epoch_ms = time.time() * 1000.0
        if self.clock is not None and image.timestampUs:
            self.clock.add_frame_sample(received_epoch_ms, image.timestampUs / 1000.0)

        self.buffer.push(
            seq=image.seq,
            timestamp_us=image.timestampUs,
            width=width,
            height=height,
            channels=channels,
            pixels=pixels,
            received_monotonic=received_monotonic,
            received_epoch_ms=received_epoch_ms,
        )
