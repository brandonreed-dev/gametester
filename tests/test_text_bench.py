"""Text-only JSON bench: schema checking, runner and the adapter (router/planner roles)."""
from __future__ import annotations

import json

import pytest

from testerd.bench.text_json import (
    TASKS,
    TextRunner,
    check,
)
from testerd.cognition.text_model import HttpTextModel


def test_check_accepts_a_complete_answer():
    ok, reason = check(
        {"action": "tap", "confidence": 0.9},
        {"action": ["tap", "hold"], "confidence": ("number", 0, 1)},
    )

    assert ok is True and reason == "ok"


def test_check_names_the_field_that_failed():
    assert check({}, {"action": ["tap"]}) == (False, "missing action")
    assert check({"action": "maybe"}, {"action": ["tap"]})[0] is False
    assert check({"confidence": "high"}, {"confidence": ("number", 0, 1)}) == (
        False,
        "confidence is not a number",
    )
    assert check({"confidence": 2}, {"confidence": ("number", 0, 1)})[0] is False
    assert check({"reason": "  "}, {"reason": "string"})[0] is False


def test_the_runner_scores_valid_invalid_and_failing_tasks():
    answers = [
        '{"action": "tap", "confidence": 0.9}',
        "no json here",
        '```json\n{"state": "menu", "confidence": 0.8}\n```',
        '{"goal": "collect 10 coins", "reason": "the tutorial is done"}',
        '{"step": "backtrack", "confidence": 0.6}',
        '{"ok": true}',
    ]
    remaining = list(answers)

    def complete(prompt):
        return remaining.pop(0)

    run = TextRunner(complete, name="scripted").run()

    assert run.metrics.tasks == len(TASKS)
    assert run.metrics.valid_rate == pytest.approx(1 - 1 / 6)
    assert run.metrics.actionable_rate == pytest.approx(1 - 1 / 6)
    assert run.results[1].error is None and run.results[1].valid is False
    assert "no_json" in run.results[1].reason
    # Correctness only where the answer is agreed: route_tap, route_none, goal_pick, json_only.
    assert run.metrics.scored_tasks == 4
    assert run.metrics.correct_rate == pytest.approx(3 / 4)
    assert run.results[0].correct is True
    assert run.results[1].correct is False
    assert run.results[2].correct is None  # no agreed answer for the state task


def test_matches_ignores_case_and_spacing_only():
    from testerd.bench.text_json import matches

    assert matches({"goal": "Collect  10 coins"}, {"goal": "collect 10 coins"}) is True
    assert matches({"goal": "reach level 3"}, {"goal": "collect 10 coins"}) is False
    assert matches({"ok": True}, {"ok": True}) is True
    assert matches({"ok": "true"}, {"ok": True}) is False


def test_a_transport_error_is_counted_not_raised():
    def complete(prompt):
        raise RuntimeError("model exploded")

    run = TextRunner(complete, name="dead").run()

    assert run.metrics.errors == len(TASKS)
    assert run.metrics.actionable_rate == 0.0
    assert all(result.error == "RuntimeError" for result in run.results)


def test_the_run_saves_a_json_report(tmp_path):
    run = TextRunner(lambda prompt: '{"ok": true}', name="saved").run()

    path = run.save(tmp_path)
    payload = json.loads(path.read_text())

    assert payload["kind"] == "text"
    assert payload["metrics"]["tasks"] == len(TASKS)
    assert payload["items"][0]["raw"]


def test_the_adapter_reports_reasoning_separately():
    class Response:
        def read(self):
            return json.dumps(
                {
                    "choices": [
                        {
                            "finish_reason": "length",
                            "message": {"content": "", "reasoning_content": "step 1: think"},
                        }
                    ]
                }
            ).encode()

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    from testerd.cognition.chat_model import ChatConfig

    model = HttpTextModel(
        ChatConfig(url="http://127.0.0.1:9/v1/chat/completions"), opener=lambda request, timeout=None: Response()
    )

    completion = model.complete_with_meta("pick a goal")

    assert completion.text == ""
    assert completion.reasoning == "step 1: think"
    assert completion.finish_reason == "length"
    assert model.complete("pick a goal") == ""


def test_a_reasoning_only_answer_is_named_not_called_empty():
    from testerd.cognition.text_model import TextCompletion

    def complete(_prompt: str) -> TextCompletion:
        return TextCompletion("", "thinking hard about it", "length")

    run = TextRunner(complete, name="thinker", tasks=TASKS[:1]).run()
    result = run.results[0]

    assert result.reason == "reasoning_only"
    assert result.error == "reasoning_only"
    assert result.reasoning_chars == len("thinking hard about it")
    assert result.finish_reason == "length"
    assert run.metrics.valid_rate == 0.0


def test_an_answer_wins_even_when_reasoning_was_produced():
    from testerd.cognition.text_model import TextCompletion

    def complete(_prompt: str) -> TextCompletion:
        return TextCompletion('{"action": "tap", "confidence": 0.9}', "a little thinking", "stop")

    run = TextRunner(complete, name="answerer", tasks=TASKS[:1]).run()
    result = run.results[0]

    assert result.valid and result.actionable
    assert result.reasoning_chars == len("a little thinking")
    assert result.finish_reason == "stop"


def test_the_adapter_posts_a_text_only_request():
    captured = {}

    class Response:
        def read(self):
            return json.dumps({"choices": [{"message": {"content": '{"ok": true}'}}]}).encode()

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def opener(request, timeout=None):
        captured["body"] = json.loads(request.data.decode())
        return Response()

    from testerd.cognition.chat_model import ChatConfig

    model = HttpTextModel(ChatConfig(url="http://127.0.0.1:9/v1/chat/completions"), opener=opener)

    assert model.complete("pick a goal") == '{"ok": true}'
    messages = captured["body"]["messages"]
    assert "routing and planning" in messages[0]["content"]
    assert messages[1]["content"] == "pick a goal"
