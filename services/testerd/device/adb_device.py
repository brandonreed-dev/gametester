"""adb backend: raw screencap frames and input for targets that have no emulator gRPC.

BlueStacks, LDPlayer and physical phones speak adb, not the emulator controller. This module is the
minimal, honest bridge: `screencap` without `-p` returns a 12- or 16-byte header plus RGBA bytes
(measured: 960x540x4 in 450 ms, ~2.2 fps), and `input` injects taps at ~730 ms per call. That is
enough to walk screens, verify that a tap changes them, and collect real frames; it is not enough for
the reflex loop, and the doctor says so rather than averaging the gap away.
"""
from __future__ import annotations

import re
import subprocess
import threading
import time
from dataclasses import dataclass

import numpy as np

from .frames import FrameRingBuffer

FORMAT_RGBA_8888 = 1
FORMAT_RGBX_8888 = 2
HEADER_SIZES = (16, 12)
BOUNDS = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")


class AdbError(RuntimeError):
    """The target answered, but not in a shape the harness understands."""


def parse_raw_screencap(payload: bytes) -> np.ndarray:
    """Decode `screencap` without `-p`: uint32 width, height, format, [colorspace], then RGBA."""
    for header in HEADER_SIZES:
        if len(payload) < header + 4:
            continue
        width, height, image_format = np.frombuffer(payload[:12], dtype="<u4")[:3]
        width, height, image_format = int(width), int(height), int(image_format)
        if width <= 0 or height <= 0:
            continue
        if len(payload) - header != width * height * 4:
            continue
        if image_format not in (FORMAT_RGBA_8888, FORMAT_RGBX_8888):
            raise AdbError(f"unsupported screencap format {image_format} ({width}x{height})")
        pixels = np.frombuffer(payload, dtype=np.uint8, count=width * height * 4, offset=header)
        pixels = pixels.reshape(height, width, 4)
        if image_format == FORMAT_RGBX_8888:
            pixels = np.dstack([pixels[..., :3], np.full((height, width, 1), 255, np.uint8)])
        return np.ascontiguousarray(pixels)
    width, height = np.frombuffer(payload[:8], dtype="<u4")[:2] if len(payload) >= 8 else (0, 0)
    raise AdbError(
        f"unrecognised screencap payload: {len(payload)} bytes, header says {int(width)}x{int(height)}"
    )


@dataclass(frozen=True)
class ScreenInfo:
    width: int
    height: int
    density: int = 0

    def as_dict(self) -> dict:
        return {"width": self.width, "height": self.height, "density": self.density}


