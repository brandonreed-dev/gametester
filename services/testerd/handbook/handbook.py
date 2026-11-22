"""Handbook chunking, retrieval and citation (FR-6.4).

The handbook is the tester's domain knowledge: controls, screen map, timings, gotchas. It is chunked
by heading path and retrieved with **BM25** — a lexical scorer, deliberately: it needs no model, it
is deterministic, and it can explain every hit. `search` is the seam where an embedding scorer can
replace it without touching the planner.

Every retrieval carries its heading path, so a decision can say *"per Gotchas for automation: the
tutorial tooltip blocks input for 600 ms"* instead of paraphrasing from nowhere.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*$")
TOKEN = re.compile(r"[a-z0-9]+")
STOPWORDS = frozenset(
    """
    a an and are as at be been but by can could did do does for from had has have how i if in into is
    it its may me might more most must my no not of on or our out over should so some such than that
    the their them then there these they this those to too up us was we were what when where which
    while who why will with would you your
    """.split()
)
DEFAULT_MAX_CHARS = 600
DEFAULT_K1 = 1.5
DEFAULT_B = 0.75


@dataclass(frozen=True)
class Chunk:
    index: int
    path: tuple[str, ...]
    text: str
    tokens: tuple[str, ...]

    @property
    def section(self) -> str:
        return " > ".join(self.path) if self.path else "(untitled)"

    def as_dict(self) -> dict:
        return {"index": self.index, "section": self.section, "text": self.text}


@dataclass(frozen=True)
class Retrieval:
    chunk: Chunk
    score: float

    @property
    def citation(self) -> str:
        return self.chunk.section

    def as_dict(self) -> dict:
        return {"section": self.citation, "score": round(self.score, 4), "text": self.chunk.text}


def tokenize(text: str) -> list[str]:
    return [
        token
        for token in TOKEN.findall(text.lower())
        if len(token) > 1 and token not in STOPWORDS
    ]


def _split_long(paragraph: str, max_chars: int) -> list[str]:
    if len(paragraph) <= max_chars:
        return [paragraph]
    sentences = re.split(r"(?<=[.!?])\s+", paragraph)
    pieces: list[str] = []
    current = ""
    for sentence in sentences:
        if not current:
            current = sentence
        elif len(current) + 1 + len(sentence) <= max_chars:
            current += " " + sentence
        else:
            pieces.append(current)
            current = sentence
        while len(current) > max_chars:
            pieces.append(current[:max_chars])
            current = current[max_chars:]
    if current:
        pieces.append(current)
    return pieces


@dataclass
class _Section:
    path: tuple[str, ...]
    lines: list[str]


def split_sections(markdown: str) -> list[_Section]:
    """Heading-delimited sections with the full heading path. Fenced code is never a heading."""
    sections: list[_Section] = []
    stack: list[tuple[int, str]] = []
    current = _Section(path=(), lines=[])
    in_fence = False

    def flush() -> None:
        if "\n".join(current.lines).strip():
            sections.append(_Section(path=current.path, lines=current.lines))
        current.lines = []

    for line in markdown.splitlines():
        stripped = line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            current.lines.append(line)
            continue
        match = None if in_fence else HEADING.match(stripped)
        if match:
            flush()
            level = len(match.group(1))
            title = match.group(2).strip()
            stack = [(lvl, name) for lvl, name in stack if lvl < level]
            stack.append((level, title))
            # A document title (`# My Game — handbook`) scopes everything; citing it on every hit is
            # noise, so it is dropped when there is a section below it.
            names = tuple(name for _, name in stack)
            if len(names) > 1 and stack[0][0] == 1:
                names = names[1:]
            current = _Section(path=names, lines=[])
        else:
            current.lines.append(line)

    flush()
    return sections


class Handbook:
    def __init__(self, chunks: list[Chunk]) -> None:
        self.chunks = chunks
        self._lengths = [len(chunk.tokens) for chunk in chunks]
        self._avg_len = sum(self._lengths) / len(self._lengths) if self._lengths else 0.0
        self._frequencies = [Counter(chunk.tokens) for chunk in chunks]
        document_frequency: Counter[str] = Counter()
        for frequencies in self._frequencies:
            document_frequency.update(frequencies.keys())
        total = len(chunks)
        self._idf = {
            term: math.log(1.0 + (total - df + 0.5) / (df + 0.5))
            for term, df in document_frequency.items()
        }

    # -- construction -------------------------------------------------------------------
    @classmethod
    def from_markdown(cls, markdown: str, *, max_chars: int = DEFAULT_MAX_CHARS) -> "Handbook":
        chunks: list[Chunk] = []
        for section in split_sections(markdown):
            paragraphs = [
                paragraph.strip()
                for paragraph in re.split(r"\n\s*\n", "\n".join(section.lines))
                if paragraph.strip()
            ]
            current: list[str] = []
            for paragraph in paragraphs:
                for piece in _split_long(paragraph, max_chars):
                    candidate = "\n\n".join(current + [piece])
                    if current and len(candidate) > max_chars:
                        chunks.append(cls._chunk(len(chunks), section.path, "\n\n".join(current)))
                        current = [piece]
                    else:
                        current.append(piece)
            if current:
                chunks.append(cls._chunk(len(chunks), section.path, "\n\n".join(current)))
        return cls(chunks)

    @staticmethod
    def _chunk(index: int, path: tuple[str, ...], text: str) -> Chunk:
        # Heading words count twice: "pause" must match the Pause section even when the body says
        # RESUME, and "level 1" must match objectives phrased "Level 1:".
        heading_tokens = tokenize(" ".join(path))
        return Chunk(
            index=index,
            path=path,
            text=text,
            tokens=tuple(heading_tokens * 2 + tokenize(text)),
        )

    @classmethod
    def from_path(cls, path: str | Path, *, max_chars: int = DEFAULT_MAX_CHARS) -> "Handbook":
        return cls.from_markdown(Path(path).read_text(encoding="utf-8"), max_chars=max_chars)

    # -- retrieval ----------------------------------------------------------------------
    def search(
        self, query: str, *, k: int = 3, k1: float = DEFAULT_K1, b: float = DEFAULT_B
    ) -> list[Retrieval]:
        terms = tokenize(query)
        if not terms or not self.chunks:
            return []

        scored: list[Retrieval] = []
        for index, chunk in enumerate(self.chunks):
            frequencies = self._frequencies[index]
            length = self._lengths[index] or 1
            score = 0.0
            for term in terms:
                tf = frequencies.get(term, 0)
                if not tf:
                    continue
                idf = self._idf.get(term, 0.0)
                denominator = tf + k1 * (1.0 - b + b * length / max(self._avg_len, 1e-9))
                score += idf * (tf * (k1 + 1.0)) / denominator
            if score > 0.0:
                scored.append(Retrieval(chunk=chunk, score=score))

        scored.sort(key=lambda item: (-item.score, item.chunk.index))
        return scored[: max(1, int(k))]

    def cite(self, query: str) -> str | None:
        hits = self.search(query, k=1)
        return hits[0].citation if hits else None

    def context(self, query: str, *, k: int = 2, max_chars: int = 700) -> str:
        """A citable block for a prompt: section headers, then excerpts, trimmed to `max_chars`."""
        hits = self.search(query, k=k)
        if not hits:
            return ""

        blocks: list[str] = []
        used = 0
        for hit in hits:
            separator = 2 if blocks else 0
            room = max_chars - used - separator
            header = f"[{hit.citation}]\n"
            if room - len(header) < 40:
                break
            excerpt = " ".join(hit.chunk.text.split())
            budget = max(40, min(320, room - len(header)))
            if len(excerpt) > budget:
                excerpt = excerpt[: max(0, budget - 3)].rstrip() + "..."
            block = header + excerpt
            blocks.append(block)
            used += len(block) + separator
        return "\n\n".join(blocks)

