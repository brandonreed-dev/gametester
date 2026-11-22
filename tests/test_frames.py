"""Unit tests for frame decoding and the ring buffer."""
from __future__ import annotations

import numpy as np
import pytest

from testerd.device.frames import FrameRingBuffer, pixels_from_raw


def test_pixels_are_flipped_to_top_down():
    # Two rows of a 1x2 RGBA image: bottom row is bright, top row is dark in the raw buffer.
    bottom = bytes([255, 255, 255, 255])
    top = bytes([0, 0, 0, 255])
    raw = bottom + top

    px = pixels_from_raw(raw, width=1, height=2, channels=4)

    assert px.shape == (2, 1, 4)
    assert px[0, 0, 0] == 0, "first decoded row must be the top of the screen"
    assert px[1, 0, 0] == 255


def test_pixels_validation():
    with pytest.raises(ValueError):
        pixels_from_raw(b"\x00" * 7, width=2, height=2, channels=4)
    with pytest.raises(ValueError):
        pixels_from_raw(b"\x00" * 16, width=0, height=2, channels=4)
    with pytest.raises(ValueError):
        pixels_from_raw(b"\x00" * 8, width=2, height=2, channels=2)


def test_ring_buffer_tracks_sequence_gaps_and_overwrites():
    buffer = FrameRingBuffer(capacity=2)
    frame = np.zeros((2, 2, 4), dtype=np.uint8)

    buffer.push(seq=0, timestamp_us=1000, width=2, height=2, channels=4, pixels=frame)
    buffer.push(seq=3, timestamp_us=2000, width=2, height=2, channels=4, pixels=frame)
    buffer.push(seq=5, timestamp_us=3000, width=2, height=2, channels=4, pixels=frame)

    assert buffer.stats.received == 3
    assert buffer.stats.seq_gaps == 2
    assert buffer.stats.seq_missing == 3  # frames 1, 2 and 4
    assert buffer.stats.overwritten == 1
    assert len(buffer) == 2
    assert buffer.latest().seq == 5
    assert buffer.latest().index == 2


def test_wait_for_new_returns_none_on_timeout():
    buffer = FrameRingBuffer(capacity=4)
    assert buffer.wait_for_new(after_index=None, timeout=0.05) is None


def test_snapshot_returns_oldest_to_newest():
    buffer = FrameRingBuffer(capacity=8)
    frame = np.zeros((1, 1, 4), dtype=np.uint8)
    for seq in range(4):
        buffer.push(seq=seq, timestamp_us=seq, width=1, height=1, channels=4, pixels=frame)

    assert [f.seq for f in buffer.snapshot()] == [0, 1, 2, 3]
    assert [f.seq for f in buffer.snapshot(2)] == [2, 3]


def test_gray_handles_rgba():
    buffer = FrameRingBuffer(capacity=2)
    pixels = np.array([[[255, 0, 0, 255], [0, 255, 0, 255]]], dtype=np.uint8)
    frame = buffer.push(
        seq=0, timestamp_us=0, width=2, height=1, channels=4, pixels=pixels
    )

    gray = frame.gray()
    assert gray.shape == (1, 2)
    assert gray.dtype == np.uint8
    assert gray[0, 1] > gray[0, 0]  # green is brighter than red in luminance
