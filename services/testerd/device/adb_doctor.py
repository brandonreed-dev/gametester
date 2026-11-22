"""Functional gate for adb-only targets: can the harness see the screen and move it?

This is deliberately *not* called `doctor`. The emulator doctor gates P0 against MMAP capture and a
55 fps budget; adb screencap measures ~2.2 fps here and cannot pass that gate, no matter how healthy
the emulator is. This report proves the functional path — target online, booted, frames non-blank,
a tap on a real accessibility node changes the screen — and prints the fps gap as a finding.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

import numpy as np

from .adb_device import AdbDevice, AdbError, AdbFramePump, Node, ScreenInfo, parse_clickable
from .frames import FrameRingBuffer


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool | None
    detail: str = ""

    def render(self) -> str:
        mark = "INFO" if self.ok is None else ("PASS" if self.ok else "FAIL")
        suffix = f"  ({self.detail})" if self.detail else ""
        return f"[{mark}] {self.name}{suffix}"

    def as_dict(self) -> dict:
        return {"name": self.name, "ok": self.ok, "detail": self.detail}


def frame_delta(a: np.ndarray, b: np.ndarray) -> float:
    """Mean absolute luminance difference between two RGBA frames."""
    if a.shape != b.shape:
        return 255.0
    ga = a[..., :3].astype(np.float32).mean(axis=2)
    gb = b[..., :3].astype(np.float32).mean(axis=2)
    return float(np.abs(ga - gb).mean())


class AdbDoctor:
    def __init__(
        self,
        device: AdbDevice,
        *,
        capture_seconds: float = 5.0,
        min_fps: float | None = None,
        tap_timeout_s: float = 6.0,
        blank_std_threshold: float = 2.0,
        tap_delta_threshold: float = 1.0,
        settle_s: float = 2.0,
    ) -> None:
        self.device = device
        self.capture_seconds = float(capture_seconds)
        self.min_fps = min_fps
        self.tap_timeout_s = float(tap_timeout_s)
        self.blank_std_threshold = float(blank_std_threshold)
        self.tap_delta_threshold = float(tap_delta_threshold)
        self.settle_s = float(settle_s)


    def run(self) -> "AdbDoctorReport":
        report = AdbDoctorReport()
        try:
            state = self.device.state()
        except (AdbError, OSError) as exc:
            report.checks.append(Check("target", False, str(exc)))
            return report
        report.checks.append(Check("target", state == "device", state or "empty state"))
        if state != "device":
            return report

        booted = self.device.prop("sys.boot_completed") == "1"
        release = self.device.prop("ro.build.version.release")
        api = self.device.prop("ro.build.version.sdk")
        report.checks.append(
            Check(
                "boot",
                booted,
                f"Android {release} (API {api})" if booted else "sys.boot_completed is not 1",
            )
        )
        if not booted:
            return report

        try:
            report.screen = self.device.screen_size()
            screen_detail = (
                f"{report.screen.width}x{report.screen.height} @ {report.screen.density} dpi"
            )
            report.checks.append(Check("screen", True, screen_detail))
        except (AdbError, OSError) as exc:
            report.checks.append(Check("screen", False, str(exc)))
            return report

        buffer = FrameRingBuffer(capacity=64)
        pump = AdbFramePump(self.device, buffer).start()
        try:
            deadline = time.monotonic() + self.capture_seconds
            while time.monotonic() < deadline:
                time.sleep(0.1)
        finally:
            pump.stop()
        report.pump = pump

        latest = buffer.latest()
        luminance_std = float(latest.gray().std()) if latest is not None else 0.0
        captured = pump.frames >= 2 and latest is not None
        report.checks.append(
            Check(
                "capture",
                captured and luminance_std >= self.blank_std_threshold,
                (
                    f"{pump.frames} frame(s) in {pump.elapsed:.1f}s · {pump.fps:.2f} fps · "
                    f"luminance std {luminance_std:.1f}"
                    if pump.frames
                    else (pump.last_error or "no frames")
                ),
            )
        )
        budget_detail = (
            f"{pump.fps:.2f} fps vs the P0 budget of 55 fps — adb screencap cannot meet it"
        )
        if self.min_fps is None:
            report.checks.append(Check("fps budget", None, budget_detail + "; gRPC/MMAP path only"))
        else:
            report.checks.append(
                Check(
                    "fps budget",
                    pump.fps >= self.min_fps,
                    f"{pump.fps:.2f} fps vs the requested {self.min_fps:.1f} fps · P0 wants 55 fps",
                )
            )

        report.checks.append(self._tap_check(report.screen))
        return report

    def _tap_check(self, screen: ScreenInfo) -> Check:
        try:
            self.device.start_settings()
            time.sleep(self.settle_s)
            nodes = [
                node
                for node in parse_clickable(self.device.dump_ui())
                if node.area < 0.6 * screen.width * screen.height
            ]
        except (AdbError, OSError) as exc:
            return Check("tap", False, f"could not open and dump Settings: {exc}")

        if not nodes:
            return Check("tap", False, "Settings exposed no clickable node to tap")
        target: Node = nodes[0]
        try:
            before = self.device.screencap()
            started = time.monotonic()
            self.device.tap(*target.center)
            delta = 0.0
            deadline = started + self.tap_timeout_s
            while time.monotonic() < deadline:
                after = self.device.screencap()
                delta = frame_delta(before, after)
                if delta > self.tap_delta_threshold:
                    break
            latency_ms = (time.monotonic() - started) * 1000.0
        finally:
            try:
                self.device.key("KEYCODE_HOME")
                self.device.stop_settings()
            except (AdbError, OSError):
                pass

        label = target.text or target.description or target.klass.split(".")[-1] or "node"
        detail = f"tapped {label!r} at {target.center} · delta {delta:.2f} · {latency_ms:.0f} ms"
        if delta <= self.tap_delta_threshold:
            detail += f" (threshold {self.tap_delta_threshold:.1f})"
        return Check("tap", delta > self.tap_delta_threshold, detail)


class AdbDoctorReport:
    def __init__(self) -> None:
        self.checks: list[Check] = []
        self.screen: ScreenInfo | None = None
        self.pump: AdbFramePump | None = None

    @property
    def ok(self) -> bool:
        return all(check.ok for check in self.checks if check.ok is not None)

    def render(self) -> str:
        lines = [check.render() for check in self.checks]
        lines.append("")
        lines.append("RESULT: FUNCTIONAL" if self.ok else "RESULT: FAIL")
        if self.ok:
            lines.append(
                "note: interactive path only; P0's 55 fps gate needs an emulator started with -grpc"
            )
        return "\n".join(lines)

    def as_dict(self) -> dict:
        return {
            "ok": self.ok,
            "screen": self.screen.as_dict() if self.screen else None,
            "pump": self.pump.as_dict() if self.pump else None,
            "checks": [check.as_dict() for check in self.checks],
        }

