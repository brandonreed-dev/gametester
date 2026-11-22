"""Running a bench (FR-9.5): sequential, timed, recorded.

Sequential on purpose: the spec asks for uncontaminated measurements, and one model at a time is how
you get them. Cold and warm latency are reported as p50/p95 rather than a single average, because a
vision model's first call includes projector loading.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .corpus import Corpus, load_frame
from .metrics import BenchMetrics, ItemResult, aggregate, error_item, score_item

_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass
class BenchRun:
    name: str
    corpus: str
    space: str
    metrics: BenchMetrics
    items: tuple[ItemResult, ...]
    started_at: str
    duration_ms: float
    runtime: str = "http"

    def as_dict(self) -> dict:
        return {
            "name": self.name,
            "corpus": self.corpus,
            "space": self.space,
            "runtime": self.runtime,
            "started_at": self.started_at,
            "duration_ms": round(self.duration_ms, 1),
            "metrics": self.metrics.as_dict(),
            "items": [item.as_dict() for item in self.items],
        }

    def save(self, directory: str | Path) -> Path:
        target_dir = Path(directory)
        target_dir.mkdir(parents=True, exist_ok=True)
        filename = _SAFE_NAME.sub("_", self.name) or "run"
        target = target_dir / f"{filename}.json"
        target.write_text(json.dumps(self.as_dict(), indent=2), encoding="utf-8")
        return target


class BenchRunner:
    def __init__(
        self,
        model,
        corpus: Corpus,
        *,
        space: str = "top_left",
        name: str = "bundle",
        clock=time.perf_counter,
        runtime: str = "http",
    ) -> None:
        if space not in ("top_left", "bottom_left"):
            raise ValueError("space must be 'top_left' or 'bottom_left'")
        self.model = model
        self.corpus = corpus
        self.space = space
        self.name = name
        self._clock = clock
        self.runtime = runtime

    def run(self) -> BenchRun:
        started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        started = self._clock()
        results: list[ItemResult] = []

        for item in self.corpus.items:  # sequential, corpus order
            frame = load_frame(item.frame_path)
            call_started = self._clock()
            try:
                payload = self.model.ground(frame, item.intent)
            except Exception as exc:
                latency = (self._clock() - call_started) * 1000.0
                detail = f"{type(exc).__name__}: {str(exc)[:200]}".strip()
                results.append(error_item(item.id, detail, latency))
                continue
            latency = (self._clock() - call_started) * 1000.0
            results.append(score_item(item, frame, payload, self.space, latency))

        duration_ms = (self._clock() - started) * 1000.0
        return BenchRun(
            name=self.name,
            corpus=str(self.corpus.root),
            space=self.space,
            metrics=aggregate(results),
            items=tuple(results),
            started_at=started_at,
            duration_ms=duration_ms,
            runtime=self.runtime,
        )


def load_records(directory: str | Path) -> list[dict]:
    """Every saved run in a results directory, oldest first."""
    folder = Path(directory)
    if not folder.exists():
        return []
    records = []
    for path in sorted(folder.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict) and "metrics" in data and "name" in data:
            records.append(data)
    return records
