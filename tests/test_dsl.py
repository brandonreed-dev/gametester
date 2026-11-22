"""Test DSL validation (FR-6.2)."""
from __future__ import annotations

from pathlib import Path

import pytest

from testerd.planner.dsl import DslError, load_run_spec, parse_duration, spec_from_dict

TEMPLATE = Path(__file__).resolve().parents[1] / "game_profiles" / "_template" / "run.yaml"


def minimal(**overrides):
    data = {
        "profile": "p.yaml",
        "target": "avd",
        "mode": "dry_run",
        "goals": [{"id": "g1", "verify": {"event": "done"}}],
    }
    data.update(overrides)
    return data


def test_template_spec_loads_with_goals_and_checks():
    spec = load_run_spec(TEMPLATE)

    assert spec.target == "avd_x86_64"
    assert spec.mode == "dry_run"
    assert spec.engine is None
    assert spec.persona == "casual_35yo"
    assert spec.goal_ids == [
        "run",
        "finish_tutorial",
        "clear_level_1",
        "reach_level",
        "complete_level",
    ]
    assert [next(iter(check)) for check in spec.checks] == [
        "crash_free",
        "perf",
        "invariant",
        "visual",
    ]
    assert spec.artifacts["video"] is True
    tutorial = spec.goal.children[0]
    assert tutorial.timeout_ms == pytest.approx(720_000.0)
    assert tutorial.retries == 2


@pytest.mark.parametrize(
    "text,expected_ms",
    [
        ("1500ms", 1500.0),
        ("2s", 2_000.0),
        ("12m", 720_000.0),
        ("1h", 3_600_000.0),
        ("0.5m", 30_000.0),
        (" 90 s ", 90_000.0),
        (500, 500.0),
    ],
)
def test_duration_parsing(text, expected_ms):
    assert parse_duration(text) == pytest.approx(expected_ms)


@pytest.mark.parametrize("bad", ["12x", "", "m", None, True, -5, 0])
def test_bad_durations_are_rejected(bad):
    with pytest.raises(DslError):
        parse_duration(bad, "goals[0].timeout")


@pytest.mark.parametrize("missing", ["profile", "target", "mode"])
def test_required_fields(missing):
    data = minimal()
    del data[missing]
    with pytest.raises(DslError, match=missing):
        spec_from_dict(data)


def test_goals_must_be_a_non_empty_list():
    with pytest.raises(DslError, match="goals"):
        spec_from_dict(minimal(goals=[]))
    with pytest.raises(DslError, match="goals"):
        spec_from_dict(minimal(goals={"id": "g1"}))


def test_missing_goal_id_names_the_index():
    with pytest.raises(DslError, match=r"goals\[0\]\.id"):
        spec_from_dict(minimal(goals=[{"verify": {"event": "done"}}]))


def test_duplicate_goal_ids_are_rejected_including_nested():
    goals = [
        {"id": "a", "verify": {"event": "x"}},
        {"id": "b", "children": [{"id": "a", "verify": {"event": "y"}}]},
    ]
    with pytest.raises(DslError, match="duplicate goal id 'a'"):
        spec_from_dict(minimal(goals=goals))


def test_a_goal_without_verify_or_children_is_rejected():
    with pytest.raises(DslError, match=r"goals\[0\]\.verify"):
        spec_from_dict(minimal(goals=[{"id": "g1"}]))


def test_unknown_verify_kind_is_rejected_with_context():
    with pytest.raises(DslError, match=r"goals\[0\]\.verify"):
        spec_from_dict(minimal(goals=[{"id": "g1", "verify": {"screenshot": "x"}}]))


@pytest.mark.parametrize("retries", [-1, "2", 1.5, True])
def test_invalid_retries_are_rejected(retries):
    goal = {"id": "g1", "verify": {"event": "done"}, "retries": retries}
    with pytest.raises(DslError, match="retries"):
        spec_from_dict(minimal(goals=[goal]))


def test_unknown_check_kind_lists_the_known_ones():
    with pytest.raises(DslError) as excinfo:
        spec_from_dict(minimal(checks=[{"visual_diff": {}}]))
    message = str(excinfo.value)
    assert "checks[0]" in message
    assert "crash_free" in message


def test_checks_must_be_single_key_mappings():
    with pytest.raises(DslError, match="checks"):
        spec_from_dict(minimal(checks="crash_free"))
    with pytest.raises(DslError, match=r"checks\[0\]"):
        spec_from_dict(minimal(checks=[{"perf": {}, "visual": {}}]))


def test_artifacts_must_be_a_mapping():
    with pytest.raises(DslError, match="artifacts"):
        spec_from_dict(minimal(artifacts=["video"]))


def test_top_level_must_be_a_mapping():
    with pytest.raises(DslError):
        spec_from_dict(["not", "a", "mapping"])


def test_nested_goals_are_parsed_without_a_parent_verify():
    goals = [
        {
            "id": "chapter",
            "timeout": "30m",
            "children": [
                {"id": "one", "verify": {"vision": "hud"}},
                {"id": "two", "verify": {"event": "win"}, "timeout": "5m"},
            ],
        }
    ]
    spec = spec_from_dict(minimal(goals=goals))

    chapter = spec.goal.children[0]
    assert chapter.verify is None
    assert [child.id for child in chapter.children] == ["one", "two"]
    assert chapter.children[1].timeout_ms == pytest.approx(300_000.0)
