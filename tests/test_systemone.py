"""Calibrated decision models: the /v1/systemone client, scoring and slot wiring (ADR-036)."""
from __future__ import annotations

import json
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from testerd.bench.systemone import TASKS, SystemOneRunner
from testerd.cognition.systemone import (
    SystemOneClient,
    SystemOneConfig,
    SystemOneError,
    choice,
    score,
)
from testerd.runtime.measurements import candidates_from, load_systemone
from testerd.runtime.resolver import SlotResolver


def _client(handler_body, status: int = 200):
    class Response:
        def read(self):
            return json.dumps(handler_body).encode()

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    calls = []

    def opener(request, timeout=None):
        calls.append(json.loads(request.data.decode()))
        if status >= 400:
            raise urllib.error.HTTPError("u", status, "bad", {}, None)
        return Response()

    return SystemOneClient(SystemOneConfig(url="http://127.0.0.1:9/v1/systemone"), opener=opener), calls


def test_the_client_posts_state_and_typed_questions():
    client, calls = _client(
        {"answers": {"q": {"type": "choice", "choice": "menu", "confidence": 0.9,
                           "probabilities": {"menu": 0.9, "shop": 0.1}}}}
    )

    answers = client.decide("Main menu", {"q": choice("Which screen?", {"menu": "m", "shop": "s"})})

    assert answers["q"]["choice"] == "menu"
    body = calls[0]
    assert body["state"] == "Main menu"
    assert body["questions"]["q"]["type"] == "choice"
    assert body["questions"]["q"]["criteria"] == {"menu": "m", "shop": "s"}


def test_a_score_question_carries_its_levels():
    assert score("How urgent?", ["a", "b", "c"]) == {
        "instructions": "How urgent?",
        "type": "score",
        "criteria": ["a", "b", "c"],
    }


def test_http_errors_and_missing_answers_are_loud():
    client, _ = _client({"error": "bad"}, status=400)
    with pytest.raises(SystemOneError, match="400"):
        client.decide("state", {"q": choice("x", {"a": "a"})})

    client, _ = _client({"model": "x"})
    with pytest.raises(SystemOneError, match="no answers"):
        client.decide("state", {"q": choice("x", {"a": "a"})})


def _perfect(state: str, questions: dict) -> dict:
    task = next(
        task for task in TASKS
        if task["state"] == state and task["type"] == questions["q"]["type"]
    )
    question = questions["q"]
    if question["type"] == "choice":
        labels = list(question["criteria"])
        probabilities = {
            label: (0.95 if label == task["expect"] else 0.05 / max(1, len(labels) - 1))
            for label in labels
        }
        return {"q": {"type": "choice", "choice": task["expect"], "confidence": 0.95,
                      "probabilities": probabilities}}
    low, _ = task["expect"]
    return {"q": {"type": "score", "score": low, "confidence": 0.9,
                  "probabilities": {str(level): (0.9 if level == low else 0.1 / 3) for level in range(4)}}}


def test_the_runner_scores_choices_scores_brier_and_latency():
    run = SystemOneRunner(_perfect, name="perfect").run()

    assert run.metrics.verdict == "scored"
    assert run.metrics.correct_rate == 1.0
    assert run.metrics.brier is not None and run.metrics.brier < 0.01
    assert run.metrics.p95_ms >= 0.0
    assert run.metrics.errors == 0


def test_a_wrong_choice_lowers_the_rate_and_raises_the_brier():
    def wrong(state: str, questions: dict) -> dict:
        answer = _perfect(state, questions)["q"]
        if answer["type"] != "choice":
            return {"q": answer}
        labels = list(answer["probabilities"])
        wrong_label = next(label for label in labels if label != answer["choice"])
        probabilities = {wrong_label: 0.95}
        probabilities.update({label: 0.05 / (len(labels) - 1) for label in labels if label != wrong_label})
        return {"q": {**answer, "choice": wrong_label, "probabilities": probabilities}}

    run = SystemOneRunner(wrong, name="wrong").run()

    assert run.metrics.correct_rate < 1.0
    assert run.metrics.brier is not None and run.metrics.brier > 0.5


def test_all_errors_is_unsupported():
    def broken(_state: str, _questions: dict) -> dict:
        raise SystemOneError("connection refused")

    run = SystemOneRunner(broken, name="broken").run()

    assert run.metrics.verdict == "unsupported"
    assert run.metrics.errors == run.metrics.items


def _record(name: str, p95: float | None, verdict: str = "scored") -> dict:
    return {"kind": "systemone", "name": name, "metrics": {"verdict": verdict, "p95_ms": p95}}


def test_records_become_decision_candidates_only_when_scored(tmp_path):
    (tmp_path / "Julia-1-Q8_0.json").write_text(json.dumps(_record("Julia-1-Q8_0", 43.8)), encoding="utf-8")
    (tmp_path / "bad.json").write_text(
        json.dumps(_record("bad", 5.0, verdict="unsupported")), encoding="utf-8"
    )

    candidates = candidates_from([], systemone=load_systemone(tmp_path))
    by_alias = {candidate.alias: candidate for candidate in candidates}

    assert "decision" in by_alias["Julia-1-Q8_0"].capabilities
    assert by_alias["Julia-1-Q8_0"].p95_ms == 43.8
    assert "decision" not in by_alias["bad"].capabilities


def test_the_decision_slot_resolves_the_fast_model_and_refuses_the_slow_one():
    candidates = candidates_from(
        [],
        systemone={
            "Julia-1-Q8_0": _record("Julia-1-Q8_0", 43.8),
            "d1-Omni-2B-Q8_0": _record("d1-Omni-2B-Q8_0", 496.6),
        },
    )
    registry = {
        "router.decision": {
            "policy": "pinned",
            "requires": ["decision"],
            "constraints": {"max_latency_ms": 120},
            "candidates": ["Julia-1-Q8_0", "d1-Omni-2B-Q8_0"],
        }
    }

    decision = SlotResolver(candidates).resolve(registry)[0]

    assert decision.ok and decision.chosen == "Julia-1-Q8_0"
    assert ("d1-Omni-2B-Q8_0", "p95 497 ms > 120 ms") in decision.rejected


def test_the_cli_saves_a_record(tmp_path):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802 - stdlib naming
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length) or b"{}")
            question = body["questions"]["q"]
            if question["type"] == "choice":
                labels = list(question["criteria"])
                answer = {"type": "choice", "choice": labels[0], "confidence": 0.9,
                          "probabilities": {name: (0.9 if name == labels[0] else 0.1)
                                            for name in labels}}
            else:
                answer = {"type": "score", "score": 0, "confidence": 0.8,
                          "probabilities": {"0": 0.8}}
            raw = json.dumps({"answers": {"q": answer}}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    from testerd.cli import main

    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/v1/systemone"
        code = main(["systemone-bench", "--url", url, "--name", "stub", "--out", str(tmp_path)])
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    record = json.loads((tmp_path / "stub.json").read_text(encoding="utf-8"))
    assert record["kind"] == "systemone"
    assert record["metrics"]["verdict"] == "scored"
    assert record["metrics"]["items"] == 8
    assert code == 1  # the stub answers the first label, so it misses the agreed ones

