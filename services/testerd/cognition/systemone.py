"""SystemOne / Laya decision models over llama.cpp's `/v1/systemone` (ADR-036).

These models do not generate text. They take a state and a set of typed questions and return a
probability for each allowed answer, in one forward pass — so there is nothing to parse and nothing to
hallucinate. llama.cpp exposes the same model it refuses to serve on `/v1/chat/completions` (d1-Omni
answers "This model is a decision model without text generation, use /v1/systemone") through this
endpoint, and the request shape is strict: every question needs `instructions`, a `type` of `choice` or
`score`, and `criteria` (an object of label → description for `choice`, an array of 2–10 levels for
`score`).
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass


class SystemOneError(RuntimeError):
    """The endpoint answered, but not with decisions."""


@dataclass(frozen=True)
class SystemOneConfig:
    url: str = "http://127.0.0.1:8080/v1/systemone"
    timeout_s: float = 60.0


def choice(instructions: str, criteria: dict[str, str]) -> dict:
    return {"instructions": instructions, "type": "choice", "criteria": dict(criteria)}


def score(instructions: str, criteria) -> dict:
    return {"instructions": instructions, "type": "score", "criteria": list(criteria)}


class SystemOneClient:
    """Minimal client: one state, named questions in, `answers` out."""

    def __init__(self, config: SystemOneConfig | None = None, *, opener=None) -> None:
        self.config = config or SystemOneConfig()
        # Loopback must bypass HTTP_PROXY; the same trap the chat, OCR, text and embeddings clients hit.
        if opener is None:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({})).open
        self._open = opener
        self.calls = 0

    def decide(self, state: str, questions: dict[str, dict]) -> dict:
        if not state:
            raise ValueError("state must be a non-empty string")
        if not questions:
            raise ValueError("questions must be a non-empty object")
        body = json.dumps({"state": state, "questions": questions}).encode("utf-8")
        request = urllib.request.Request(
            self.config.url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        self.calls += 1
        try:
            with self._open(request, timeout=self.config.timeout_s) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            raise SystemOneError(f"HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise SystemOneError(str(exc)) from exc

        answers = payload.get("answers") if isinstance(payload, dict) else None
        if not isinstance(answers, dict) or not answers:
            raise SystemOneError(f"no answers in response: {str(payload)[:200]}")
        return answers
