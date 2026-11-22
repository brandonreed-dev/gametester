"""OCR bench: text scoring, corpus, and the OCR adapter (FR-12.10's OCR metric)."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from testerd.bench.ocr import (
    OcrCorpus,
    OcrCorpusError,
    OcrRunner,
    character_error_rate,
    levenshtein,
    line_recall,
    make_ocr_corpus,
    normalise,
    score_text,
)
from testerd.cognition.ocr_model import HttpOcrModel


def test_normalise_ignores_case_and_punctuation():
    assert normalise("Health: 87!") == "health 87"
    assert normalise("  A\n\nB ") == "a b"


def test_levenshtein_counts_edits():
    assert levenshtein("health", "health") == 0
    assert levenshtein("health", "healty") == 1
    assert levenshtein("", "abc") == 3


def test_cer_is_relative_to_the_reference():
    assert character_error_rate("HEALTH 87", "health 87") == 0.0
    assert character_error_rate("health 87", "healt 87") == pytest.approx(1 / 9)
    assert character_error_rate("", "") == 0.0


def test_line_recall_rewards_partial_transcriptions():
    assert line_recall(("COINS 12/20", "TIME 01:45"), "COINS 12/20") == 0.5
    assert line_recall(("PAUSED",), "PAUSED\nRESUME") == 1.0
    assert line_recall((), "anything") == 1.0


def test_score_text_reports_all_three_numbers():
    exact, cer, recall = score_text(("LEVEL 3", "SCORE 1250"), "level 3\nscore 1250")

    assert exact is True and cer == 0.0 and recall == 1.0

    exact, cer, recall = score_text(("LEVEL 3", "SCORE 1250"), "LEVEL 3")

    assert exact is False and cer > 0 and recall == 0.5


def test_the_corpus_writes_pngs_and_loads_back(tmp_path):
    corpus = make_ocr_corpus(tmp_path)

    assert len(corpus.items) == 4
    assert all(item.image.exists() for item in corpus.items)
    assert json.loads((tmp_path / "corpus.json").read_text())["items"][0]["lines"]

    loaded = OcrCorpus.from_dir(tmp_path)
    assert [item.id for item in loaded.items] == [item.id for item in corpus.items]


def test_a_broken_manifest_names_the_item(tmp_path):
    (tmp_path / "corpus.json").write_text(json.dumps({"items": [{"image": "nope.png"}]}))

    with pytest.raises(OcrCorpusError, match="items\\[0\\]"):
        OcrCorpus.from_dir(tmp_path)


def test_the_runner_scores_exact_partial_and_failed_items(tmp_path):
    corpus = make_ocr_corpus(tmp_path)
    answers = [
        "LEVEL 3\nSCORE 1250\nHEALTH 87",
        "PAUSED",
        RuntimeError("model exploded"),
        "something else entirely",
    ]
    remaining = list(answers)

    def transcribe(frame):
        value = remaining.pop(0)
        if isinstance(value, Exception):
            raise value
        return value

    run = OcrRunner(transcribe, corpus, name="scripted").run()

    assert run.metrics.items == 4
    assert run.results[0].exact is True
    assert run.results[1].exact is False and 0 < run.results[1].line_recall < 1
    assert run.results[2].error is not None and run.results[2].error.startswith("RuntimeError")
    assert run.metrics.errors == 1
    assert 0.0 <= run.metrics.mean_cer <= 1.0
    assert run.metrics.p95_ms >= run.metrics.p50_ms


def test_the_run_saves_a_json_report(tmp_path):
    corpus = make_ocr_corpus(tmp_path / "corpus")
    run = OcrRunner(lambda frame: "PAUSED", corpus, name="saved").run()

    path = run.save(tmp_path / "results")
    payload = json.loads(path.read_text())

    assert payload["kind"] == "ocr"
    assert payload["metrics"]["items"] == 4
    assert payload["items"][0]["actual"] == "PAUSED"


def test_the_adapter_posts_an_ocr_prompt_and_returns_text():
    captured = {}

    class Response:
        status = 200

        def read(self):
            return json.dumps({"choices": [{"message": {"content": "LEVEL 3\nSCORE 1250"}}]}).encode()

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def opener(request, timeout=None):
        captured["body"] = json.loads(request.data.decode())
        return Response()

    from testerd.cognition.chat_model import ChatConfig

    model = HttpOcrModel(ChatConfig(url="http://127.0.0.1:9/v1/chat/completions"), opener=opener)
    frame = SimpleNamespace(
        width=64, height=64, channels=3, pixels=__import__("numpy").zeros((64, 64, 3), dtype="uint8")
    )

    text = model.transcribe(frame)

    assert text.startswith("LEVEL 3")
    messages = captured["body"]["messages"]
    assert "OCR engine" in messages[0]["content"]
    assert messages[1]["content"][1]["type"] == "image_url"


def test_cli_writes_a_corpus(tmp_path, capsys):
    from testerd.cli import main

    root = tmp_path / "ocr"

    assert main(["ocr-bench", "--make-corpus", str(root)]) == 0
    assert (root / "corpus.json").exists()
    assert "4 item(s)" in capsys.readouterr().out
