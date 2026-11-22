"""ONNX text embeddings, end to end: WordPiece → ONNX session → pooled, normalised vector (ADR-037).

`bge-small-en-v1.5` was measured once as "loads in 3.6 ms but unusable": the ONNX graph was there and
the vocabulary was not. With `vocab.txt` beside the model the missing half is the tokenizer, so this
module implements the BERT WordPiece pipeline it needs (normalise → basic split → greedy WordPiece →
[CLS]/[SEP]) and pools the last hidden state the way BGE expects (CLS), then L2-normalises.

The tokenizer is deliberately dependency-free: `tokenizers`/`transformers` are not in the project venv,
and a WordPiece implementation over a 30 k vocabulary is small enough to test exactly.
"""
from __future__ import annotations

import json
import math
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path

DEFAULT_SPECIALS = {"[PAD]": 0, "[UNK]": 100, "[CLS]": 101, "[SEP]": 102}


def _is_punctuation(char: str) -> bool:
    code = ord(char)
    if 33 <= code <= 47 or 58 <= code <= 64 or 91 <= code <= 96 or 123 <= code <= 126:
        return True
    return unicodedata.category(char).startswith("P")


def _is_control(char: str) -> bool:
    if char in ("\t", "\n", "\r"):
        return False
    return unicodedata.category(char).startswith("C")


def _clean(text: str) -> str:
    kept = []
    for char in text:
        if char == "\u0000" or char == "\ufffd":
            continue
        kept.append(" " if char.isspace() or _is_control(char) else char)
    return " ".join("".join(kept).split())


class WordPieceTokenizer:
    """BERT's uncased WordPiece, over a `vocab.txt`."""

    def __init__(self, vocab: dict[str, int], *, max_chars_per_word: int = 100) -> None:
        self.vocab = vocab
        self.max_chars_per_word = max_chars_per_word
        self.unk = vocab.get("[UNK]", DEFAULT_SPECIALS["[UNK]"])
        self.cls = vocab.get("[CLS]", DEFAULT_SPECIALS["[CLS]"])
        self.sep = vocab.get("[SEP]", DEFAULT_SPECIALS["[SEP]"])
        self.pad = vocab.get("[PAD]", DEFAULT_SPECIALS["[PAD]"])

    @classmethod
    def from_file(cls, path: str | Path) -> "WordPieceTokenizer":
        vocab: dict[str, int] = {}
        for index, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines()):
            token = line.rstrip("\n")
            if token and token not in vocab:
                vocab[token] = index
        if "[UNK]" not in vocab:
            raise ValueError(f"{path} has no [UNK] token; not a BERT vocabulary")
        return cls(vocab)

    def _normalise(self, text: str) -> str:
        text = _clean(text).lower()
        stripped = "".join(
            char for char in unicodedata.normalize("NFD", text) if unicodedata.category(char) != "Mn"
        )
        return unicodedata.normalize("NFC", stripped)

    def _basic_tokens(self, text: str) -> list[str]:
        tokens: list[str] = []
        current: list[str] = []

        def flush() -> None:
            if current:
                tokens.append("".join(current))
                current.clear()

        for char in self._normalise(text):
            if char.isspace():
                flush()
            elif _is_punctuation(char):
                flush()
                tokens.append(char)
            else:
                current.append(char)
        flush()
        return tokens

    def _wordpiece(self, token: str) -> list[str]:
        if len(token) > self.max_chars_per_word:
            return ["[UNK]"]
        pieces: list[str] = []
        start = 0
        while start < len(token):
            end = len(token)
            match = None
            while start < end:
                piece = token[start:end]
                if start > 0:
                    piece = "##" + piece
                if piece in self.vocab:
                    match = piece
                    break
                end -= 1
            if match is None:
                return ["[UNK]"]
            pieces.append(match)
            start = end
        return pieces

    def encode(self, text: str, *, max_length: int = 128) -> tuple[list[int], list[int]]:
        tokens: list[str] = []
        for basic in self._basic_tokens(text):
            tokens.extend(self._wordpiece(basic))
        tokens = tokens[: max(0, max_length - 2)]
        tokens = ["[CLS]", *tokens, "[SEP]"]
        ids = [self.vocab.get(token, self.unk) for token in tokens]
        return ids, [1] * len(ids)


@dataclass(frozen=True)
class OnnxEmbedderConfig:
    model: Path
    vocab: Path
    pooling: str = "cls"  # BGE is trained with CLS pooling; "mean" is offered for other exports
    max_length: int = 128
    normalize: bool = True

    def __post_init__(self) -> None:
        if self.pooling not in ("cls", "mean"):
            raise ValueError("pooling must be 'cls' or 'mean'")
        if self.max_length < 8:
            raise ValueError("max_length must be at least 8")


class OnnxTextEmbedder:
    """One text in, one unit vector out — tokenizer, session and pooling in one place."""

    def __init__(self, config: OnnxEmbedderConfig, *, session=None) -> None:
        import numpy as np  # noqa: PLC0415 - numpy is a hard dependency, imported for typing only

        self._np = np
        self.config = config
        self.tokenizer = WordPieceTokenizer.from_file(config.vocab)
        if session is None:
            from .onnx import _load_runtime  # local import keeps the optional dependency lazy

            onnxruntime = _load_runtime()
            session = onnxruntime.InferenceSession(
                str(config.model), providers=["CPUExecutionProvider"]
            )
        self.session = session
        self.input_names = {item.name for item in session.get_inputs()}
        if "input_ids" not in self.input_names:
            raise ValueError("model has no input_ids input; not a text encoder")

    def embed(self, text: str) -> list[float]:
        ids, mask = self.tokenizer.encode(text, max_length=self.config.max_length)
        feed = {}
        if "input_ids" in self.input_names:
            feed["input_ids"] = self._np.array([ids], dtype=self._np.int64)
        if "attention_mask" in self.input_names:
            feed["attention_mask"] = self._np.array([mask], dtype=self._np.int64)
        if "token_type_ids" in self.input_names:
            feed["token_type_ids"] = self._np.zeros((1, len(ids)), dtype=self._np.int64)
        hidden = self.session.run(None, feed)[0]
        vector = hidden[0, 0] if self.config.pooling == "cls" else hidden[0].mean(axis=0)
        vector = [float(value) for value in vector]
        if self.config.normalize:
            norm = math.sqrt(sum(value * value for value in vector))
            if norm > 0:
                vector = [value / norm for value in vector]
        return vector

    @property
    def dim(self) -> int:
        return int(self.session.get_outputs()[0].shape[-1])


def run_embedding_bench(
    model: str | Path,
    vocab: str | Path,
    *,
    name: str,
    pooling: str = "cls",
    max_length: int = 128,
    out: str | Path | None = None,
    session=None,
):
    """Score an ONNX embedder with the same retrieval corpus as the HTTP embedders."""
    from .embeddings import EmbeddingRunner  # local import avoids a cycle at module import

    embedder = OnnxTextEmbedder(
        OnnxEmbedderConfig(
            model=Path(model), vocab=Path(vocab), pooling=pooling, max_length=max_length
        ),
        session=session,
    )
    run = EmbeddingRunner(embedder.embed, name=name, runtime="onnx").run()
    saved = run.save(out) if out is not None else None
    return run, saved


def elapsed_ms(function, *args, **kwargs) -> tuple[float, object]:
    started = time.perf_counter()
    result = function(*args, **kwargs)
    return (time.perf_counter() - started) * 1000.0, result

