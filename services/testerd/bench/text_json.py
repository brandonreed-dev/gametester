"""Text-only structured-output scoring (the router and planner roles).

Every JSON probe so far included an image, which left the text slots unresolvable: there was no
evidence that a small text model can answer with a schema at all. This bench asks the questions the
router and planner actually ask — pick an action, classify a state, choose a goal — and checks the
answer against a small schema: parse, required keys, types and enums.

"Valid" means *parseable JSON*; "actionable" means *the fields a caller can use*. A model that returns
`{"intent": "maybe"}` is valid and useless, and the two rates are reported separately for that reason.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path

from ..cognition.chat_model import extract_json
from ..cognition.text_prompts import TEXT_SYSTEM

SYSTEM = TEXT_SYSTEM

# `spec` per required key: a list is an enum, ("number", low, high) is a bounded number,
# "string" is a non-empty string.
TASKS = (
    {
        "id": "route_tap",
        "prompt": "The player should open the map. Choose the input action and confidence.\n"
        'Required: {"action": one of tap, hold, swipe, none; "confidence": 0..1}',
        "required": {"action": ["tap", "hold", "swipe", "none"], "confidence": ("number", 0, 1)},
        "expect": {"action": "tap"},
    },
    {
        "id": "route_none",
        "prompt": "The game is in a loading screen with no interactive elements. "
        "Choose the input action and confidence.\n"
        'Required: {"action": one of tap, hold, swipe, none; "confidence": 0..1}',
        "required": {"action": ["tap", "hold", "swipe", "none"], "confidence": ("number", 0, 1)},
        "expect": {"action": "none"},
    },
    {
        "id": "state_class",
        "prompt": "A screen shows a large 'CONTINUE' button and a small back arrow. "
        "Classify the state.\n"
        'Required: {"state": one of menu, gameplay, dialog, loading; "confidence": 0..1}',
        "required": {
            "state": ["menu", "gameplay", "dialog", "loading"],
            "confidence": ("number", 0, 1),
        },
        # No `expect`: a screen with CONTINUE is a dialog or a menu, and both are defensible.
    },
    {
        "id": "goal_pick",
        "prompt": "Goals: finish the tutorial, collect 10 coins, reach level 3. "
        "The tutorial is done and the player has 4 coins. Pick the next goal.\n"
        'Required: {"goal": one of finish the tutorial, collect 10 coins, reach level 3;'
        ' "reason": non-empty string}',
        "required": {
            "goal": ["finish the tutorial", "collect 10 coins", "reach level 3"],
            "reason": "string",
        },
        "expect": {"goal": "collect 10 coins"},
    },
    {
        "id": "retry_choice",
        "prompt": "The last three taps did nothing and the screen has not changed. "
        "Choose the recovery step.\n"
        'Required: {"step": one of retry, backtrack, restart_level, abort; "confidence": 0..1}',
        "required": {
            "step": ["retry", "backtrack", "restart_level", "abort"],
            "confidence": ("number", 0, 1),
        },
        # No `expect`: the recovery ladder allows retry-then-backtrack, and either is a valid first step.
    },
    {
        "id": "json_only",
        "prompt": 'Return {"ok": true} and nothing else.',
        "required": {"ok": [True]},
        "expect": {"ok": True},
    },
)


@dataclass(frozen=True)
class TextResult:
    task_id: str
    raw: str
    valid: bool
    actionable: bool
    reason: str
    latency_ms: float
    error: str | None = None
    correct: bool | None = None  # None for the tasks with no agreed answer
    reasoning_chars: int = 0
    finish_reason: str | None = None

    def as_dict(self) -> dict:
        return {
            "id": self.task_id,
            "raw": self.raw[:300],
            "valid": self.valid,
            "actionable": self.actionable,
            "correct": self.correct,
            "reason": self.reason,
            "latency_ms": round(self.latency_ms, 2),
            "error": self.error,
            "reasoning_chars": self.reasoning_chars,
            "finish_reason": self.finish_reason,
        }


@dataclass(frozen=True)
class TextMetrics:
    tasks: int
    valid_rate: float
    actionable_rate: float
    p50_ms: float
    p95_ms: float
    errors: int = 0
    scored_tasks: int = 0
    correct_rate: float | None = None

    def as_dict(self) -> dict:
        return {
            "tasks": self.tasks,
            "valid_rate": round(self.valid_rate, 4),
            "actionable_rate": round(self.actionable_rate, 4),
            "scored_tasks": self.scored_tasks,
            "correct_rate": (
                round(self.correct_rate, 4) if self.correct_rate is not None else None
            ),
            "p50_ms": round(self.p50_ms, 2),
            "p95_ms": round(self.p95_ms, 2),
            "errors": self.errors,
        }

    def render(self) -> str:
        correct = (
            f" · correct {self.correct_rate * 100:5.1f}% of {self.scored_tasks}"
            if self.correct_rate is not None
            else ""
        )
        return (
            f"valid {self.valid_rate * 100:5.1f}% · actionable {self.actionable_rate * 100:5.1f}%"
            f"{correct} · p50 {self.p50_ms:7.1f}ms · p95 {self.p95_ms:7.1f}ms · {self.tasks} task(s)"
        )


def check(payload: dict, required: dict) -> tuple[bool, str]:
    """Actionable means every required field is present, typed and in range."""
    for key, spec in required.items():
        if key not in payload:
            return False, f"missing {key}"
        value = payload[key]
        if isinstance(spec, list):
            if value not in spec:
                return False, f"{key}={value!r} not in {spec}"
        elif isinstance(spec, tuple) and spec[0] == "number":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return False, f"{key} is not a number"
            if not spec[1] <= float(value) <= spec[2]:
                return False, f"{key}={value} out of range"
        elif spec == "string":
            if not isinstance(value, str) or not value.strip():
                return False, f"{key} is not a non-empty string"
    return True, "ok"


def matches(payload: dict, expect: dict) -> bool:
    """Case- and whitespace-insensitive value comparison for the tasks with a known answer."""
    for key, expected in expect.items():
        actual = payload.get(key)
        if isinstance(expected, str):
            if not isinstance(actual, str) or " ".join(actual.lower().split()) != " ".join(
                expected.lower().split()
            ):
                return False
        elif actual != expected:
            return False
    return True


@dataclass(frozen=True)
class TextRun:
    name: str
    runtime: str
    started_at: str
    results: tuple[TextResult, ...]
    metrics: TextMetrics

    def as_dict(self) -> dict:
        return {
            "kind": "text",
            "name": self.name,
            "runtime": self.runtime,
            "started_at": self.started_at,
            "metrics": self.metrics.as_dict(),
            "items": [result.as_dict() for result in self.results],
        }

    def render(self) -> str:
        return f"{self.name}: {self.metrics.render()}"

    def save(self, directory: str | Path) -> Path:
        target = Path(directory)
        target.mkdir(parents=True, exist_ok=True)
        path = target / f"{self.name}.json"
        path.write_text(json.dumps(self.as_dict(), indent=2), encoding="utf-8")
        return path


class TextRunner:
    def __init__(self, complete, *, name: str, runtime: str = "http", tasks=TASKS) -> None:
        self.complete = complete
        self.name = name
        self.runtime = runtime
        self.tasks = tasks

    def run(self) -> TextRun:
        from datetime import datetime, timezone

        from ..metrics import percentile

        started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        results: list[TextResult] = []
        for task in self.tasks:
            clock_start = time.perf_counter()
            error = None
            raw = ""
            reasoning = ""
            finish_reason = None
            try:
                completion = self.complete(task["prompt"])
            except Exception as exc:  # noqa: BLE001 - recorded per task
                error = type(exc).__name__
            if error is None:
                if hasattr(completion, "text"):
                    raw = completion.text
                    reasoning = getattr(completion, "reasoning", "") or ""
                    finish_reason = getattr(completion, "finish_reason", None)
                else:
                    raw = str(completion)
            latency = (time.perf_counter() - clock_start) * 1000.0
            if error is not None:
                scored = task.get("expect") is not None
                results.append(
                    TextResult(
                        task["id"], "", False, False, f"error:{error}", latency, error,
                        False if scored else None,
                    )
                )
                continue
            if not raw.strip():
                # A reasoning model that ran out of tokens before answering is not the same failure
                # as a model that returned nothing; the bench has to say which one it saw.
                reason = "reasoning_only" if reasoning else "empty_response"
                scored = task.get("expect") is not None
                results.append(
                    TextResult(
                        task["id"], "", False, False, reason, latency, reason,
                        False if scored else None, len(reasoning), finish_reason,
                    )
                )
                continue
            try:
                payload = extract_json(raw)
            except Exception as exc:  # noqa: BLE001 - the reason is the score
                scored = task.get("expect") is not None
                results.append(
                    TextResult(
                        task["id"], raw, False, False, str(exc), latency, None,
                        False if scored else None,
                    )
                )
                continue
            actionable, reason = check(payload, task["required"])
            expect = task.get("expect")
            correct = None
            if expect is not None:
                correct = actionable and matches(payload, expect)
            results.append(
                TextResult(
                    task["id"], raw, True, actionable, reason, latency, None, correct,
                    len(reasoning), finish_reason,
                )
            )

        latencies = [result.latency_ms for result in results]
        scored = [result for result in results if result.correct is not None]
        metrics = TextMetrics(
            tasks=len(results),
            valid_rate=sum(1 for result in results if result.valid) / len(results),
            actionable_rate=sum(1 for result in results if result.actionable) / len(results),
            p50_ms=percentile(latencies, 0.5),
            p95_ms=percentile(latencies, 0.95),
            errors=sum(1 for result in results if result.error),
            scored_tasks=len(scored),
            correct_rate=(
                sum(1 for result in scored if result.correct) / len(scored) if scored else None
            ),
        )
        return TextRun(self.name, self.runtime, started_at, tuple(results), metrics)

