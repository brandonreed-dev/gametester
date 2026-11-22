"""Multi-object tracking with an alpha-beta filter.

The reflex tier needs a velocity it can trust within a few frames, not a full Kalman implementation
with a covariance matrix. Alpha-beta gives constant-velocity tracking with zero steady-state lag and
a tunable amount of smoothing, at a few microseconds per track.
"""
from __future__ import annotations

from dataclasses import dataclass

from .detector import Detection


@dataclass
class Track:
    id: int
    x: float
    y: float
    vx: float = 0.0
    vy: float = 0.0
    ax: float = 0.0
    ay: float = 0.0
    radius: float = 4.0
    hits: int = 1
    misses: int = 0
    age_ms: float = 0.0
    last_seen_ms: float = 0.0
    confirmed: bool = False

    def predict(self, dt_s: float) -> None:
        self.x += self.vx * dt_s
        self.y += self.vy * dt_s
        self.age_ms += dt_s * 1000.0


@dataclass(frozen=True)
class TrackSnapshot:
    id: int
    x: float
    y: float
    vx: float
    vy: float
    ax: float
    ay: float
    radius: float
    age_ms: float
    misses: int
    confirmed: bool

    @property
    def speed(self) -> float:
        return (self.vx * self.vx + self.vy * self.vy) ** 0.5


class Tracker:
    def __init__(
        self,
        gate_px: float = 48.0,
        max_misses: int = 6,
        min_hits: int = 3,
        alpha: float = 0.6,
        beta: float = 0.25,
        max_speed_px_s: float = 6000.0,
    ) -> None:
        if not 0.0 < alpha <= 1.0:
            raise ValueError("alpha must be in (0, 1]")
        if not 0.0 <= beta <= 1.0:
            raise ValueError("beta must be in [0, 1]")

        self.gate_px = gate_px
        self.max_misses = max_misses
        self.min_hits = min_hits
        self.alpha = alpha
        self.beta = beta
        self.max_speed_px_s = max_speed_px_s

        self._tracks: list[Track] = []
        self._next_id = 1
        self._last_t_ms: float | None = None

    def reset(self) -> None:
        self._tracks.clear()
        self._next_id = 1
        self._last_t_ms = None

    def update(self, detections: list[Detection], t_ms: float) -> list[TrackSnapshot]:
        if self._last_t_ms is None:
            dt_s = 1.0 / 30.0
        else:
            dt_s = max(1e-3, (t_ms - self._last_t_ms) / 1000.0)
        self._last_t_ms = t_ms

        for track in self._tracks:
            track.predict(dt_s)

        pairs: list[tuple[float, int, int]] = []
        for track_index, track in enumerate(self._tracks):
            gate = self.gate_px + track.radius + track_speed(track) * dt_s
            for detection_index, detection in enumerate(detections):
                dx = detection.center_x - track.x
                dy = detection.center_y - track.y
                distance = (dx * dx + dy * dy) ** 0.5
                if distance <= gate:
                    pairs.append((distance, track_index, detection_index))

        pairs.sort(key=lambda item: item[0])
        used_tracks: set[int] = set()
        used_detections: set[int] = set()

        for _, track_index, detection_index in pairs:
            if track_index in used_tracks or detection_index in used_detections:
                continue
            used_tracks.add(track_index)
            used_detections.add(detection_index)
            self._apply(self._tracks[track_index], detections[detection_index], dt_s, t_ms)

        survivors: list[Track] = []
        for track_index, track in enumerate(self._tracks):
            if track_index in used_tracks:
                survivors.append(track)
                continue

            track.misses += 1
            if track.misses <= self.max_misses:
                track.confirmed = track.hits >= self.min_hits
                survivors.append(track)

        for detection_index, detection in enumerate(detections):
            if detection_index in used_detections:
                continue
            survivors.append(
                Track(
                    id=self._next_id,
                    x=detection.center_x,
                    y=detection.center_y,
                    radius=detection.radius,
                    hits=1,
                    last_seen_ms=t_ms,
                    # A new track has one hit; with min_hits=1 it is confirmed immediately.
                    # Leaving this False delayed every track by a frame, whatever min_hits said.
                    confirmed=1 >= self.min_hits,
                )
            )
            self._next_id += 1

        self._tracks = survivors
        return [self._snapshot(track) for track in self._tracks]

    # -- internals ---------------------------------------------------------------------

    def _apply(self, track: Track, detection: Detection, dt_s: float, t_ms: float) -> None:
        residual_x = detection.center_x - track.x
        residual_y = detection.center_y - track.y

        track.x += self.alpha * residual_x
        track.y += self.alpha * residual_y
        track.radius = max(2.0, track.radius * 0.7 + detection.radius * 0.3)
        track.hits += 1
        track.misses = 0
        track.last_seen_ms = t_ms
        track.confirmed = track.hits >= self.min_hits

        if detection.clipped:
            # A blob cut by the frame edge has a centroid that jumps as the visible area shrinks.
            # Follow its position, but never let it corrupt the velocity estimate.
            return

        previous_vx = track.vx
        previous_vy = track.vy

        track.vx = clamp_speed(track.vx + self.beta * residual_x / dt_s, self.max_speed_px_s)
        track.vy = clamp_speed(track.vy + self.beta * residual_y / dt_s, self.max_speed_px_s)

        track.ax = 0.5 * track.ax + 0.5 * ((track.vx - previous_vx) / dt_s)
        track.ay = 0.5 * track.ay + 0.5 * ((track.vy - previous_vy) / dt_s)

    @staticmethod
    def _snapshot(track: Track) -> TrackSnapshot:
        return TrackSnapshot(
            id=track.id,
            x=track.x,
            y=track.y,
            vx=track.vx,
            vy=track.vy,
            ax=track.ax,
            ay=track.ay,
            radius=track.radius,
            age_ms=track.age_ms,
            misses=track.misses,
            confirmed=track.confirmed,
        )


def track_speed(track: Track) -> float:
    return (track.vx * track.vx + track.vy * track.vy) ** 0.5


def clamp_speed(value: float, limit: float) -> float:
    if value > limit:
        return limit
    if value < -limit:
        return -limit
    return value
