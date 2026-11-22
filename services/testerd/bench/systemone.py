"""Calibrated-decision scoring for `/v1/systemone` models (ADR-036).

The model answers typed questions with probabilities, so the bench scores three things: whether the
argmax/score is right, how far the probability vector is from the truth (Brier), and how fast it
answers. A confident wrong answer is worse than an unsure right one, and only the Brier score sees the
difference.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path

from ..cognition.systemone import choice, score

SCREENS = {"menu": "a main menu with buttons", "gameplay": "in-game action",
           "paused": "a pause overlay", "shop": "a shop with items for sale"}

TASKS = (
    {"id": "menu", "type": "choice", "expect": "menu",
     "state": "Main menu with Play, Settings and Quit.",
     "question": choice("Which screen is showing?", SCREENS)},
    {"id": "gameplay", "type": "choice", "expect": "gameplay",
     "state": "In-game HUD showing health, ammo and a minimap.",
     "question": choice("Which screen is showing?", SCREENS)},
    {"id": "paused", "type": "choice", "expect": "paused",
     "state": "Pause overlay with Resume, Restart and Quit.",
     "question": choice("Which screen is showing?", SCREENS)},
    {"id": "shop", "type": "choice", "expect": "shop",
     "state": "Item shop with a grid of weapons and a gold balance.",
     "question": choice("Which screen is showing?", SCREENS)},
    {"id": "hud_critical", "type": "choice", "expect": "critical",
     "state": "In-game HUD with critically low health and no ammo.",
     "question": choice(
         "What is the player's condition?",
         {"critical": "health almost gone, no ammo", "healthy": "health and ammo are fine"},
     )},
    {"id": "urgency_idle", "type": "score", "expect": (0, 1),
     "state": "Main menu with Play, Settings and Quit.",
     "question": score("How urgent is input?",
                       ["nothing to do", "can wait", "act soon", "act now"])},
    {"id": "urgency_critical", "type": "score", "expect": (2, 3),
     "state": "In-game HUD with critically low health and no ammo.",
     "question": score("How urgent is input?",
                       ["nothing to do", "can wait", "act soon", "act now"])},
    {"id": "goal", "type": "choice", "expect": "collect",
     "state": "Gameplay: the player has 4 coins and 6 remain on the platform.",
     "question": choice(
         "What should the player do next?",
         {"collect": "pick up the remaining coins", "quit": "stop playing",
          "shop": "open the shop", "heal": "find health"},
     )},
)


@dataclass(frozen=True)
class SystemOneResult:
    task_id: str
    kind: str
    predicted: str | int | None
    expected: object
    correct: bool
    confidence: float | None
    brier: float | None
    latency_ms: float
    error: str | None = None

    def as_dict(self) -> dict:
        return {
            "id": self.task_id,
            "type": self.kind,
            "predicted": self.predicted,
            "expected": self.expected if not isinstance(self.expected, tuple) else list(self.expected),
            "correct": self.correct,
            "confidence": None if self.confidence is None else round(self.confidence, 4),
            "brier": None if self.brier is None else round(self.brier, 4),
            "latency_ms": round(self.latency_ms, 2),
            "error": self.error,
        }


@dataclass(frozen=True)
class SystemOneMetrics:
    items: int
    correct_rate: float
    brier: float | None
    mean_confidence: float | None
    p50_ms: float
    p95_ms: float
    verdict: str
    errors: int = 0

    def as_dict(self) -> dict:
        return {
            "items": self.items,
            "correct_rate": round(self.correct_rate, 4),
            "brier": None if self.brier is None else round(self.brier, 4),
            "mean_confidence": None if self.mean_confidence is None else round(self.mean_confidence, 4),
            "p50_ms": round(self.p50_ms, 2),
            "p95_ms": round(self.p95_ms, 2),
            "verdict": self.verdict,
            "errors": self.errors,
        }

    def render(self) -> str:
        brier = "-" if self.brier is None else f"{self.brier:.4f}"
        confidence = "-" if self.mean_confidence is None else f"{self.mean_confidence:.3f}"
        return (
            f"correct {self.correct_rate * 100:5.1f}% · Brier {brier} · confidence {confidence} · "
            f"p50 {self.p50_ms:6.1f}ms · p95 {self.p95_ms:6.1f}ms · {self.items} question(s) · "
            f"{self.verdict}"
        )


@dataclass(frozen=True)
class SystemOneRun:
    name: str
    results: tuple[SystemOneResult, ...]
    metrics: SystemOneMetrics

    def as_dict(self) -> dict:
        return {
            "kind": "systemone",
            "name": self.name,
            "metrics": self.metrics.as_dict(),
            "items": [result.as_dict() for result in self.results],
        }

    def render(self) -> str:
        return f"{self.name}: {self.metrics.render()}"

    def save(self, directory: str | Path) -> Path:
        root = Path(directory)
        root.mkdir(parents=True, exist_ok=True)
        path = root / f"{_safe(self.name)}.json"
        path.write_text(json.dumps(self.as_dict(), indent=2), encoding="utf-8")
        return path


def _safe(value: str) -> str:
    cleaned = "".join(char if char.isalnum() or char in "-_." else "_" for char in value)
    return cleaned or "systemone"


def _percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, int(round(fraction * (len(ordered) - 1)))))
    return ordered[index]


class SystemOneRunner:
    def __init__(self, decide, *, name: str, tasks=TASKS) -> None:
        self._decide = decide
        self.name = name
        self.tasks = tasks

    def run(self) -> SystemOneRun:
        results = []
        latencies = []
        briers = []
        confidences = []
        for task in self.tasks:
            started = time.perf_counter()
            answer = None
            error = None
            try:
                answers = self._decide(task["state"], {"q": task["question"]})
                answer = answers.get("q") or next(iter(answers.values()))
                if not isinstance(answer, dict):
                    raise ValueError("answer is not an object")
            except Exception as exc:  # noqa: BLE001 - recorded per task
                error = f"{type(exc).__name__}: {str(exc)[:160]}"
            latency = (time.perf_counter() - started) * 1000.0
            latencies.append(latency)

            if error is not None or answer is None:
                results.append(
                    SystemOneResult(task["id"], task["type"], None, task["expect"], False, None, None,
                                    latency, error)
                )
                continue

            probabilities = answer.get("probabilities") or {}
            confidence = answer.get("confidence")
            brier = None
            if task["type"] == "choice":
                predicted = answer.get("choice")
                correct = predicted == task["expect"]
                if probabilities:
                    one_hot = {label: 1.0 if label == task["expect"] else 0.0 for label in probabilities}
                    brier = sum(
                        (float(p) - one_hot[label]) ** 2 for label, p in probabilities.items()
                    )
                    briers.append(brier)
            else:
                predicted = answer.get("score")
                low, high = task["expect"]
                correct = isinstance(predicted, (int, float)) and low <= float(predicted) <= high
            if isinstance(confidence, (int, float)):
                confidences.append(float(confidence))
            results.append(
                SystemOneResult(
                    task["id"],
                    task["type"],
                    predicted,
                    task["expect"],
                    correct,
                    confidence if isinstance(confidence, (int, float)) else None,
                    brier,
                    latency,
                    None,
                )
            )

        errors = sum(1 for result in results if result.error)
        correct = sum(1 for result in results if result.correct)
        verdict = "unsupported" if errors == len(results) else ("degraded" if errors else "scored")
        metrics = SystemOneMetrics(
            items=len(results),
            correct_rate=correct / len(results) if results else 0.0,
            brier=(sum(briers) / len(briers)) if briers else None,
            mean_confidence=(sum(confidences) / len(confidences)) if confidences else None,
            p50_ms=_percentile(latencies, 0.5),
            p95_ms=_percentile(latencies, 0.95),
            verdict=verdict,
            errors=errors,
        )
        return SystemOneRun(self.name, tuple(results), metrics)

