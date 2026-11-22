"""Slot resolution: measurements become decisions (FR-12.6, FR-12.11)."""
from __future__ import annotations

import json

from testerd.runtime.measurements import candidates_from, load_grounding, load_ocr, load_swaps
from testerd.runtime.resolver import Candidate, SlotResolver


def candidate(alias, caps, **kwargs):
    return Candidate(alias, frozenset(caps), measured=kwargs.pop("measured", True), **kwargs)


def test_a_swap_over_budget_is_refused_with_the_measurement():
    resolver = SlotResolver([candidate("fast-9b", {"vision", "json"}, accuracy=0.95, swap_s=17.4)])

    decision = resolver.resolve_slot(
        "semantics",
        {"requires": ["image", "json"], "constraints": {"max_swap_s": 5}, "candidates": "auto"},
    )

    assert decision.chosen is None
    assert list(decision.rejected) == [("fast-9b", "swap 17.40 s > 5 s")]


def test_the_most_accurate_feasible_candidate_wins():
    resolver = SlotResolver(
        [
            candidate("big", {"vision", "json"}, accuracy=0.9, vram_mb=6000),
            candidate("small", {"vision", "json"}, accuracy=0.5, vram_mb=2000),
        ]
    )

    decision = resolver.resolve_slot(
        "semantics",
        {
            "requires": ["image", "json"],
            "constraints": {"max_vram_mb": 4200},
            "prefer": ["grounding_accuracy"],
            "candidates": "auto",
        },
    )

    assert decision.chosen == "small"
    assert ("big", "vram 6000 MB > 4200 MB") in decision.rejected


def test_candidates_auto_is_a_scalar_not_a_word():
    """`candidates: auto` in YAML is a string; iterating it would yield 'a', 'u', 't', 'o'."""
    resolver = SlotResolver([candidate("vlm", {"vision", "json"}, accuracy=0.7)])

    decision = resolver.resolve_slot(
        "semantics", {"policy": "auto_by_score", "requires": ["image"], "candidates": "auto"}
    )

    assert decision.chosen == "vlm"


def test_pinned_slots_ignore_other_bundles():
    resolver = SlotResolver(
        [candidate("pinned", {"text", "json"}), candidate("other", {"text", "json"})]
    )

    decision = resolver.resolve_slot(
        "router", {"policy": "pinned", "requires": ["text", "json"], "candidates": ["pinned"]}
    )

    assert decision.chosen == "pinned"


def test_unmeasured_candidates_are_refused_with_a_reason():
    resolver = SlotResolver([candidate("fresh", {"text"}, measured=False, swap_s=None)])

    decision = resolver.resolve_slot("router", {"requires": ["text"], "candidates": "auto"})

    assert decision.chosen is None
    assert "unmeasured" in decision.rejected[0][1]


def test_composition_covers_each_requirement_separately():
    resolver = SlotResolver(
        [
            candidate("vlm", {"vision", "json"}, accuracy=0.77),
            candidate("ocr", {"vision", "ocr"}, ocr_accuracy=1.0),
        ]
    )

    decision = resolver.resolve_slot(
        "any", {"requires": ["image", "json", "ocr"], "candidates": "auto"}
    )

    assert decision.chosen is None
    assert set(decision.composition) == {"vlm", "ocr"}
    assert decision.ok


def test_a_measurement_without_a_verdict_is_not_assumed_scored(tmp_path):
    """Old bench records have no verdict field; 9/9 errors must read as unsupported."""
    (tmp_path / "text-only.json").write_text(
        json.dumps(
            {
                "name": "text-only",
                "metrics": {"items": 9, "errors": 9, "hit_rate": 0.0, "p95_ms": 20.0,
                            "json_validity": 0.0},
            }
        ),
        encoding="utf-8",
    )

    class Bundle:
        alias = "text-only"
        usable = True
        base = object()
        projector = None
        draft = None
        info = None
        size_bytes = 100

    candidates = candidates_from([Bundle()], grounding=load_grounding(tmp_path))

    assert candidates[0].capabilities == frozenset({"text"})
    assert candidates[0].measured is True


def test_a_pinned_alias_that_is_not_on_disk_is_named_as_such():
    resolver = SlotResolver([candidate("real", {"text", "json"})])

    decision = resolver.resolve_slot(
        "planner",
        {"policy": "pinned", "requires": ["text", "json"], "candidates": ["real", "gone"]},
    )

    assert decision.chosen == "real"
    assert ("gone", "not on disk (pinned alias)") in decision.rejected


def test_measurements_merge_bench_ocr_and_swap(tmp_path):
    bench = tmp_path / "bench"
    ocr = tmp_path / "ocr"
    swaps = tmp_path / "swap"
    for directory in (bench, ocr, swaps):
        directory.mkdir()
    (bench / "vlm.json").write_text(
        json.dumps({"name": "vlm", "metrics": {"items": 9, "errors": 0, "hit_rate": 0.7,
                                               "p95_ms": 12000.0, "verdict": "scored"}})
    )
    (ocr / "ocr.json").write_text(
        json.dumps({"kind": "ocr", "name": "ocr", "metrics": {"items": 4, "errors": 0,
                                                              "exact_rate": 1.0, "p95_ms": 7000.0}})
    )
    (swaps / "pair.json").write_text(
        json.dumps({"kind": "swap", "name": "vlm", "by_alias": {"vlm": 4.5, "ocr": 1.9}})
    )

    class Bundle:
        def __init__(self, alias, projector):
            self.alias = alias
            self.usable = True
            self.base = object()
            self.projector = projector
            self.draft = None
            self.info = None
            self.size_bytes = 2_000_000_000

    candidates = {
        item.alias: item
        for item in candidates_from(
            [Bundle("vlm", None), Bundle("ocr", object())],
            grounding=load_grounding(bench),
            ocr=load_ocr(ocr),
            swaps=load_swaps(swaps),
        )
    }

    assert {"vision", "json"} <= candidates["vlm"].capabilities
    assert candidates["vlm"].swap_s == 4.5
    assert "vision measured with an external projector" in candidates["vlm"].notes
    assert {"vision", "ocr"} <= candidates["ocr"].capabilities
    assert candidates["ocr"].ocr_accuracy == 1.0
