"""Embedding quality for the embedder slot: retrieval on screen states, not vibes.

The embedder is asked nearest-neighbour questions — "is this screen new?", "which known state is this
closest to?" — so the bench scores nearest-neighbour behaviour. Every paraphrase of a screen must be
closest to that screen's own reference sentence, and the *margin* over the runner-up is reported too:
a correct answer by 0.001 is a coin flip that happened to land right, and a threshold built on it will
flip as soon as the wording changes.

Scoring is cosine on direction, and the raw vector norms are reported separately because servers
disagree about normalisation; downstream code that assumes unit vectors deserves to know.
"""
from __future__ import annotations

import json
import math
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

STATES: dict[str, tuple[str, ...]] = {
    "main_menu": (
        "Main menu with Play, Settings and Quit",
        "Start screen offering Play, Settings and Quit",
        "Title screen: Play button above Settings and Quit",
        "The game's front menu, before any gameplay",
    ),
    "hud_gameplay": (
        "In-game HUD showing health, ammo and a minimap",
        "Gameplay overlay with a health bar, ammo counter and minimap",
        "Playing the level; HUD reads health, ammo and the minimap",
        "Action view with HUD elements for health, bullets and map",
    ),
    "pause_menu": (
        "Pause overlay with Resume, Restart and Quit",
        "Game paused; menu offers Resume, Restart and Quit",
        "Paused screen with buttons to resume, restart or quit",
        "Overlay shown while paused, with three options",
    ),
    "shop": (
        "Item shop with a grid of weapons and a gold balance",
        "Store grid of purchasable weapons and the player's gold",
        "Buy screen: weapon tiles with prices and a gold counter",
        "Merchant interface selling guns for gold",
    ),
    "inventory": (
        "Inventory screen with item slots and an equip button",
        "Backpack grid of item slots and an equip action",
        "Inventory panel listing items, with equip selected",
        "Player inventory: slots and an Equip button",
    ),
    "dialog": (
        "Character dialogue box with a portrait and two reply choices",
        "Conversation window showing a portrait and two answers",
        "NPC speaking; portrait on the left, two reply options",
        "Dialogue overlay with two selectable responses",
    ),
    "map_screen": (
        "Full-screen map with waypoints and a legend",
        "Map view showing waypoint markers and a legend",
        "Large map with objectives marked and a legend panel",
        "World map screen with waypoints",
    ),
    "level_complete": (
        "Level complete summary with stars, score and a Next button",
        "Victory screen showing star rating, final score and Next",
        "Stage cleared: stars, points and a Next button",
        "End-of-level results with stars and a score",
    ),
    # The two that a bag-of-words embedder should find *close*: the numbers are the only difference.
    "hud_critical": (
        "In-game HUD with critically low health and no ammo",
        "HUD flashing low health, ammo empty",
        "Gameplay HUD showing 5 health and zero bullets",
        "Health almost gone; no ammo left on the HUD",
    ),
}


class EmbeddingError(RuntimeError):
    """The endpoint answered, but not with an embedding."""


@dataclass(frozen=True)
class EmbeddingItem:
    id: str
    state: str
    text: str
    reference: bool


def corpus_items(states: dict[str, tuple[str, ...]] | None = None) -> list[EmbeddingItem]:
    items = []
    for state, texts in (states or STATES).items():
        for index, text in enumerate(texts):
            items.append(EmbeddingItem(f"{state}/{index}", state, text, index == 0))
    return items


@dataclass(frozen=True)
class EmbeddingConfig:
    url: str = "http://127.0.0.1:8080/v1/embeddings"
    model: str = "local"
    timeout_s: float = 60.0


