"""Smoke gate: prove a target can boot, render, accept a tap and show the change.

This is the check that must pass before any run, and it is deliberately brutal: a black frame,
a frozen screen, or a tap with no visible consequence is a failure, not a warning.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import grpc
import numpy as np

from .capture import FrameStream
from .frames import Frame, FrameRingBuffer
from .grpc_client import EmulatorClient
from .input import TouchInjector


def describe_error(exc: BaseException) -> str:
    """Render an exception for a report line without dumping a protobuf repr."""
    if isinstance(exc, grpc.RpcError):
        return f"{exc.code()}: {exc.details()}"
    return str(exc)


@dataclass
class CheckResult:
    name: str
    ok: bool
    detail: str = ""


@dataclass
class DoctorReport:
    checks: list[CheckResult] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(check.ok for check in self.checks)

    def add(self, name: str, ok: bool, detail: str = "") -> None:
        self.checks.append(CheckResult(name, ok, detail))

    def render(self) -> str:
        lines = []
        for check in self.checks:
            mark = "PASS" if check.ok else "FAIL"
            suffix = f"  ({check.detail})" if check.detail else ""
            lines.append(f"[{mark}] {check.name}{suffix}")
        lines.append("")
        lines.append("RESULT: PASS" if self.ok else "RESULT: FAIL")
        return "\n".join(lines)

    def as_dict(self) -> dict:
        return {
            "ok": self.ok,
            "checks": [{"name": c.name, "ok": c.ok, "detail": c.detail} for c in self.checks],
        }


def frame_delta(a: Frame, b: Frame) -> float:
    """Mean absolute luminance difference between two frames, 0..255."""
    if a.shape != b.shape:
        return 255.0
    ga = a.gray().astype(np.float32)
    gb = b.gray().astype(np.float32)
    return float(np.abs(ga - gb).mean())


class Doctor:
    def __init__(
        self,
        client: EmulatorClient,
        *,
        boot_timeout_s: float = 120.0,
        frame_count: int = 30,
        blank_std_threshold: float = 2.0,
        tap_delta_threshold: float = 1.0,
        tap_response_window_s: float = 2.5,
    ) -> None:
        self.client = client
        self.boot_timeout_s = boot_timeout_s
        self.frame_count = frame_count
        self.blank_std_threshold = blank_std_threshold
        self.tap_delta_threshold = tap_delta_threshold
        self.tap_response_window_s = tap_response_window_s

    def run(self) -> DoctorReport:
        """Run every check in order; stop early when a prerequisite fails."""
        report = DoctorReport()

        try:
            status = self.client.status()
            report.add("gRPC status", True, f"version={status.version} uptime={status.uptime}ms")
        except Exception as exc:  # noqa: BLE001
            report.add("gRPC status", False, describe_error(exc))
            return report

        deadline = time.monotonic() + self.boot_timeout_s
        booted = bool(status.booted)
        while not booted and time.monotonic() < deadline:
            time.sleep(1.0)
            try:
                booted = bool(self.client.status().booted)
            except Exception:  # noqa: BLE001
                continue
        report.add("device booted", booted, "" if booted else f"timeout {self.boot_timeout_s:.0f}s")
        if not booted:
            return report

        buffer = FrameRingBuffer(capacity=max(60, self.frame_count * 2))
        stream = FrameStream(self.client, buffer).start()
        try:
            frames = self._collect(buffer, self.frame_count)
            report.add(
                "frame capture",
                len(frames) >= self.frame_count,
                f"{len(frames)}/{self.frame_count} frames",
            )
            if len(frames) < self.frame_count:
                return report

            stds = [float(frame.gray().std()) for frame in frames]
            median_std = float(np.median(stds))
            report.add(
                "renders content",
                median_std > self.blank_std_threshold,
                f"luminance std {median_std:.2f} (threshold {self.blank_std_threshold})",
            )

            stamps = [frame.timestamp_us for frame in frames if frame.timestamp_us]
            monotonic = all(b >= a for a, b in zip(stamps, stamps[1:]))
            report.add(
                "frame timestamps",
                len(stamps) >= 2 and monotonic,
                f"{len(stamps)} timestamps",
            )

            # A centre tap is the obvious probe, but a menu may have dead space there.
            # Try a few plausible points before declaring the target unresponsive.
            baseline = frames[-1]
            changed: Frame | None = None
            injector = TouchInjector(self.client)
            try:
                for fx, fy in ((0.5, 0.5), (0.5, 0.82), (0.5, 0.22)):
                    injector.tap(baseline.width * fx, baseline.height * fy, hold_ms=80)
                    changed = self._await_change(buffer, baseline, self.tap_response_window_s)
                    if changed is not None:
                        break
            finally:
                injector.release_all()

            if changed is None:
                report.add("tap response", False, "no visual change within window")
            else:
                delta = frame_delta(baseline, changed)
                report.add(
                    "tap response",
                    delta >= self.tap_delta_threshold,
                    f"delta {delta:.2f} after {changed.index - baseline.index} frames",
                )
        finally:
            stream.stop()

        report.add("capture stats", True, str(buffer.stats.as_dict()))
        return report

    @staticmethod
    def _collect(buffer: FrameRingBuffer, count: int, timeout_s: float = 10.0) -> list[Frame]:
        deadline = time.monotonic() + timeout_s
        last_index = None
        frames: list[Frame] = []
        while len(frames) < count and time.monotonic() < deadline:
            frame = buffer.wait_for_new(last_index, timeout=0.5)
            if frame is not None:
                frames.append(frame)
                last_index = frame.index
        return frames

    def _await_change(self, buffer: FrameRingBuffer, before: Frame, window_s: float) -> Frame | None:
        deadline = time.monotonic() + window_s
        last_index = before.index
        while time.monotonic() < deadline:
            frame = buffer.wait_for_new(last_index, timeout=0.3)
            if frame is None:
                continue
            last_index = frame.index
            if frame_delta(before, frame) >= self.tap_delta_threshold:
                return frame
        return None
