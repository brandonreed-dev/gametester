"""Temporal pyramid, fingerprints, state graph and contact sheets."""
from __future__ import annotations

import numpy as np
import pytest

from testerd.device.frames import Frame
from testerd.perception.contact_sheet import build_contact_sheet, sample_evenly, save_contact_sheet
from testerd.perception.fingerprint import compute
from testerd.perception.state_graph import StateGraph
from testerd.perception.temporal import TemporalPyramid, downscale

WIDTH, HEIGHT = 96, 64


def frame(index: int, pixels: np.ndarray, fps: float = 30.0) -> Frame:
    height, width = pixels.shape[:2]
    channels = pixels.shape[2] if pixels.ndim == 3 else 1
    timestamp_ms = index * 1000.0 / fps
    return Frame(
        index=index,
        seq=index,
        timestamp_us=int(timestamp_ms * 1000.0),
        width=width,
        height=height,
        channels=channels,
        pixels=pixels,
        received_monotonic=timestamp_ms / 1000.0,
        received_epoch_ms=timestamp_ms,
    )


def gradient() -> np.ndarray:
    row = np.linspace(0, 255, WIDTH, dtype=np.uint8)
    image = np.tile(row, (HEIGHT, 1))
    return np.dstack([image, image, image])


def checker() -> np.ndarray:
    cells = np.indices((HEIGHT, WIDTH)).sum(axis=0) // 8
    image = ((cells % 2) * 255).astype(np.uint8)
    return np.dstack([image, image, image])


# -- temporal pyramid ---------------------------------------------------------------


def test_pyramid_tiers_and_windows():
    pyramid = TemporalPyramid(hot_s=0.5, warm_s=2.0, cold_s=30.0, warm_hz=5, cold_hz=4, cold_width=32)
    pixels = gradient()

    for index in range(90):
        current = frame(index, pixels)
        pyramid.add(current, now_s=current.received_monotonic)

    stats = pyramid.stats()
    assert 10 <= stats["hot"] <= 17, stats
    assert stats["warm"] >= 5, stats
    assert stats["cold"] >= 1, stats

    recent = pyramid.recent(0.25)
    assert recent, "recent window should not be empty"
    assert recent == sorted(recent, key=lambda f: f.index)

    cold = pyramid.cold()
    assert all(f.width <= 32 for f in cold)
    assert all(f.height < HEIGHT for f in cold)


def test_downscale_preserves_aspect_and_channels():
    source = frame(0, gradient())
    small = downscale(source, 32)

    assert small.width == 32
    assert small.height == pytest.approx(round(HEIGHT * 32 / WIDTH), abs=1)
    assert small.channels == 3
    assert small.timestamp_us == source.timestamp_us


def test_downscale_noop_when_not_smaller():
    source = frame(0, gradient())
    assert downscale(source, 999) is source


# -- fingerprints --------------------------------------------------------------------


def test_fingerprint_similarity_and_separation():
    base = compute(gradient())
    noisy = gradient().astype(np.int16) + np.random.default_rng(7).integers(-2, 3, (HEIGHT, WIDTH, 3))
    noisy = np.clip(noisy, 0, 255).astype(np.uint8)

    similar = compute(noisy)
    different = compute(checker())

    assert base.distance(similar) < 0.12
    assert base.distance(different) > 0.18
    assert base.distance(base) == pytest.approx(0.0)


def test_fingerprint_round_trip():
    fingerprint = compute(gradient())
    restored = type(fingerprint).from_dict(fingerprint.as_dict())
    assert restored.hash64 == fingerprint.hash64
    assert np.allclose(restored.histogram, fingerprint.histogram)


# -- state graph ---------------------------------------------------------------------


def test_state_graph_clusters_and_records_transitions():
    graph = StateGraph(threshold=0.18)
    a = compute(gradient())
    b = compute(checker())

    node_a, new_a = graph.observe(a, t_ms=0)
    node_b, new_b = graph.observe(b, t_ms=100)
    node_a2, new_a2 = graph.observe(a, t_ms=200)

    assert new_a and new_b
    assert not new_a2
    assert node_b != node_a
    assert node_a2 == node_a
    assert graph.nodes[node_a].visits == 2
    assert graph.nodes[node_a].transitions[node_b] == 1
    assert graph.nodes[node_b].transitions[node_a] == 1
    assert graph.transition_count == 2


def test_state_graph_persistence_round_trip(tmp_path):
    graph = StateGraph(threshold=0.18)
    graph.observe(compute(gradient()), 0)
    graph.observe(compute(checker()), 100)

    path = graph.save(tmp_path / "graph.json")
    restored = StateGraph.load(path)

    assert restored.node_count == graph.node_count
    assert restored.observations == graph.observations
    assert restored.transition_count == graph.transition_count
    assert set(restored.nodes) == set(graph.nodes)


def test_state_graph_respects_capacity():
    graph = StateGraph(threshold=0.05, max_nodes=1)
    graph.observe(compute(gradient()), 0)
    graph.observe(compute(checker()), 100)

    assert graph.node_count == 1
    assert graph.overflow_observations == 1


# -- contact sheet -------------------------------------------------------------------


def test_contact_sheet_geometry_and_labels(tmp_path):
    frames = [frame(index, gradient()) for index in range(5)]
    sheet = build_contact_sheet(frames, columns=4, tile_width=160)

    tile_height = round(160 * HEIGHT / WIDTH)
    assert sheet.size == (4 * 160, 2 * tile_height)
    assert sheet.mode == "RGB"

    path = save_contact_sheet(frames, tmp_path / "sheet.png", columns=4, tile_width=160)
    assert path.exists()
    assert path.stat().st_size > 0


def test_contact_sheet_rejects_empty_input():
    with pytest.raises(ValueError):
        build_contact_sheet([])


def test_sample_evenly_keeps_endpoints():
    frames = [frame(index, gradient()) for index in range(100)]
    picked = sample_evenly(frames, 12)

    assert len(picked) == 12
    assert picked[0].index == 0
    assert picked[-1].index == 99
    assert picked == sorted(picked, key=lambda f: f.index)
