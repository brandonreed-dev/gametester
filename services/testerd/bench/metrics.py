"""Scoring a bench run (FR-9.5).

Every item yields one of four outcomes — hit, miss, refused, error — and every aggregate is a
fraction of *all* items, so a model cannot raise its hit rate by refusing the hard cases. A refusal
is a valid JSON answer and a failure to ground; an error is not even that.

`IoU` is absent on purpose: the grounding contract emits a point, not a box, and inventing a box
around a point would make the number look better than it is. The corpus may carry boxes; they are
kept for a future box-emitting contract and are not scored here.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..cognition.grounding import NoTarget, ParseError, parse_output
from ..metrics import percentile

HIT = "hit"
MISS = "miss"
REFUSED = "refused"
ERROR = "error"


@dataclass(frozen=True)
class ItemResult:
    item_id: str
    status: str
    action: str | None
    point: tuple[float, float] | None
    error_px: float | None
    action_match: bool
    latency_ms: float
    error: str | None = None
    inside_box: bool | None = None

    def as_dict(self) -> dict:
        return {
            "id": self.item_id,
            "status": self.status,
            "action": self.action,
            "point": list(self.point) if self.point else None,
            "error_px": round(self.error_px, 2) if self.error_px is not None else None,
            "action_match": self.action_match,
            "latency_ms": round(self.latency_ms, 2),
            "error": self.error,
            "inside_box": self.inside_box,
        }


@dataclass(frozen=True)
class BenchMetrics:
    items: int
    hits: int
    misses: int
    refusals: int
    errors: int
    json_validity: float
    hit_rate: float
    action_agreement: float
    refusal_rate: float
    mean_error_px: float | None
    p50_ms: float
    p95_ms: float
    # Fraction of answers that landed inside the labelled control, when the corpus labels a box.
    # The denominator is all items: an unparsed answer is not a tap on the control.
    inside_rate: float | None = None

    @property
    def verdict(self) -> str:
        """`unsupported` when the server answered nothing, `partial` when it answered some.

        A run where every request errored (a text-only model handed an image, a dead endpoint) is not
        a model that grounds badly — it is a model that could not be asked the question. Reporting it
        as `hit 0%` would rank it *well* on latency in a Pareto front, which is how an unsupported
        model ends up looking like a fast one that cannot aim.
        """
        if self.items and self.errors >= self.items:
            return "unsupported"
        return "partial" if self.errors else "scored"

    def as_dict(self) -> dict:
        return {
            "items": self.items,
            "hits": self.hits,
            "misses": self.misses,
            "refusals": self.refusals,
            "errors": self.errors,
            "verdict": self.verdict,
            "json_validity": round(self.json_validity, 4),
            "hit_rate": round(self.hit_rate, 4),
            "action_agreement": round(self.action_agreement, 4),
            "refusal_rate": round(self.refusal_rate, 4),
            "mean_error_px": (
                round(self.mean_error_px, 2) if self.mean_error_px is not None else None
            ),
            "p50_ms": round(self.p50_ms, 2),
            "p95_ms": round(self.p95_ms, 2),
            "inside_rate": None if self.inside_rate is None else round(self.inside_rate, 4),
        }


def score_item(item, frame, payload, space: str, latency_ms: float) -> ItemResult:
    try:
        action = parse_output(payload, frame, space, require_target=True)
    except NoTarget:
        return ItemResult(item.id, REFUSED, None, None, None, False, latency_ms)
    except ParseError as exc:
        return ItemResult(item.id, ERROR, None, None, None, False, latency_ms, str(exc))

    x_norm, y_norm = action.normalized
    dx = (x_norm - item.target[0]) * frame.width
    dy = (y_norm - item.target[1]) * frame.height
    error_px = (dx * dx + dy * dy) ** 0.5
    hit = error_px <= item.hit_radius_px
    inside_box = None
    if item.box is not None:
        x0, y0, x1, y1 = item.box
        inside_box = x0 <= x_norm <= x1 and y0 <= y_norm <= y1
    return ItemResult(
        item_id=item.id,
        status=HIT if hit else MISS,
        action=action.kind,
        point=(x_norm, y_norm),
        error_px=error_px,
        action_match=action.kind == item.action,
        latency_ms=latency_ms,
        inside_box=inside_box,
    )


def error_item(item_id: str, error: str, latency_ms: float) -> ItemResult:
    return ItemResult(item_id, ERROR, None, None, None, False, latency_ms, error)


def aggregate(results: list[ItemResult]) -> BenchMetrics:
    total = len(results)
    if total == 0:
        return BenchMetrics(0, 0, 0, 0, 0, 0.0, 0.0, 0.0, 0.0, None, 0.0, 0.0)

    hits = sum(1 for result in results if result.status == HIT)
    misses = sum(1 for result in results if result.status == MISS)
    refusals = sum(1 for result in results if result.status == REFUSED)
    errors = sum(1 for result in results if result.status == ERROR)
    matches = sum(1 for result in results if result.action_match)
    distances = [result.error_px for result in results if result.error_px is not None]
    latencies = [result.latency_ms for result in results]
    inside = [result.inside_box for result in results if result.inside_box is not None]

    return BenchMetrics(
        items=total,
        hits=hits,
        misses=misses,
        refusals=refusals,
        errors=errors,
        json_validity=(total - errors) / total,
        hit_rate=hits / total,
        action_agreement=matches / total,
        refusal_rate=refusals / total,
        mean_error_px=(sum(distances) / len(distances)) if distances else None,
        p50_ms=percentile(latencies, 50),
        p95_ms=percentile(latencies, 95),
        # Denominator is every question, not every parsed answer: an item that never produced a point
        # did not land inside the control, and dividing by parsed answers only flatters a broken model.
        inside_rate=(sum(1 for value in inside if value) / total) if inside else None,
    )


def _verdict(record: dict) -> str:
    metrics = record.get("metrics", {})
    verdict = metrics.get("verdict")
    if isinstance(verdict, str):
        return verdict
    items = int(metrics.get("items", 0) or 0)
    errors = int(metrics.get("errors", 0) or 0)
    if items and errors >= items:
        return "unsupported"
    return "partial" if errors else "scored"


def leaderboard(records: list[dict]) -> list[dict]:
    """Highest hit rate first, then lowest p95 latency. Unsupported runs are not ranked."""
    rows = []
    for record in records:
        verdict = _verdict(record)
        if verdict == "unsupported":
            continue
        metrics = record.get("metrics", {})
        rows.append(
            {
                "name": record.get("name", "?"),
                "verdict": verdict,
                "hit_rate": metrics.get("hit_rate", 0.0),
                "action_agreement": metrics.get("action_agreement", 0.0),
                "json_validity": metrics.get("json_validity", 0.0),
                "p95_ms": metrics.get("p95_ms", 0.0),
                "refusal_rate": metrics.get("refusal_rate", 0.0),
            }
        )
    rows.sort(key=lambda row: (-row["hit_rate"], row["p95_ms"]))
    return rows


def unsupported_runs(records: list[dict]) -> list[dict]:
    """Runs that could not be scored at all, with the evidence that says why."""
    rows = []
    for record in records:
        if _verdict(record) != "unsupported":
            continue
        metrics = record.get("metrics", {})
        rows.append(
            {
                "name": record.get("name", "?"),
                "errors": int(metrics.get("errors", 0) or 0),
                "items": int(metrics.get("items", 0) or 0),
            }
        )
    rows.sort(key=lambda row: row["name"])
    return rows


def pareto_front(records: list[dict]) -> list[dict]:
    """Non-dominated runs on (hit rate ↑, p95 latency ↓), scored runs only."""
    points = [
        (
            record.get("name", "?"),
            record.get("metrics", {}).get("hit_rate", 0.0),
            record.get("metrics", {}).get("p95_ms", float("inf")),
        )
        for record in records
        if _verdict(record) != "unsupported"
    ]
    front = []
    for name, hit_rate, p95 in points:
        dominated = any(
            other_hit >= hit_rate
            and other_p95 <= p95
            and (other_hit > hit_rate or other_p95 < p95)
            for other_name, other_hit, other_p95 in points
            if other_name != name
        )
        if not dominated:
            front.append({"name": name, "hit_rate": hit_rate, "p95_ms": p95})
    front.sort(key=lambda row: (-row["hit_rate"], row["p95_ms"]))
    return front
