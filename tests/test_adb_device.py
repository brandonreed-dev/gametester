"""The adb path: raw screencap decoding, accessibility targets, the pump, and the functional gate."""
from __future__ import annotations

import struct

import numpy as np
import pytest

from testerd import cli
from testerd.device.adb_device import (
    AdbDevice,
    AdbError,
    AdbFramePump,
    parse_clickable,
    parse_raw_screencap,
)
from testerd.device.adb_doctor import AdbDoctor, frame_delta
from testerd.device.frames import FrameRingBuffer

XML = """<?xml version='1.0' encoding='UTF-8'?>
<hierarchy rotation="0">
<node text="" class="android.widget.FrameLayout" clickable="false" bounds="[0,0][960,540]">
<node text="Network &amp; internet" class="android.widget.LinearLayout" clickable="true" enabled="true" bounds="[134,152][825,250]"/>
<node text="Connected devices" class="android.widget.LinearLayout" clickable="true" enabled="true" bounds="[134,253][825,363]"/>
<node text="Disabled row" class="android.widget.LinearLayout" clickable="true" enabled="false" bounds="[134,366][825,410]"/>
<node text="Not clickable" class="android.widget.TextView" clickable="false" bounds="[134,420][825,470]"/>
</node></hierarchy>"""


def _payload(width: int, height: int, image_format: int = 1, header: int = 16) -> bytes:
    values = [width, height, image_format] + ([1] if header == 16 else [])
    preamble = struct.pack(f"<{len(values)}I", *values)
    pixels = bytes((index * 7) % 256 for index in range(width * height * 4))
    return preamble + pixels


def test_raw_screencap_decodes_both_header_lengths():
    sixteen = parse_raw_screencap(_payload(3, 2, header=16))
    twelve = parse_raw_screencap(_payload(3, 2, header=12))

    assert sixteen.shape == (2, 3, 4)
    assert twelve.shape == (2, 3, 4)
    assert np.array_equal(sixteen, twelve)


def test_raw_screencap_forces_opaque_alpha_for_rgbx():
    frame = parse_raw_screencap(_payload(2, 2, image_format=2))

    assert (frame[..., 3] == 255).all()


def test_raw_screencap_rejects_an_unknown_format_and_a_truncated_payload():
    with pytest.raises(AdbError, match="unsupported screencap format 3"):
        parse_raw_screencap(_payload(2, 2, image_format=3))
    with pytest.raises(AdbError, match="unrecognised screencap payload"):
        parse_raw_screencap(_payload(4, 4)[:-8])


def test_clickable_nodes_carry_bounds_and_centres():
    nodes = parse_clickable(XML)

    assert [node.text for node in nodes] == ["Network &amp; internet", "Connected devices"]
    assert nodes[0].bounds == (134, 152, 825, 250)
    assert nodes[0].center == (479, 201)
    assert all(node.area > 0 for node in nodes)


def test_frame_delta_is_zero_for_identical_frames_and_large_for_a_flip():
    frame = parse_raw_screencap(_payload(4, 4))

    assert frame_delta(frame, frame) == 0.0
    assert frame_delta(frame, 255 - frame) > 100.0



class FakeAdbDevice:
    def __init__(self, *, change: bool = True, blank: bool = False) -> None:
        self.change = change
        self.blank = blank
        self.serial = "fake-5554"
        self.taps: list[tuple[float, float]] = []
        self.keys: list[str] = []
        self._tapped = False
        self.base = (
            np.zeros((6, 8, 4), np.uint8)
            if blank
            else np.tile(np.arange(8, dtype=np.uint8)[None, :, None] * 20, (6, 1, 4))
        )

    def state(self) -> str:
        return "device"

    def prop(self, name: str) -> str:
        return {
            "sys.boot_completed": "1",
            "ro.build.version.release": "16",
            "ro.build.version.sdk": "36",
        }.get(name, "")

    def screen_size(self):
        from testerd.device.adb_device import ScreenInfo

        return ScreenInfo(960, 540, 240)

    def screencap(self):
        if self._tapped and self.change:
            return np.ascontiguousarray(255 - self.base)
        return self.base

    def start_settings(self) -> None:
        pass

    def dump_ui(self) -> str:
        return XML

    def stop_settings(self) -> None:
        pass

    def tap(self, x: float, y: float) -> None:
        self.taps.append((x, y))
        self._tapped = True

    def key(self, code: str) -> None:
        self.keys.append(code)


def test_doctor_passes_when_frames_are_real_and_a_tap_changes_them():
    device = FakeAdbDevice()
    report = AdbDoctor(device, capture_seconds=0.25, settle_s=0.0, tap_timeout_s=1.0).run()

    assert report.ok is True
    assert device.taps == [(479, 201)]
    assert "KEYCODE_HOME" in device.keys
    page = report.render()
    assert "RESULT: FUNCTIONAL" in page
    assert "55 fps" in page


def test_doctor_fails_a_blank_screen_and_a_tap_with_no_consequence():
    blank = AdbDoctor(FakeAdbDevice(blank=True), capture_seconds=0.25, settle_s=0.0).run()
    assert blank.ok is False
    assert "luminance std" in blank.render()

    stubborn = AdbDoctor(
        FakeAdbDevice(change=False), capture_seconds=0.25, settle_s=0.0, tap_timeout_s=0.4
    ).run()
    assert stubborn.ok is False
    tap = next(check for check in stubborn.checks if check.name == "tap")
    assert tap.ok is False
    assert "threshold" in tap.detail


def test_pump_pushes_frames_into_the_same_ring_buffer():
    import time

    device = FakeAdbDevice()
    buffer = FrameRingBuffer(capacity=8)
    pump = AdbFramePump(device, buffer).start()
    try:
        for _ in range(50):
            if pump.frames >= 2:
                break
            time.sleep(0.02)
    finally:
        pump.stop()

    assert pump.frames >= 1
    latest = buffer.latest()
    assert latest is not None
    assert latest.width == 8 and latest.height == 6
    assert pump.as_dict()["fps"] > 0


def test_cli_adb_doctor_and_capture(monkeypatch, tmp_path, capsys):
    device = FakeAdbDevice()
    monkeypatch.setattr(cli, "_adb_device", lambda _args: device)

    assert cli.main(["adb-doctor", "--seconds", "0.25", "--json"]) == 0
    assert '"ok": true' in capsys.readouterr().out

    out = tmp_path / "frames"
    assert cli.main(["capture-adb", "--seconds", "0.3", "--out", str(out)]) == 0
    manifest = (out / "manifest.json").read_text(encoding="utf-8")
    assert '"frames":' in manifest
    assert list(out.glob("frame_*.png"))
    assert list(out.glob("frame_*.npy"))
