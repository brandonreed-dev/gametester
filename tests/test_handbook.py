"""Handbook chunking, retrieval and citation (FR-6.4)."""
from __future__ import annotations

from pathlib import Path

import pytest

from testerd.handbook.handbook import Handbook, split_sections, tokenize

TEMPLATE = (
    Path(__file__).resolve().parents[1] / "game_profiles" / "_template" / "handbook.md"
)

DOC = """# Title

Intro paragraph about the game.

## Level 1

### Boss

The boss has two phases and a shield.

```
# this is code, not a heading
```

## Timings

Reload takes 1.4 s.
"""


@pytest.fixture(scope="module")
def handbook() -> Handbook:
    return Handbook.from_path(TEMPLATE)


# -- parsing ----------------------------------------------------------------------------------

def test_heading_paths_drop_the_document_title():
    sections = split_sections(DOC)
    paths = [section.path for section in sections]
    assert ("Title",) in paths  # the intro under the H1 keeps it
    assert ("Level 1", "Boss") in paths  # the title is dropped from nested paths
    assert ("Timings",) in paths
    # `## Level 1` has no body of its own, so it produces no chunk — only its child does.
    assert ("Level 1",) not in paths


def test_headings_inside_code_fences_are_not_headings():
    sections = split_sections(DOC)
    boss = next(section for section in sections if section.path == ("Level 1", "Boss"))
    assert any("this is code" in line for line in boss.lines)
    assert all(section.path != ("Level 1", "Boss", "this is code, not a heading") for section in sections)


def test_template_sections_are_all_present(handbook: Handbook):
    sections = {chunk.section for chunk in handbook.chunks}
    for expected in ("Overview", "Controls", "Screen map", "Objectives", "Known timings",
                     "Gotchas for automation"):
        assert expected in sections


def test_long_sections_split_within_the_budget():
    paragraph = "word " * 120
    document = "## Big\n\n" + "\n\n".join(f"Paragraph {index}. {paragraph}" for index in range(4))
    handbook = Handbook.from_markdown(document, max_chars=300)

    assert len(handbook.chunks) >= 4
    assert all(len(chunk.text) <= 300 for chunk in handbook.chunks)
    assert {chunk.section for chunk in handbook.chunks} == {"Big"}


def test_empty_markdown_has_no_chunks():
    handbook = Handbook.from_markdown("")
    assert handbook.chunks == []
    assert handbook.search("anything") == []


# -- retrieval --------------------------------------------------------------------------------

@pytest.mark.parametrize(
    "query,expected",
    [
        ("how many enemies are in level 1", "Objectives"),
        ("how long does reload take", "Known timings"),
        ("why does the tutorial block input", "Gotchas for automation"),
        ("how do I leave the pause screen", "Screen map"),
        ("what is the aim stick dead zone", "Gotchas for automation"),
        ("how do I open the settings menu", "Coverage checklist"),
    ],
)
def test_level_specific_questions_cite_the_right_section(handbook, query, expected):
    hits = handbook.search(query, k=1)
    assert hits, query
    assert hits[0].citation == expected


def test_citation_is_the_section_not_the_document_title(handbook):
    citation = handbook.cite("level 1 enemies")
    assert citation == "Objectives"
    assert "handbook" not in citation


def test_nested_sections_are_cited_with_their_parent():
    handbook = Handbook.from_markdown(DOC)
    hits = handbook.search("boss phases", k=1)
    assert hits[0].citation == "Level 1 > Boss"


def test_no_match_and_stopword_queries_return_nothing(handbook):
    assert handbook.search("quantum chromodynamics") == []
    assert handbook.cite("xyzzy plugh") is None
    assert handbook.search("the of and to") == []
    assert tokenize("The Level-1 boss!") == ["level", "boss"]


def test_search_is_deterministic(handbook):
    first = [(r.citation, r.score) for r in handbook.search("level 1 enemies", k=3)]
    second = [(r.citation, r.score) for r in handbook.search("level 1 enemies", k=3)]
    assert first == second


# -- context ----------------------------------------------------------------------------------

def test_context_includes_citations_and_fits_the_budget(handbook):
    block = handbook.context("why does the tutorial block input", k=2, max_chars=500)
    assert block.startswith("[Gotchas for automation]")
    assert "tutorial tooltip" in block
    assert len(block) <= 500


def test_context_trims_rather_than_dropping_a_long_hit(handbook):
    block = handbook.context("why does the tutorial block input", k=1, max_chars=200)
    assert block
    assert len(block) <= 200
    assert block.endswith("...")


def test_context_is_empty_when_nothing_matches(handbook):
    assert handbook.context("quantum chromodynamics") == ""
