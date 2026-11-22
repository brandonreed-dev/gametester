"""ONNX text embeddings: WordPiece, pooling, and the bench plumbing (ADR-037)."""
from __future__ import annotations

import json
from types import SimpleNamespace

import numpy as np
import pytest

from testerd.bench import onnx as onnx_mod
from testerd.bench.onnx_embed import (
    OnnxEmbedderConfig,
    OnnxTextEmbedder,
    WordPieceTokenizer,
    run_embedding_bench,
)

VOCAB = [
    "[PAD]", "[UNK]", "[CLS]", "[SEP]", "main", "menu", ",", "play", "set", "##ting", "##s",
    "quit", "in", "health", "cafe", "and",
]


@pytest.fixture()
def vocab_file(tmp_path):
    path = tmp_path / "vocab.txt"
    path.write_text("\n".join(VOCAB) + "\n", encoding="utf-8")
    return path


def test_wordpiece_splits_continuations_and_punctuation(vocab_file):
    tokenizer = WordPieceTokenizer.from_file(vocab_file)

    ids, mask = tokenizer.encode("Main menu, play settings quit")

    assert ids[0] == VOCAB.index("[CLS]") and ids[-1] == VOCAB.index("[SEP]")
    assert mask == [1] * len(ids)
    expected = ["main", "menu", ",", "play", "set", "##ting", "##s", "quit"]
    assert ids == [VOCAB.index("[CLS]"), *[VOCAB.index(token) for token in expected], VOCAB.index("[SEP]")]


def test_wordpiece_lowercases_strips_accents_and_marks_unknowns(vocab_file):
    tokenizer = WordPieceTokenizer.from_file(vocab_file)

    ids, _ = tokenizer.encode("CAFÉ zzz")

    assert ids[1] == VOCAB.index("cafe")
    assert ids[2] == VOCAB.index("[UNK]")


def test_wordpiece_truncates_to_the_requested_length(vocab_file):
    tokenizer = WordPieceTokenizer.from_file(vocab_file)

    ids, _ = tokenizer.encode("main menu play settings quit", max_length=6)

    assert len(ids) == 6
    assert ids[0] == VOCAB.index("[CLS]") and ids[-1] == VOCAB.index("[SEP]")


def test_a_vocab_without_unk_is_rejected(tmp_path):
    path = tmp_path / "vocab.txt"
    path.write_text("[PAD]\n[CLS]\n[SEP]\nhello\n", encoding="utf-8")

    with pytest.raises(ValueError, match="UNK"):
        WordPieceTokenizer.from_file(path)


class FakeSession:
    def __init__(self, dim: int = 4) -> None:
        self.dim = dim
        self.calls: list[dict] = []

    def get_inputs(self):
        return [SimpleNamespace(name=name) for name in ("input_ids", "attention_mask", "token_type_ids")]

    def get_outputs(self):
        return [SimpleNamespace(shape=["batch_size", "sequence_length", self.dim])]

    def run(self, _outputs, feed):
        self.calls.append(feed)
        batch, sequence = feed["input_ids"].shape
        hidden = np.zeros((batch, sequence, self.dim), dtype=np.float32)
        hidden[0, :, 0] = 1.0
        hidden[0, 0, 1] = 1.0  # the CLS row carries an extra component
        return [hidden]


def test_cls_pooling_takes_the_first_row_and_normalises(vocab_file):
    session = FakeSession()
    embedder = OnnxTextEmbedder(OnnxEmbedderConfig(model="m.onnx", vocab=vocab_file), session=session)

    vector = embedder.embed("Main menu")

    assert vector[:2] == pytest.approx([0.7071, 0.7071], abs=1e-3)
    assert vector[2:] == [0.0, 0.0]
    assert abs(sum(value * value for value in vector) - 1.0) < 1e-9
    feed = session.calls[0]
    assert set(feed) == {"input_ids", "attention_mask", "token_type_ids"}
    assert feed["input_ids"].dtype == np.int64
    assert feed["token_type_ids"].sum() == 0
    assert feed["attention_mask"].all() == 1
    assert embedder.dim == 4


def test_mean_pooling_averages_instead(vocab_file):
    embedder = OnnxTextEmbedder(
        OnnxEmbedderConfig(model="m.onnx", vocab=vocab_file, pooling="mean"), session=FakeSession()
    )

    vector = embedder.embed("Main menu")

    # Every row has 1.0 in column 0; only the CLS row has column 1.
    assert vector[0] > vector[1] > 0.0
    assert abs(sum(value * value for value in vector) - 1.0) < 1e-9


def test_bad_config_is_rejected(vocab_file):
    with pytest.raises(ValueError, match="pooling"):
        OnnxEmbedderConfig(model="m.onnx", vocab=vocab_file, pooling="max")
    with pytest.raises(ValueError, match="max_length"):
        OnnxEmbedderConfig(model="m.onnx", vocab=vocab_file, max_length=4)


def test_the_bench_writes_an_embeddings_record(tmp_path, vocab_file):
    run, saved = run_embedding_bench(
        "m.onnx", vocab_file, name="bge-small-en-v1.5", out=tmp_path, session=FakeSession()
    )

    assert run.metrics.verdict == "scored"
    assert run.metrics.items == 36
    assert run.metrics.dim == 4
    assert saved is not None and saved.exists()
    record = json.loads(saved.read_text(encoding="utf-8"))
    assert record["kind"] == "embeddings"
    assert record["name"] == "bge-small-en-v1.5"
    assert record["runtime"] == "onnx"


def test_the_cli_explains_a_missing_runtime(tmp_path, capsys, monkeypatch, vocab_file):
    from testerd.cli import main

    model = tmp_path / "m.onnx"
    model.write_bytes(b"not onnx")

    def unavailable():
        raise onnx_mod.OnnxUnavailable("onnxruntime is not installed")

    monkeypatch.setattr(onnx_mod, "_load_runtime", unavailable)

    assert main(["onnx-embed-bench", "--model", str(model), "--vocab", str(vocab_file)]) == 2
    assert "onnxruntime" in capsys.readouterr().out
