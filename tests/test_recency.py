"""Recency-first onset walk."""
from __future__ import annotations

import numpy as np
import pytest

from testerd.device.frames import Frame
from testerd.motor.recency import RecencyWalker

FRAME_MS = 1000.0 / 30.0


def make_frame(index: int, t_ms: float, square_at: tuple[int, int] | None = None) -> Frame:
    image = np.zeros((270, 480, 3), dtype=np.uint8)
    if square_at is not None:
        x, y = square_at
        image[y - 5 : y + 5, x - 5 : x + 5] = 255
    return Frame(
        index=index,
        seq=index,
        timestamp_us=int(round(t_ms * 1000.0)),
        width=480,
        height=270,
        channels=3,
        pixels=image,
        received_monotonic=t_ms / 1000.0,
    )


def sequence(onset_index: int, count: int = 20) -> list[Frame]:
    frames = []
    for index in range(count):
        square = (240, 135) if index >= onset_index else None
        frames.append(make_frame(index, index * FRAME_MS, square))
    return frames


def test_onset_is_found_at_the_frame_the_change_appears():
    frames = sequence(onset_index=14)
    result = RecencyWalker().find_onset(frames)

    assert result.found
    assert result.reason == "found"
    assert result.index == 5  # newest-first index of frame 14 in a 20-frame window
    assert result.t_ms == pytest.approx(14 * FRAME_MS)
    assert result.compared == 6


def test_walk_is_independent_of_input_order():
    frames = sequence(onset_index=14)
    shuffled = [frames[5], frames[19], frames[0], frames[14], frames[13], frames[1]]
    result = RecencyWalker().find_onset(shuffled)

    assert result.found
    assert result.t_ms == pytest.approx(14 * FRAME_MS)


def test_static_frames_defer():
    result = RecencyWalker().find_onset(sequence(onset_index=999))
    assert result.deferred
    assert result.reason == "no_change"


def test_single_frame_is_not_enough():
    result = RecencyWalker().find_onset([make_frame(0, 0.0)])
    assert result.reason == "too_few_frames"


def test_budget_exhaustion_defers():
    class JumpingClock:
        def __init__(self) -> None:
            self.now = 0.0

        def __call__(self) -> float:
            self.now += 0.010  # 10 ms per call, budget is 8 ms
            return self.now

    result = RecencyWalker(max_budget_ms=8.0, clock=JumpingClock()).find_onset(sequence(14))
    assert result.deferred
    assert result.reason == "budget_exhausted"
    assert result.compared == 0


def test_window_is_bounded():
    frames = sequence(onset_index=2, count=60)  # the change is 58 frames back
    result = RecencyWalker(max_frames=12).find_onset(frames)
    assert result.deferred
    assert result.reason == "no_change"
    assert result.compared == 11


def test_frames_smaller_than_the_grid_are_rejected():
    tiny = Frame(
        index=0,
        seq=0,
        timestamp_us=0,
        width=16,
        height=16,
        channels=3,
        pixels=np.zeros((16, 16, 3), dtype=np.uint8),
        received_monotonic=0.0,
    )
    with pytest.raises(ValueError):
        RecencyWalker().find_onset([tiny, tiny])
