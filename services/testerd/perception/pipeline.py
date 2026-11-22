"""Perception pipeline: frame in, tracks and state out.

Wires the pieces in the order the reflex tier needs them:

    frame -> motion detections -> tracker -> fingerprint -> state graph -> temporal pyramid

Every stage is optional and individually replaceable. `process` is synchronous and performs no I/O,
which makes it safe to run inside a capture callback or a test loop.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..device.frames import Frame
from .detector import Detection, MotionDetector
from .fingerprint import Fingerprint, compute
from .state_graph import StateGraph
from .temporal import TemporalPyramid
from .tracker import TrackSnapshot, Tracker


@dataclass
class PerceptionResult:
    frame_index: int
    timestamp_ms: float
    detections: list[Detection] = field(default_factory=list)
    tracks: list[TrackSnapshot] = field(default_factory=list)
    node_id: int = 0
    is_new_state: bool = False
    fingerprint_distance: float = 0.0

    @property
    def confirmed_tracks(self) -> list[TrackSnapshot]:
        return [track for track in self.tracks if track.confirmed]

    def summary(self) -> dict:
        return {
            "frame": self.frame_index,
            "timestamp_ms": round(self.timestamp_ms, 1),
            "detections": len(self.detections),
            "tracks": len(self.tracks),
            "confirmed": len(self.confirmed_tracks),
            "node_id": self.node_id,
            "new_state": self.is_new_state,
        }


class PerceptionPipeline:
    def __init__(
        self,
        detector: MotionDetector | None = None,
        tracker: Tracker | None = None,
        graph: StateGraph | None = None,
        pyramid: TemporalPyramid | None = None,
        fingerprint_every: int = 3,
    ) -> None:
        self.detector = detector or MotionDetector()
        self.tracker = tracker or Tracker()
        self.graph = graph or StateGraph()
        self.pyramid = pyramid or TemporalPyramid()
        self.fingerprint_every = max(1, fingerprint_every)

        self._last_fingerprint: Fingerprint | None = None
        self._last_node = 0
        self._frames_seen = 0

    def process(self, frame: Frame) -> PerceptionResult:
        self._frames_seen += 1
        timestamp_ms = frame.timestamp_us / 1000.0

        detections = self.detector.detect(frame)
        tracks = self.tracker.update(detections, timestamp_ms)

        node_id = self._last_node
        is_new = False
        distance = 0.0

        if self._frames_seen % self.fingerprint_every == 0 or self._last_fingerprint is None:
            fingerprint = compute(frame.pixels)
            if self._last_fingerprint is not None:
                distance = self._last_fingerprint.distance(fingerprint)
            node_id, is_new = self.graph.observe(fingerprint, timestamp_ms)
            self._last_fingerprint = fingerprint
            self._last_node = node_id

        self.pyramid.add(frame)

        return PerceptionResult(
            frame_index=frame.index,
            timestamp_ms=timestamp_ms,
            detections=detections,
            tracks=tracks,
            node_id=node_id,
            is_new_state=is_new,
            fingerprint_distance=distance,
        )

    def stats(self) -> dict:
        return {
            "frames": self._frames_seen,
            "pyramid": self.pyramid.stats(),
            "graph": self.graph.summary(),
        }
