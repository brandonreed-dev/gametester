"""State novelty with an embedder: the embedder slot's first real consumer (ADR-040).

Exploration needs one question answered cheaply and repeatedly: *is this screen one I have already
seen?* The embedder slot was resolved but unused; this module uses it — a centroid per known state, a
cosine match for a new observation, and two numbers that decide "known": the best score and the margin
over the runner-up. Both are needed: a screen can score 0.9 against the menu and 0.89 against the pause
overlay, which is not knowledge.

`run_novelty` measures the behaviour on held-out phrasings and on states that were never enrolled, so a
threshold is chosen from evidence rather than invented.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass

from ..bench.embeddings import STATES

NOVEL_STATES = {
    "settings": (
        "Settings screen with sliders for volume and brightness",
        "Options menu: audio, video and controls",
        "Configuration panel with volume and brightness sliders",
    ),
    "credits": (
        "Credits roll with names scrolling upward",
        "End credits listing the development team",
        "Scrolling credits after the final level",
    ),
    "leaderboard": (
        "Leaderboard listing the top ten scores",
        "High-score table with ranks and player names",
        "Online ranking of the best runs",
    ),
}


def _normalise(vector) -> list[float]:
    values = [float(value) for value in vector]
    norm = math.sqrt(sum(value * value for value in values))
    if norm == 0.0:
        return values
    return [value / norm for value in values]


def _cosine(left, right) -> float:
    if len(left) != len(right) or not left:
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    norm_left = math.sqrt(sum(a * a for a in left))
    norm_right = math.sqrt(sum(b * b for b in right))
    if norm_left == 0.0 or norm_right == 0.0:
        return 0.0
    return dot / (norm_left * norm_right)


@dataclass(frozen=True)
class Match:
    state: str | None
    score: float
    margin: float
    runner_up: str | None
    known: bool


class StateMatcher:
    def __init__(self, embed, *, threshold: float = 0.4, margin_floor: float = 0.02) -> None:
        self._embed = embed
        self.threshold = float(threshold)
        self.margin_floor = float(margin_floor)
        self._centroids: dict[str, list[float]] = {}

    def add(self, state: str, texts) -> None:
        vectors = [_normalise(self._embed(text)) for text in texts]
        if not vectors:
            raise ValueError(f"state {state!r} needs at least one text")
        width = len(vectors[0])
        if any(len(vector) != width for vector in vectors):
            raise ValueError(f"state {state!r}: embeddings have mixed dimensions")
        mean = [sum(column) / len(vectors) for column in zip(*vectors)]
        self._centroids[state] = _normalise(mean)

    @property
    def states(self) -> tuple[str, ...]:
        return tuple(self._centroids)

    def match(self, text: str) -> Match:
        if not self._centroids:
            raise ValueError("no states enrolled")
        vector = _normalise(self._embed(text))
        scored = sorted(
            ((_cosine(vector, centroid), state) for state, centroid in self._centroids.items()),
            reverse=True,
        )
        best_score, best_state = scored[0]
        runner_score, runner_state = scored[1] if len(scored) > 1 else (0.0, None)
        margin = best_score - runner_score
        known = best_score >= self.threshold and margin >= self.margin_floor
        return Match(best_state if known else None, best_score, margin, runner_state, known)


@dataclass(frozen=True)
class NoveltyResult:
    id: str
    expected: str | None  # None means "this state was never enrolled"
    matched: str | None
    score: float
    margin: float
    known: bool
    latency_ms: float
    error: str | None = None


@dataclass(frozen=True)
class NoveltyMetrics:
    known_queries: int
    novel_queries: int
    match_rate: float
    novelty_precision: float
    novelty_recall: float
    mean_margin: float
    p50_ms: float
    p95_ms: float
    verdict: str
    errors: int = 0

    def as_dict(self) -> dict:
        return {
            "known_queries": self.known_queries,
            "novel_queries": self.novel_queries,
            "match_rate": round(self.match_rate, 4),
            "novelty_precision": round(self.novelty_precision, 4),
            "novelty_recall": round(self.novelty_recall, 4),
            "mean_margin": round(self.mean_margin, 4),
            "p50_ms": round(self.p50_ms, 2),
            "p95_ms": round(self.p95_ms, 2),
            "verdict": self.verdict,
            "errors": self.errors,
        }

    def render(self) -> str:
        return (
            f"match {self.match_rate * 100:5.1f}% · novelty P {self.novelty_precision * 100:5.1f}% "
            f"R {self.novelty_recall * 100:5.1f}% · margin {self.mean_margin:+.3f} · "
            f"p50 {self.p50_ms:5.1f}ms · p95 {self.p95_ms:5.1f}ms · {self.verdict}"
        )


def _percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, int(round(fraction * (len(ordered) - 1)))))
    return ordered[index]


@dataclass(frozen=True)
class NoveltyReport:
    name: str
    results: tuple[NoveltyResult, ...]
    metrics: NoveltyMetrics
    threshold: float
    margin_floor: float

    def as_dict(self) -> dict:
        return {
            "kind": "novelty",
            "name": self.name,
            "threshold": self.threshold,
            "margin_floor": self.margin_floor,
            "metrics": self.metrics.as_dict(),
            "items": [
                {
                    "id": result.id,
                    "expected": result.expected,
                    "matched": result.matched,
                    "score": round(result.score, 4),
                    "margin": round(result.margin, 4),
                    "known": result.known,
                    "latency_ms": round(result.latency_ms, 2),
                    "error": result.error,
                }
                for result in self.results
            ],
        }

    def render(self) -> str:
        return f"{self.name}: {self.metrics.render()}"


def run_novelty(
    embed,
    *,
    name: str = "novelty",
    threshold: float = 0.4,
    margin_floor: float = 0.02,
    enroll: int = 2,
    states=None,
    novel=None,
) -> NoveltyReport:
    """Enrol the first `enroll` phrasings of each known state, then test held-out and unseen ones."""
    known_states = states or STATES
    novel_states = novel or NOVEL_STATES
    matcher = StateMatcher(embed, threshold=threshold, margin_floor=margin_floor)
    enroll_error: str | None = None
    try:
        for state, texts in known_states.items():
            matcher.add(state, list(texts)[:enroll])
    except Exception as exc:  # noqa: BLE001 - an embedder that cannot enrol cannot answer either
        enroll_error = f"{type(exc).__name__}: {str(exc)[:160]}"

    queries = [
        (f"{state}/{index}", state, text)
        for state, texts in known_states.items()
        for index, text in enumerate(texts)
        if index >= enroll
    ]
    queries += [
        (f"novel/{state}/{index}", None, text)
        for state, texts in novel_states.items()
        for index, text in enumerate(texts)
    ]

    results: list[NoveltyResult] = []
    latencies: list[float] = []
    for query_id, expected, text in queries:
        if enroll_error is not None:
            latencies.append(0.0)
            results.append(
                NoveltyResult(query_id, expected, None, 0.0, 0.0, False, 0.0, enroll_error)
            )
            continue
        started = time.perf_counter()
        try:
            match = matcher.match(text)
            error = None
            matched, score, margin = match.state, match.score, match.margin
            known = match.known
        except Exception as exc:  # noqa: BLE001 - one bad embed must not lose the run
            error = f"{type(exc).__name__}: {str(exc)[:160]}"
            matched, score, margin, known = None, 0.0, 0.0, False
        latency = (time.perf_counter() - started) * 1000.0
        latencies.append(latency)
        results.append(
            NoveltyResult(query_id, expected, matched, score, margin, known, latency, error)
        )

    known_results = [result for result in results if result.expected is not None]
    novel_results = [result for result in results if result.expected is None]
    errors = sum(1 for result in results if result.error)
    matches = sum(
        1 for result in known_results if result.known and result.matched == result.expected
    )
    flagged_novel = [result for result in results if not result.known]
    true_positive = sum(1 for result in flagged_novel if result.expected is None)
    false_positive = len(flagged_novel) - true_positive
    precision = true_positive / len(flagged_novel) if flagged_novel else 0.0
    recall = true_positive / len(novel_results) if novel_results else 1.0
    margins = [result.margin for result in results if result.error is None]
    verdict = "unsupported" if errors == len(results) else ("degraded" if errors else "scored")
    metrics = NoveltyMetrics(
        known_queries=len(known_results),
        novel_queries=len(novel_results),
        match_rate=matches / len(known_results) if known_results else 0.0,
        novelty_precision=precision,
        novelty_recall=recall,
        mean_margin=(sum(margins) / len(margins)) if margins else 0.0,
        p50_ms=_percentile(latencies, 0.5),
        p95_ms=_percentile(latencies, 0.95),
        verdict=verdict,
        errors=errors,
    )
    return NoveltyReport(name, tuple(results), metrics, threshold, margin_floor)

