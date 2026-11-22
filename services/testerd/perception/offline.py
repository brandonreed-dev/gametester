"""Offline analysis of a captured frame directory.

`testerd capture` writes one `.npy` per frame plus a manifest. This module turns that back into
`Frame` objects and runs the full perception pipeline, which is how the tracker and state graph are
validated without an emulator.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from ..device.frames import Frame
from .contact_sheet import sample_evenly, save_contact_sheet
from .pipeline import PerceptionPipeline


def frames_from_directory(
    directory: str | Path,
    interval_ms: float = 33.333,
    max_frames: int | None = None,
) -> list[Frame]:
    paths = sorted(Path(directory).glob("frame_*.npy"))
    if max_frames is not None:
        paths = paths[:max_frames]

    frames: list[Frame] = []
    for index, path in enumerate(paths):
        pixels = np.load(path)
        if pixels.ndim == 2:
            height, width = pixels.shape
            channels = 1
        elif pixels.ndim == 3:
            height, width, channels = pixels.shape
        else:
            raise ValueError(f"unexpected frame shape {pixels.shape} in {path}")

        timestamp_ms = index * interval_ms
        frames.append(
            Frame(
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
        )

    return frames


def analyze_directory(
    directory: str | Path,
    interval_ms: float = 33.333,
    max_frames: int | None = None,
    pipeline: PerceptionPipeline | None = None,
    sheet_path: str | Path | None = None,
    sheet_frames: int = 12,
) -> dict:
    frames = frames_from_directory(directory, interval_ms=interval_ms, max_frames=max_frames)
    if not frames:
        raise FileNotFoundError(f"no frame_*.npy files in {directory}")

    active = pipeline or PerceptionPipeline()
    results = [active.process(frame) for frame in frames]

    speeds = [track.speed for result in results for track in result.confirmed_tracks]
    max_tracks = max((len(result.confirmed_tracks) for result in results), default=0)
    new_states = sum(1 for result in results if result.is_new_state)

    summary = {
        "frames": len(frames),
        "duration_s": round(len(frames) * interval_ms / 1000.0, 2),
        "new_states": new_states,
        "max_confirmed_tracks": max_tracks,
        "mean_track_speed_px_s": round(float(np.mean(speeds)), 2) if speeds else 0.0,
        "pipeline": active.stats(),
    }

    if sheet_path is not None:
        selected = sample_evenly(frames, sheet_frames)
        saved = save_contact_sheet(selected, sheet_path)
        summary["contact_sheet"] = str(saved)
        summary["contact_sheet_frames"] = len(selected)

    return summary
