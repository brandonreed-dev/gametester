"""Synthetic runs for the four checks: one clean case and one per failure mode.

These are fixtures, not simulations: each builds exactly the `RunData` a real run would hand the
oracles, so the checks can be exercised (and demonstrated with `testerd sim-checks`) without a device.
"""
from __future__ import annotations

import numpy as np

from ..device.frames import Frame
from .checks import evaluate_checks
from .recorder import RunData, RunRecorder
from .results import FAIL, INCONCLUSIVE, PASS, Verdict

GOLDEN = "goldens/level_01_hud.png"
WIDTH = 480
HEIGHT = 270

CHECKS_SPEC = [
    {"crash_free": {"patterns": ["FATAL EXCEPTION", "ANR in"]}},
    {"perf": {"metric": "frame_time_p95_ms", "max": 22.0}},
    {"invariant": {"no_state_change_timeout_s": 20}},
    {"visual": {"golden": GOLDEN, "tolerance": 0.02}},
]

CASES = ("clean", "crash", "softlock", "slow", "golden_drift", "no_data")


def _gray_frame(gray: np.ndarray) -> Frame:
    rgb = np.stack([gray, gray, gray], axis=-1)
    return Frame(
        index=0,
        seq=0,
        timestamp_us=0,
        width=gray.shape[1],
        height=gray.shape[0],
        channels=3,
        pixels=rgb.astype(np.uint8).copy(),
        received_monotonic=0.0,
    )


def _golden() -> np.ndarray:
    gray = np.zeros((HEIGHT, WIDTH), dtype=np.uint8)
    gray[200:220, 40:120] = 255  # an HP bar
    gray[10:40, 400:470] = 200  # a timer
    return gray


def _clean_recorder(duration_ms: float = 40_000.0) -> RunRecorder:
    recorder = RunRecorder()
    for index in range(200):
        recorder.log(f"I ActivityManager: frame {index} rendered")
    for index in range(120):
        recorder.metric("frame_time_p95_ms", 14.0 + (index % 5))
    for step, t_ms in enumerate(range(0, int(duration_ms) + 1, 2_000)):
        recorder.state(float(t_ms), f"scene_{step % 3}")
    recorder.capture(GOLDEN, _gray_frame(_golden()))
    recorder.golden(GOLDEN, _golden())
    return recorder


def build_case(name: str) -> tuple[list[dict], RunData, str]:
    if name not in CASES:
        raise ValueError(f"unknown case {name!r}; known: {list(CASES)}")

    if name == "no_data":
        return list(CHECKS_SPEC), RunData(), INCONCLUSIVE

    recorder = _clean_recorder()
    expected = PASS

    if name == "crash":
        recorder.log("E AndroidRuntime: FATAL EXCEPTION: main")
        recorder.log("E AndroidRuntime: Process: com.example.game, PID: 4242")
        expected = FAIL
    elif name == "softlock":
        recorder = RunRecorder()
        for index in range(50):
            recorder.log(f"I ActivityManager: frame {index} rendered")
        for index in range(30):
            recorder.metric("frame_time_p95_ms", 16.0)
        recorder.state(0.0, "level_1_hud")
        recorder.state(5_000.0, "level_1_hud_paused")
        recorder.capture(GOLDEN, _gray_frame(_golden()))
        recorder.golden(GOLDEN, _golden())
        # 60 s run, last transition at 5 s: 55 s without a state change.
        return list(CHECKS_SPEC), recorder.to_data(duration_ms=60_000.0), FAIL
    elif name == "slow":
        recorder = _clean_recorder()
        for index in range(120):
            recorder.metric("frame_time_p95_ms", 30.0 + (index % 4))
        expected = FAIL
    elif name == "golden_drift":
        drifted = _golden().copy()
        drifted[0:80, :] = 255  # a banner covered the top third
        recorder.capture(GOLDEN, _gray_frame(drifted))
        expected = FAIL

    return list(CHECKS_SPEC), recorder.to_data(duration_ms=40_000.0), expected


def run_case(name: str) -> tuple[Verdict, str]:
    specs, data, expected = build_case(name)
    return evaluate_checks(specs, data), expected
