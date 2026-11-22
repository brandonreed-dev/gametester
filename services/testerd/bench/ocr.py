"""OCR scoring: HUD crops with known text (FR-12.10 lists OCR as a bench metric).

Grounding asks *where*; OCR asks *what*. They need different corpora and different metrics, and
conflating them scores the wrong task: a document-OCR model handed a target-point corpus looks
broken, and a grounding model asked to transcribe looks illiterate.

Scoring is deliberately blunt: normalised exact match, character error rate, and line recall. A HUD
line either reads "HEALTH 87" or it does not; partial credit per character hides the failure that
matters (a number read as another number).
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

WIDTH = 640
HEIGHT = 360


class OcrCorpusError(ValueError):
    """The corpus is invalid; the message names the item and the field."""


@dataclass(frozen=True)
class OcrItem:
    id: str
    image: Path
    lines: tuple[str, ...]


@dataclass(frozen=True)
class OcrResult:
    item_id: str
    expected: tuple[str, ...]
    actual: str
    exact: bool
    cer: float
    line_recall: float
    latency_ms: float
    error: str | None = None

    def as_dict(self) -> dict:
        return {
            "id": self.item_id,
            "expected": list(self.expected),
            "actual": self.actual,
            "exact": self.exact,
            "cer": round(self.cer, 4),
            "line_recall": round(self.line_recall, 4),
            "latency_ms": round(self.latency_ms, 2),
            "error": self.error,
        }


@dataclass(frozen=True)
class OcrMetrics:
    items: int
    exact_rate: float
    mean_cer: float
    line_recall: float
    p50_ms: float
    p95_ms: float
    errors: int = 0

    def as_dict(self) -> dict:
        return {
            "items": self.items,
            "exact_rate": round(self.exact_rate, 4),
            "mean_cer": round(self.mean_cer, 4),
            "line_recall": round(self.line_recall, 4),
            "p50_ms": round(self.p50_ms, 2),
            "p95_ms": round(self.p95_ms, 2),
            "errors": self.errors,
        }

    def render(self) -> str:
        return (
            f"exact {self.exact_rate * 100:5.1f}% · CER {self.mean_cer:5.3f} · "
            f"lines {self.line_recall * 100:5.1f}% · "
            f"p50 {self.p50_ms:7.1f}ms · p95 {self.p95_ms:7.1f}ms · {self.items} item(s)"
        )


def normalise(text: str) -> str:
    """Case and punctuation are not what OCR is being judged on; letters and digits are."""
    cleaned = "".join(char.lower() if char.isalnum() else " " for char in text)
    return " ".join(cleaned.split())


def levenshtein(left: str, right: str) -> int:
    if left == right:
        return 0
    if not left:
        return len(right)
    if not right:
        return len(left)
    previous = list(range(len(right) + 1))
    for i, a in enumerate(left, start=1):
        current = [i]
        for j, b in enumerate(right, start=1):
            current.append(
                min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (a != b))
            )
        previous = current
    return previous[-1]


def character_error_rate(expected: str, actual: str) -> float:
    reference = normalise(expected)
    if not reference:
        return 0.0 if not normalise(actual) else 1.0
    return levenshtein(reference, normalise(actual)) / len(reference)


def line_recall(expected_lines: tuple[str, ...], actual: str) -> float:
    """Fraction of expected lines that appear (normalised) anywhere in the transcription."""
    if not expected_lines:
        return 1.0
    haystack = normalise(actual)
    found = sum(1 for line in expected_lines if normalise(line) in haystack)
    return found / len(expected_lines)


def score_text(expected_lines: tuple[str, ...], actual: str) -> tuple[bool, float, float]:
    joined = "\n".join(expected_lines)
    exact = normalise(actual) == normalise(joined)
    return exact, character_error_rate(joined, actual), line_recall(expected_lines, actual)


class OcrCorpus:
    def __init__(self, root: Path, items: list[OcrItem]) -> None:
        self.root = root
        self.items = items

    @classmethod
    def from_dir(cls, directory: str | Path) -> "OcrCorpus":
        root = Path(directory)
        manifest = root / "corpus.json"
        if not manifest.exists():
            raise OcrCorpusError(f"no corpus.json in {root}")
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise OcrCorpusError(f"corpus.json: {exc}") from exc
        raw_items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(raw_items, list) or not raw_items:
            raise OcrCorpusError("corpus.json: 'items' must be a non-empty list")

        items: list[OcrItem] = []
        for index, raw in enumerate(raw_items):
            where = f"items[{index}]"
            if not isinstance(raw, dict):
                raise OcrCorpusError(f"{where}: expected an object")
            image = raw.get("image")
            lines = raw.get("lines")
            if not isinstance(image, str) or not image.strip():
                raise OcrCorpusError(f"{where}: 'image' is required")
            if not isinstance(lines, list) or not lines or not all(
                isinstance(line, str) and line.strip() for line in lines
            ):
                raise OcrCorpusError(f"{where}: 'lines' must be a non-empty list of strings")
            path = root / image
            if not path.exists():
                raise OcrCorpusError(f"{where}: image not found: {path}")
            items.append(OcrItem(str(raw.get("id") or f"item_{index}"), path, tuple(lines)))
        return cls(root, items)


def make_ocr_corpus(root: str | Path) -> OcrCorpus:
    """Four synthetic HUD crops with known text, drawn at a readable size."""
    root = Path(root)
    (root / "frames").mkdir(parents=True, exist_ok=True)
    screens = [
        ("hud", ["LEVEL 3", "SCORE 1250", "HEALTH 87"]),
        ("pause", ["PAUSED", "RESUME", "SETTINGS"]),
        ("collect", ["COINS 12/20", "TIME 01:45"]),
        ("gameover", ["GAME OVER", "TAP TO RETRY"]),
    ]
    font = ImageFont.load_default(size=40)
    items = []
    for name, lines in screens:
        image = Image.new("RGB", (WIDTH, HEIGHT), (18, 20, 26))
        draw = ImageDraw.Draw(image)
        y = 48
        for line in lines:
            draw.text((48, y), line, fill=(240, 240, 240), font=font)
            y += 84
        relative = f"frames/{name}.png"
        image.save(root / relative)
        items.append({"id": name, "image": relative, "lines": lines})

    (root / "corpus.json").write_text(
        json.dumps({"version": 1, "items": items}, indent=2), encoding="utf-8"
    )
    return OcrCorpus.from_dir(root)


@dataclass(frozen=True)
class OcrRun:
    name: str
    runtime: str
    corpus: str
    started_at: str
    results: tuple[OcrResult, ...]
    metrics: OcrMetrics

    def as_dict(self) -> dict:
        return {
            "kind": "ocr",
            "name": self.name,
            "runtime": self.runtime,
            "corpus": self.corpus,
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


class OcrRunner:
    """Ask a model to transcribe each crop, then score the text."""

    def __init__(self, transcribe, corpus: OcrCorpus, *, name: str, runtime: str = "http") -> None:
        self.transcribe = transcribe
        self.corpus = corpus
        self.name = name
        self.runtime = runtime

    def run(self) -> OcrRun:
        from datetime import datetime, timezone

        from ..metrics import percentile
        from .corpus import load_frame

        started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        results: list[OcrResult] = []
        for item in self.corpus.items:
            frame = load_frame(item.image)
            clock_start = time.perf_counter()
            error = None
            text = ""
            try:
                text = self.transcribe(frame)
            except Exception as exc:  # noqa: BLE001 - recorded per item, not raised
                error = f"{type(exc).__name__}: {str(exc)[:200]}"
            latency = (time.perf_counter() - clock_start) * 1000.0
            if error is None:
                exact, cer, recall = score_text(item.lines, text)
            else:
                exact, cer, recall = False, 1.0, 0.0
            results.append(
                OcrResult(item.id, item.lines, text, exact, cer, recall, latency, error)
            )

        latencies = [result.latency_ms for result in results]
        metrics = OcrMetrics(
            items=len(results),
            exact_rate=sum(1 for result in results if result.exact) / len(results),
            mean_cer=sum(result.cer for result in results) / len(results),
            line_recall=sum(result.line_recall for result in results) / len(results),
            p50_ms=percentile(latencies, 0.5),
            p95_ms=percentile(latencies, 0.95),
            errors=sum(1 for result in results if result.error),
        )
        return OcrRun(
            name=self.name,
            runtime=self.runtime,
            corpus=str(self.corpus.root),
            started_at=started_at,
            results=tuple(results),
            metrics=metrics,
        )

