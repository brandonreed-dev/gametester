"""Detector, tracker, pipeline and offline analysis."""
from __future__ import annotations

import numpy as np
import pytest

from testerd.device.frames import Frame
from testerd.perception.detector import MotionDetector
from testerd.perception.offline import analyze_directory
from testerd.perception.pipeline import PerceptionPipeline
from testerd.perception.tracker import Tracker

WIDTH, HEIGHT = 260, 120
BACKGROUND = 30
FOREGROUND = 220
SQUARE = 12
FPS = 30.0


def scene(square_x: int | None, square_y: int = 50, size: int = SQUARE) -> np.ndarray:
    image = np.full((HEIGHT, WIDTH, 3), BACKGROUND, dtype=np.uint8)
    if square_x is not None:
        image[square_y:square_y + size, square_x:square_x + size] = FOREGROUND
    return image


def frame(index: int, pixels: np.ndarray, fps: float = FPS) -> Frame:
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


def test_detector_finds_a_moving_square():
    detector = MotionDetector(cell_size=4, min_cells=2, background_alpha=0.0)
    assert detector.detect(frame(0, scene(None))) == []

    detections = detector.detect(frame(1, scene(40)))
    assert len(detections) == 1

    detection = detections[0]
    assert detection.center_x == pytest.approx(40 + SQUARE / 2, abs=1.0)
    assert detection.center_y == pytest.approx(50 + SQUARE / 2, abs=1.0)
    assert detection.area >= SQUARE * SQUARE * 0.5


def test_detector_adapts_to_a_stationary_object():
    detector = MotionDetector(cell_size=4, min_cells=2, settle_after_frames=2)
    detector.detect(frame(0, scene(None)))

    # The same object every frame settles into the background instead of being reported forever.
    for index in range(1, 40):
        detector.detect(frame(index, scene(60)))

    final = detector.detect(frame(40, scene(60)))
    assert final == [], "a stationary object should stop being motion after settling"


def test_tracker_estimates_velocity_within_five_percent():
    detector = MotionDetector(cell_size=4, min_cells=2, background_alpha=0.0)
    tracker = Tracker()

    detector.detect(frame(0, scene(None)))
    speed_px_per_frame = 5
    snapshots = []

    for index in range(1, 41):
        x = 10 + index * speed_px_per_frame
        detections = detector.detect(frame(index, scene(x)))
        snapshots = tracker.update(detections, index * 1000.0 / FPS)

    assert snapshots, "tracker produced no tracks"
    track = max(snapshots, key=lambda t: t.age_ms)
    assert track.confirmed

    expected = speed_px_per_frame * FPS  # 150 px/s
    error = abs(track.vx - expected) / expected
    assert error <= 0.05, f"vx={track.vx:.2f}, expected {expected}, error {error:.1%}"
    assert abs(track.vy) < expected * 0.05


def test_tracker_survives_a_short_occlusion():
    detector = MotionDetector(cell_size=4, min_cells=2, background_alpha=0.0)
    tracker = Tracker(max_misses=6)

    detector.detect(frame(0, scene(None)))
    track_id = None
    index = 1

    for _ in range(15):
        detections = detector.detect(frame(index, scene(10 + index * 4)))
        snapshots = tracker.update(detections, index * 1000.0 / FPS)
        if snapshots:
            track_id = snapshots[0].id
        index += 1

    for _ in range(3):
        tracker.update([], index * 1000.0 / FPS)
        index += 1

    for _ in range(5):
        detections = detector.detect(frame(index, scene(10 + index * 4)))
        snapshots = tracker.update(detections, index * 1000.0 / FPS)
        index += 1

    assert snapshots, "track was not recovered"
    assert snapshots[0].id == track_id, "track identity changed after occlusion"
    assert snapshots[0].confirmed


def test_tracker_ignores_clipped_detections_for_velocity():
    from testerd.perception.detector import Detection

    tracker = Tracker()
    snapshots = []
    for index in range(1, 20):
        detection = Detection(x=10 + index * 5, y=50, width=12, height=12, area=144)
        snapshots = tracker.update([detection], index * 1000.0 / FPS)

    before = max(snapshots, key=lambda s: s.age_ms).vx

    # A blob cut by the frame edge: its centroid is unreliable, so velocity must not move.
    clipped = Detection(x=104, y=50, width=12, height=12, area=144, clipped=True)
    snapshots = tracker.update([clipped], 20 * 1000.0 / FPS)
    after = max(snapshots, key=lambda s: s.age_ms).vx

    assert after == pytest.approx(before, abs=1.0)
    assert before > 100.0


def test_a_moving_object_produces_one_confirmed_track():
    # Regression: background adaptation used to leave a trail that spawned a second track.
    detector = MotionDetector()
    tracker = Tracker()
    detector.detect(frame(0, scene(None)))

    peak_confirmed = 0
    for index in range(1, 41):
        detections = detector.detect(frame(index, scene(10 + index * 3)))
        snapshots = tracker.update(detections, index * 1000.0 / FPS)
        peak_confirmed = max(peak_confirmed, len([s for s in snapshots if s.confirmed]))

    assert peak_confirmed == 1, f"expected exactly one confirmed track, saw {peak_confirmed}"


def test_pipeline_produces_tracks_states_and_pyramid():
    pipeline = PerceptionPipeline(fingerprint_every=1)
    pipeline.process(frame(0, scene(None)))

    results = []
    for index in range(1, 16):
        results.append(pipeline.process(frame(index, scene(10 + index * 4))))

    assert any(result.tracks for result in results)
    assert all(result.node_id > 0 for result in results)
    assert pipeline.pyramid.stats()["hot"] > 0
    assert pipeline.stats()["graph"]["nodes"] >= 1


def test_offline_analysis_reads_npy_directory(tmp_path):
    for index in range(12):
        np.save(tmp_path / f"frame_{index:06d}.npy", scene(10 + index * 4))

    sheet = tmp_path / "sheet.png"
    summary = analyze_directory(tmp_path, interval_ms=33.333, sheet_path=sheet)

    assert summary["frames"] == 12
    assert summary["pipeline"]["frames"] == 12
    assert sheet.exists()
    assert summary["contact_sheet_frames"] == 12


def test_offline_analysis_rejects_an_empty_directory(tmp_path):
    with pytest.raises(FileNotFoundError):
        analyze_directory(tmp_path)