@dataclass(frozen=True)
class Node:
    bounds: tuple[int, int, int, int]
    text: str = ""
    description: str = ""
    klass: str = ""

    @property
    def center(self) -> tuple[int, int]:
        x0, y0, x1, y1 = self.bounds
        return ((x0 + x1) // 2, (y0 + y1) // 2)

    @property
    def area(self) -> int:
        x0, y0, x1, y1 = self.bounds
        return max(0, x1 - x0) * max(0, y1 - y0)


def parse_clickable(xml: str) -> tuple[Node, ...]:
    """Clickable, enabled nodes with real bounds, in document order."""
    nodes = []
    for tag in re.findall(r"<node[^>]*>", xml):
        if 'clickable="true"' not in tag or 'enabled="false"' in tag:
            continue
        match = BOUNDS.search(tag)
        if not match:
            continue
        x0, y0, x1, y1 = (int(value) for value in match.groups())
        if x1 <= x0 or y1 <= y0:
            continue
        text = re.search(r'text="([^"]*)"', tag)
        description = re.search(r'content-desc="([^"]*)"', tag)
        klass = re.search(r'class="([^"]*)"', tag)
        nodes.append(
            Node(
                (x0, y0, x1, y1),
                text=text.group(1) if text else "",
                description=description.group(1) if description else "",
                klass=klass.group(1) if klass else "",
            )
        )
    return tuple(nodes)


class AdbDevice:
    """One serial, one adb binary, no daemon of its own."""

    def __init__(
        self, adb_path: str, serial: str, *, timeout: float = 20.0, run=subprocess.run
    ) -> None:
        self.adb_path = adb_path
        self.serial = serial
        self.timeout = float(timeout)
        self._run = run

    def _invoke(self, *args: str, timeout: float | None = None) -> bytes:
        completed = self._run(
            [self.adb_path, "-s", self.serial, *args],
            capture_output=True,
            timeout=self.timeout if timeout is None else timeout,
        )
        if completed.returncode != 0:
            message = (
                (completed.stderr or completed.stdout or b"").decode("utf-8", "replace").strip()
            )
            raise AdbError(message or f"adb {' '.join(args)} exited {completed.returncode}")
        return completed.stdout or b""

    def shell(self, *args: str, timeout: float | None = None) -> str:
        return self._invoke("shell", *args, timeout=timeout).decode("utf-8", "replace")

    def screencap(self) -> np.ndarray:
        return parse_raw_screencap(self._invoke("exec-out", "screencap", timeout=25.0))

    def screen_size(self) -> ScreenInfo:
        width = height = density = 0
        for line in self.shell("wm", "size").splitlines():
            match = re.search(r"(\d+)x(\d+)", line)
            if match:
                width, height = int(match.group(1)), int(match.group(2))
        for line in self.shell("wm", "density").splitlines():
            match = re.search(r"(\d+)", line)
            if match:
                density = int(match.group(1))
        if not (width and height):
            raise AdbError("wm size returned no dimensions")
        return ScreenInfo(width, height, density)

    def state(self) -> str:
        return self._invoke("get-state").decode("utf-8", "replace").strip()

    def prop(self, name: str) -> str:
        return self.shell("getprop", name).strip()

    def tap(self, x: float, y: float) -> None:
        self.shell("input", "tap", str(int(x)), str(int(y)))

    def swipe(
        self, x0: float, y0: float, x1: float, y1: float, duration_ms: int = 120
    ) -> None:
        self.shell(
            "input",
            "swipe",
            str(int(x0)),
            str(int(y0)),
            str(int(x1)),
            str(int(y1)),
            str(int(duration_ms)),
        )

    def key(self, code: str) -> None:
        self.shell("input", "keyevent", code)

    def start_settings(self) -> None:
        self.shell("am", "start", "-a", "android.settings.SETTINGS")

    def stop_settings(self) -> None:
        self.shell("am", "force-stop", "com.android.settings")

    def dump_ui(self) -> str:
        self.shell("uiautomator", "dump", "/sdcard/gametester-window.xml")
        return self._invoke("exec-out", "cat", "/sdcard/gametester-window.xml").decode(
            "utf-8", "replace"
        )




class AdbFramePump:
    """Capture loop on a daemon thread; frames land in the same ring buffer as the gRPC path."""

    def __init__(
        self, device: AdbDevice, buffer: FrameRingBuffer, *, name: str = "adb-capture"
    ) -> None:
        self.device = device
        self.buffer = buffer
        self.name = name
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._seq = 0
        self.frames = 0
        self.errors = 0
        self.last_error: str = ""
        self.started = 0.0
        self.finished = 0.0

    def start(self) -> "AdbFramePump":
        if self._thread and self._thread.is_alive():
            return self
        self._stop.clear()
        self.started = time.monotonic()
        self.finished = 0.0
        self._thread = threading.Thread(target=self._run, name=self.name, daemon=True)
        self._thread.start()
        return self

    def stop(self, timeout: float = 5.0) -> "AdbFramePump":
        self._stop.set()
        if self._thread:
            self._thread.join(timeout)
            self._thread = None
        self.finished = time.monotonic()
        return self

    @property
    def elapsed(self) -> float:
        end = self.finished or time.monotonic()
        return max(1e-6, end - self.started) if self.started else 0.0

    @property
    def fps(self) -> float:
        return self.frames / self.elapsed if self.started and self.elapsed else 0.0

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                pixels = self.device.screencap()
            except (AdbError, OSError, subprocess.SubprocessError) as exc:
                self.errors += 1
                self.last_error = str(exc)
                time.sleep(0.2)
                continue
            height, width = pixels.shape[:2]
            self.buffer.push(
                seq=self._seq,
                timestamp_us=int(time.time() * 1e6),
                width=width,
                height=height,
                channels=4,
                pixels=pixels,
                received_monotonic=time.monotonic(),
                received_epoch_ms=time.time() * 1000.0,
            )
            self._seq += 1
            self.frames += 1

    def as_dict(self) -> dict:
        return {
            "frames": self.frames,
            "errors": self.errors,
            "last_error": self.last_error,
            "seconds": round(self.elapsed, 3),
            "fps": round(self.fps, 2),
        }
