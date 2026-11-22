"""The live view over adb: page, stats, history, scrubbed JPEGs, and click-to-tap."""
from __future__ import annotations

import json
import time
import urllib.request

import numpy as np

from testerd import cli
from testerd.device.adb_device import ScreenInfo
from testerd.live import LiveServer, LiveSession


class FakeDevice:
    serial = "fake-6610"

    def __init__(self) -> None:
        self.taps: list[tuple[int, int]] = []
        self._row = np.tile(np.arange(8, dtype=np.uint8)[None, :, None] * 30, (6, 1, 4))

    def screen_size(self) -> ScreenInfo:
        return ScreenInfo(960, 540, 240)

    def screencap(self) -> np.ndarray:
        time.sleep(0.01)
        return self._row

    def tap(self, x: int, y: int) -> None:
        self.taps.append((int(x), int(y)))


OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _get(url: str, *, timeout: float = 5.0):
    with OPENER.open(url, timeout=timeout) as response:
        return response.status, response.read(), response.headers.get("content-type", "")


def _wait_for_frames(session: LiveSession, count: int = 2, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if len(session.buffer.frames()) >= count:
            return
        time.sleep(0.02)
    raise AssertionError("no frames captured")


def test_live_page_serves_stats_history_scrubbed_frames_and_taps():
    device = FakeDevice()
    session = LiveSession(device, capacity=16, page_width=320).start()
    server = LiveServer(session, port=0).start()
    try:
        _wait_for_frames(session)
        base = server.url

        status, body, kind = _get(base)
        assert status == 200 and "text/html" in kind
        assert b"GameTester live" in body and b"id=slider" in body

        _, payload, _ = _get(base + "stats.json")
        stats = json.loads(payload)
        assert stats["serial"] == "fake-6610"
        assert stats["width"] == 960 and stats["height"] == 540
        assert stats["fps"] > 0
        assert stats["buffered"] >= 1

        _, payload, _ = _get(base + "history.json")
        history = json.loads(payload)["frames"]
        assert history and history[0]["index"] == 0

        _, jpeg, kind = _get(base + "frame.jpg")
        assert kind == "image/jpeg" and jpeg.startswith(b"\xff\xd8")

        _, jpeg_one, _ = _get(base + f"frame.jpg?index={history[0]['index']}")
        assert jpeg_one.startswith(b"\xff\xd8")
        try:
            _get(base + "frame.jpg?index=9999")
            raise AssertionError("a missing frame should be a 404")
        except urllib.error.HTTPError as exc:
            assert exc.code == 404

        request = urllib.request.Request(
            base + "tap",
            data=json.dumps({"fx": 0.5, "fy": 0.5}).encode(),
            headers={"content-type": "application/json"},
            method="POST",
        )
        with OPENER.open(request, timeout=5.0) as response:
            answer = json.loads(response.read())
        assert answer == {"ok": True, "x": 480, "y": 270}
        assert device.taps == [(480, 270)]
    finally:
        server.stop()
        session.stop()


def test_cli_live_runs_for_a_bounded_time(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_adb_device", lambda _args: FakeDevice())

    assert cli.main(["live", "--seconds", "0.4", "--port", "0"]) == 0
    out = capsys.readouterr().out
    assert "live: http://127.0.0.1:" in out
    assert "frame(s)" in out
