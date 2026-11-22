"""Live conformance run: device + telemetry + perception, then the checklist.

The runner is deliberately thin. Everything that can be wrong is expressed as a pure check over a
`Capture`, so the same suite can later run against a recorded session with no device attached.
"""
from __future__ import annotations

import time

from ..device.capture import FrameStream
from ..device.clock import ClockModel
from ..device.frames import Frame, FrameRingBuffer
from ..device.grpc_client import EmulatorClient
from ..device.input import TouchInjector
from ..perception.pipeline import PerceptionPipeline
from ..telemetry.ingest import TelemetryIngest
from .checks import Capture, ConformanceReport, Expectations, TapRecord, VisionSample, run_checks


class ConformanceRunner:
    def __init__(
        self,
        client: EmulatorClient,
        expectations: Expectations | None = None,
        *,
        udp_port: int = 9871,
        tcp_port: int = 9872,
        capture_width: int = 480,
        max_frames: int = 900,
        tap_pointer: int = 7,
        tap_hold_ms: float = 70.0,
    ) -> None:
        self.client = client
        self.expectations = expectations or Expectations()
        self.udp_port = udp_port
        self.tcp_port = tcp_port
        self.capture_width = capture_width
        self.max_frames = max_frames
        self.tap_pointer = tap_pointer
        self.tap_hold_ms = tap_hold_ms

    def run(self, duration_s: float = 12.0, tap_at_fraction: float = 0.4) -> ConformanceReport:
        ingest = TelemetryIngest(udp_port=self.udp_port, tcp_port=self.tcp_port).start()
        buffer = FrameRingBuffer(capacity=240)
        clock = ClockModel()
        pipeline = PerceptionPipeline()

        frames: list[Frame] = []
        vision: list[VisionSample] = []
        taps: list[TapRecord] = []

        started = time.monotonic()
        stream = FrameStream(self.client, buffer, clock=clock, width=self.capture_width).start()
        try:
            hello = ingest.wait_for("hello", timeout=min(10.0, max(2.0, duration_s)))
            capabilities = ingest.wait_for("capabilities", timeout=3.0) if hello else None
            display = capabilities.display if capabilities is not None else None
            tap_point = (display[0] * 0.5, display[1] * 0.7) if display else None

            deadline = started + duration_s
            tap_at = started + duration_s * tap_at_fraction
            last_index = None
            tapped = False

            while time.monotonic() < deadline:
                frame = buffer.wait_for_new(last_index, timeout=0.2)
                if frame is not None:
                    last_index = frame.index
                    if len(frames) < self.max_frames:
                        frames.append(frame)

                    result = pipeline.process(frame)
                    confirmed = [track for track in result.tracks if track.confirmed]
                    if confirmed:
                        target = max(confirmed, key=lambda track: track.radius)
                        vision.append(
                            VisionSample(frame.received_epoch_ms, target.x, target.y)
                        )

                if not tapped and tap_point is not None and time.monotonic() >= tap_at:
                    self._tap(tap_point, taps)
                    tapped = True
        finally:
            stream.stop()
            ingest.stop()

        capture = Capture(
            messages=ingest.snapshot(),
            frames=frames,
            vision=vision,
            taps=taps,
            ingest_stats=ingest.stats(),
        )
        report = run_checks(capture, self.expectations)
        report.stats["duration_s"] = round(time.monotonic() - started, 2)
        report.stats["tapped"] = bool(taps)
        return report

    def _tap(self, point: tuple[float, float], taps: list[TapRecord]) -> None:
        x, y = point
        injector = TouchInjector(self.client)
        sent_monotonic = time.monotonic()
        sent_epoch_ms = time.time() * 1000.0

        try:
            injector.press(x, y, pointer_id=self.tap_pointer)
            time.sleep(self.tap_hold_ms / 1000.0)
        finally:
            injector.release(self.tap_pointer)

        taps.append(TapRecord(self.tap_pointer, x, y, sent_monotonic, sent_epoch_ms))