class HttpEmbeddingModel:
    """Minimal `/v1/embeddings` client; llama.cpp returns `data[0].embedding`."""

    def __init__(self, config: EmbeddingConfig | None = None, *, opener=None) -> None:
        self.config = config or EmbeddingConfig()
        # A local model server must never be reached through the system proxy. `urllib` honours
        # HTTP_PROXY even for 127.0.0.1; on this machine that turned every embedding call into a
        # dropped connection to the corporate proxy. Same guard as the chat, OCR and text clients.
        if opener is None:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({})).open
        self._open = opener

    def embed(self, text: str) -> list[float]:
        body = json.dumps({"model": self.config.model, "input": text}).encode("utf-8")
        request = urllib.request.Request(
            self.config.url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with self._open(request, timeout=self.config.timeout_s) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:200]
            raise EmbeddingError(f"HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise EmbeddingError(str(exc)) from exc

        vector = _extract(payload)
        if not vector:
            raise EmbeddingError(f"no vector in response: {str(payload)[:160]}")
        if not all(isinstance(value, (int, float)) for value in vector):
            raise EmbeddingError("embedding contains non-numeric values")
        return [float(value) for value in vector]


def _extract(payload) -> list | None:
    if isinstance(payload, dict):
        data = payload.get("data")
        if isinstance(data, list) and data:
            first = data[0]
            if isinstance(first, dict) and isinstance(first.get("embedding"), list):
                return first["embedding"]
            if isinstance(first, list):
                return first
        if isinstance(payload.get("embedding"), list):
            return payload["embedding"]
    return None


def cosine(left: list[float], right: list[float]) -> float:
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    norm_left = math.sqrt(sum(a * a for a in left))
    norm_right = math.sqrt(sum(b * b for b in right))
    if norm_left == 0.0 or norm_right == 0.0:
        return 0.0
    return dot / (norm_left * norm_right)


@dataclass(frozen=True)
class EmbeddingResult:
    item_id: str
    state: str
    reference: bool
    predicted: str | None
    top1: float | None
    margin: float | None
    norm: float | None
    latency_ms: float
    error: str | None = None

    @property
    def correct(self) -> bool:
        return self.predicted == self.state

    def as_dict(self) -> dict:
        return {
            "id": self.item_id,
            "state": self.state,
            "reference": self.reference,
            "predicted": self.predicted,
            "correct": self.correct,
            "top1": None if self.top1 is None else round(self.top1, 4),
            "margin": None if self.margin is None else round(self.margin, 4),
            "norm": None if self.norm is None else round(self.norm, 4),
            "latency_ms": round(self.latency_ms, 2),
            "error": self.error,
        }


@dataclass(frozen=True)
class EmbeddingMetrics:
    items: int
    states: int
    top1_rate: float
    mean_margin: float
    min_margin: float
    separation: float
    dim: int | None
    norm_mean: float | None
    p50_ms: float
    p95_ms: float
    verdict: str
    errors: int = 0

    def as_dict(self) -> dict:
        return {
            "items": self.items,
            "states": self.states,
            "top1_rate": round(self.top1_rate, 4),
            "mean_margin": round(self.mean_margin, 4),
            "min_margin": round(self.min_margin, 4),
            "separation": round(self.separation, 4),
            "dim": self.dim,
            "norm_mean": None if self.norm_mean is None else round(self.norm_mean, 4),
            "p50_ms": round(self.p50_ms, 2),
            "p95_ms": round(self.p95_ms, 2),
            "verdict": self.verdict,
            "errors": self.errors,
        }

    def render(self) -> str:
        dim = "-" if self.dim is None else str(self.dim)
        return (
            f"top1 {self.top1_rate * 100:5.1f}% · margin {self.mean_margin:+.3f} "
            f"(min {self.min_margin:+.3f}) · separation {self.separation:+.3f} · dim {dim} · "
            f"p50 {self.p50_ms:5.1f}ms · p95 {self.p95_ms:5.1f}ms · {self.items} text(s) · "
            f"{self.verdict}"
        )



def _percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, int(round(fraction * (len(ordered) - 1)))))
    return ordered[index]


@dataclass(frozen=True)
class EmbeddingRun:
    name: str
    results: tuple[EmbeddingResult, ...]
    metrics: EmbeddingMetrics
    runtime: str = "http"

    def as_dict(self) -> dict:
        return {
            "kind": "embeddings",
            "name": self.name,
            "runtime": self.runtime,
            "metrics": self.metrics.as_dict(),
            "results": [result.as_dict() for result in self.results],
        }

    def render(self) -> str:
        return f"{self.name}: {self.metrics.render()}"

    def save(self, directory: str | Path) -> Path:
        root = Path(directory)
        root.mkdir(parents=True, exist_ok=True)
        path = root / f"{_safe_name(self.name)}.json"
        path.write_text(json.dumps(self.as_dict(), indent=2), encoding="utf-8")
        return path


