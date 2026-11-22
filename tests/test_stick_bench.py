"""Stick detection across a difficulty ladder (FR-13.7): where it works, and where it stops."""
from __future__ import annotations

import pytest

from testerd.bench.sticks import (
    StickCase,
    contrast_floor,
    default_cases,
    evaluate_case,
    run_bench,
)


def case_by_name(name: str) -> StickCase:
    return next(case for case in default_cases() if case.name == name)


@pytest.fixture(scope="module")
def bench():
    return run_bench(measure_floor=False)


@pytest.fixture(scope="module")
def results(bench):
    return {result.name: result for result in bench.results}


def test_the_clean_case_is_exact(results):
    result = results["clean"]

    assert result.passed
    assert result.accepted_matched == 2
    assert result.accepted_false_positives == 0
    assert not result.decoy_accepted
    assert result.median_offset_px is not None and result.median_offset_px <= 2.0


@pytest.mark.parametrize(
    "name", ["translucent", "faded", "ticked_minimap", "thumb_occluded", "encode_blur"]
)
def test_supported_styles_are_found(name, results):
    result = results[name]

    assert result.passed, f"{name}: vision {result.vision_matched}/{result.expects}, accepted {result.accepted}"


def test_two_decoys_are_both_rejected(results):
    result = results["two_decoys"]

    assert result.passed
    assert result.decoy_proposed >= 1
    assert not result.decoy_accepted
    assert result.accepted == 2


def test_boundary_rows_describe_the_cliff_without_failing():
    bench = run_bench([case_by_name("clean"), case_by_name("faint_ring")], measure_floor=False)

    faint = next(result for result in bench.results if result.name == "faint_ring")
    assert faint.boundary
    assert faint.accepted < faint.expects
    assert bench.passed


def test_contrast_floor_brackets_the_recall_cliff():
    from dataclasses import replace

    floor = contrast_floor(tolerance=8.0)

    assert floor["floor_level"] is not None
    assert 36.0 <= floor["floor_level"] <= 120.0
    base = StickCase("probe", sticks=((270.0, 1500.0, 190.0), (810.0, 1500.0, 190.0)))
    at_floor = evaluate_case(replace(base, level=floor["floor_level"]))
    below = evaluate_case(replace(base, level=floor["verified_below"]))
    assert at_floor.accepted_matched == 2
    assert below.accepted_matched < 2


def test_default_bench_passes_and_counts_the_three_kinds(bench):
    summary = bench.as_dict()["summary"]

    assert bench.passed
    assert summary["cases"] == 12
    assert summary["boundary"] == 3
    assert summary["unsupported"] == 1
    assert summary["vision_recall"] == 1.0
    assert summary["echo_recall"] == 1.0

    faint = next(result for result in bench.results if result.name == "faint_ring")
    assert faint.boundary
    assert faint.accepted < faint.expects

    hud = next(result for result in bench.results if result.name == "hud_scene")
    assert hud.accepted_matched == hud.expects == 2
    assert hud.decoy_proposed >= 1, "the minimap ring should be proposed before the echo rejects it"
    assert hud.decoy_accepted is False
    assert hud.median_offset_px < 4.0


def test_cli_bench_sticks_exits_zero(capsys):
    from testerd.cli import main

    assert main(["bench-sticks", "--no-floor"]) == 0

    out = capsys.readouterr().out
    assert "RESULT PASS" in out
    assert "contrast floor" not in out  # --no-floor