def _safe_name(value: str) -> str:
    cleaned = "".join(char if char.isalnum() or char in "-_." else "_" for char in value)
    return cleaned or "embeddings"


class EmbeddingRunner:
    def __init__(
        self, embed, *, name: str, states=None, runtime: str = "http", prefix: str = ""
    ) -> None:
        self._embed = embed
        self.name = name
        self.states = states or STATES
        self.runtime = runtime
        # Some embedders are trained with an instruction prefix (`search_document: ` for nomic).
        # It changes the vector, so it is part of the measurement, not a formatting detail.
        self.prefix = prefix

    def run(self) -> EmbeddingRun:
        items = corpus_items(self.states)
        vectors: dict[str, list[float]] = {}
        results: list[EmbeddingResult] = []
        latencies: list[float] = []
        dims: dict[int, int] = {}

        for item in items:
            started = time.perf_counter()
            norm = None
            error = None
            try:
                vector = list(self._embed(self.prefix + item.text))
                if not vector:
                    raise EmbeddingError("empty vector")
                stacked = all(isinstance(value, (int, float)) for value in vector)
                if not stacked:
                    raise EmbeddingError("non-numeric vector")
                norm = math.sqrt(sum(value * value for value in vector))
                dims[len(vector)] = dims.get(len(vector), 0) + 1
                vectors[item.id] = [float(value) for value in vector]
            except Exception as exc:  # noqa: BLE001 - one bad item must not lose the run
                error = str(exc)[:200]
            latency_ms = (time.perf_counter() - started) * 1000.0
            latencies.append(latency_ms)
            results.append(
                EmbeddingResult(
                    item_id=item.id,
                    state=item.state,
                    reference=item.reference,
                    predicted=None,
                    top1=None,
                    margin=None,
                    norm=norm,
                    latency_ms=latency_ms,
                    error=error,
                )
            )

        references = {
            item.state: vectors[item.id]
            for item in items
            if item.reference and item.id in vectors
        }
        scored: list[EmbeddingResult] = []
        intra: list[float] = []
        inter: list[float] = []
        for result, item in zip(results, items):
            vector = vectors.get(item.id)
            if vector is None:
                scored.append(result)
                continue
            sims = {state: cosine(vector, ref) for state, ref in references.items()}
            own = sims.get(item.state, 0.0)
            others = sorted((value for state, value in sims.items() if state != item.state), reverse=True)
            best_other = others[0] if others else 0.0
            predicted = max(sims, key=sims.get) if sims else None
            scored.append(
                EmbeddingResult(
                    item_id=result.item_id,
                    state=result.state,
                    reference=result.reference,
                    predicted=predicted,
                    top1=own,
                    margin=own - best_other,
                    norm=result.norm,
                    latency_ms=result.latency_ms,
                    error=result.error,
                )
            )
            intra.append(own)
            inter.extend(value for state, value in sims.items() if state != item.state)

        errors = sum(1 for result in results if result.error)
        correct = sum(1 for result in scored if result.correct)
        margins = [result.margin for result in scored if result.margin is not None]
        norms = [result.norm for result in scored if result.norm is not None]
        dim = max(dims, key=dims.get) if dims else None
        verdict = "unsupported" if errors == len(results) else ("degraded" if errors else "scored")
        metrics = EmbeddingMetrics(
            items=len(results),
            states=len({item.state for item in items}),
            top1_rate=correct / len(results) if results else 0.0,
            mean_margin=sum(margins) / len(margins) if margins else 0.0,
            min_margin=min(margins) if margins else 0.0,
            separation=(sum(intra) / len(intra) if intra else 0.0)
            - (sum(inter) / len(inter) if inter else 0.0),
            dim=dim,
            norm_mean=sum(norms) / len(norms) if norms else None,
            p50_ms=_percentile(latencies, 0.5),
            p95_ms=_percentile(latencies, 0.95),
            verdict=verdict,
            errors=errors,
        )
        return EmbeddingRun(self.name, tuple(scored), metrics, self.runtime)

