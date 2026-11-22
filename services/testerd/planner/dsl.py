"""Test DSL (FR-6.2): the run file, validated before anything starts.

The DSL is the contract between a person and a run: profile, target, mode, goals, checks, artifacts.
Invalid input must fail *here*, with the key that is wrong — not forty minutes into a session with a
silently ignored goal.

    goals:
      - id: finish_tutorial
        description: Complete the tutorial
        verify: {event: tutorial_complete}
        timeout: 12m
        retries: 2

    checks:
      - crash_free: {watch: logcat}
      - perf: {metric: frame_time_p95_ms, max: 22}
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .goals import Goal
from .verification import VerifyError, validate_spec

CHECK_KINDS = ("crash_free", "perf", "invariant", "visual")
REQUIRED_FIELDS = ("profile", "target", "mode")

_DURATION = re.compile(r"^(\d+(?:\.\d+)?)\s*(ms|m|s|h)$")
_UNITS = {"ms": 1.0, "s": 1000.0, "m": 60_000.0, "h": 3_600_000.0}


class DslError(ValueError):
    """The run file is invalid. The message names the offending key."""


@dataclass(frozen=True)
class RunSpec:
    profile: str
    target: str
    mode: str
    goal: Goal
    checks: tuple[dict, ...] = ()
    artifacts: dict = field(default_factory=dict)
    engine: str | None = None
    persona: str | None = None
    control_scheme: str | None = None
    source: str | None = None

    @property
    def goal_ids(self) -> list[str]:
        return [goal.id for goal in self.goal.walk()]


def parse_duration(value, where: str = "duration") -> float:
    if isinstance(value, bool):
        raise DslError(f"{where}: expected a duration like '12m', got a boolean")
    if isinstance(value, (int, float)):
        if value <= 0:
            raise DslError(f"{where}: must be > 0")
        return float(value)  # bare numbers are milliseconds
    if not isinstance(value, str):
        raise DslError(f"{where}: expected a duration like '12m', got {value!r}")
    match = _DURATION.match(value.strip().lower())
    if not match:
        raise DslError(f"{where}: {value!r} is not a duration (use ms, s, m or h, e.g. '12m')")
    amount, unit = match.groups()
    return float(amount) * _UNITS[unit]


def _build_goal(item, where: str, prefix: str) -> Goal:
    if not isinstance(item, dict):
        raise DslError(f"{prefix}{where}: expected a mapping")

    goal_id = item.get("id")
    if not isinstance(goal_id, str) or not goal_id.strip():
        raise DslError(f"{prefix}{where}.id: required non-empty string")

    children_data = item.get("children", [])
    if children_data is None:
        children_data = []
    if not isinstance(children_data, list):
        raise DslError(f"{prefix}{where}.children: expected a list")
    children = tuple(
        _build_goal(child, f"{where}.children[{index}]", prefix)
        for index, child in enumerate(children_data)
    )

    verify = item.get("verify")
    if verify is None and not children:
        raise DslError(f"{prefix}{where}.verify: required when the goal has no children")
    if verify is not None:
        try:
            validate_spec(verify)
        except VerifyError as exc:
            raise DslError(f"{prefix}{where}.verify: {exc}") from exc

    retries = item.get("retries", 0)
    if isinstance(retries, bool) or not isinstance(retries, int) or retries < 0:
        raise DslError(f"{prefix}{where}.retries: expected a non-negative integer")

    timeout = parse_duration(item.get("timeout", "10m"), f"{prefix}{where}.timeout")

    description = item.get("description") or goal_id
    if not isinstance(description, str):
        raise DslError(f"{prefix}{where}.description: expected a string")

    return Goal(
        id=goal_id,
        description=description,
        verify=verify,
        timeout_ms=timeout,
        retries=retries,
        children=children,
    )


def spec_from_dict(data, source: str | None = None) -> RunSpec:
    prefix = f"{source}: " if source else ""
    if not isinstance(data, dict):
        raise DslError(f"{prefix}expected a mapping at the top level")

    for field_name in REQUIRED_FIELDS:
        value = data.get(field_name)
        if not isinstance(value, str) or not value.strip():
            raise DslError(f"{prefix}{field_name}: required non-empty string")

    goals_data = data.get("goals")
    if not isinstance(goals_data, list) or not goals_data:
        raise DslError(f"{prefix}goals: required non-empty list")
    children = tuple(
        _build_goal(item, f"goals[{index}]", prefix) for index, item in enumerate(goals_data)
    )

    seen: set[str] = set()
    for goal in children:
        for node in goal.walk():
            if node.id in seen:
                raise DslError(f"{prefix}goals: duplicate goal id {node.id!r}")
            seen.add(node.id)

    checks_data = data.get("checks", [])
    if checks_data is None:
        checks_data = []
    if not isinstance(checks_data, list):
        raise DslError(f"{prefix}checks: expected a list")
    checks = []
    for index, check in enumerate(checks_data):
        if not isinstance(check, dict) or len(check) != 1:
            raise DslError(f"{prefix}checks[{index}]: expected a single-key mapping")
        kind = next(iter(check))
        if kind not in CHECK_KINDS:
            raise DslError(
                f"{prefix}checks[{index}]: unknown check kind {kind!r}; known: {list(CHECK_KINDS)}"
            )
        checks.append(check)

    artifacts = data.get("artifacts", {}) or {}
    if not isinstance(artifacts, dict):
        raise DslError(f"{prefix}artifacts: expected a mapping")

    root = Goal(
        id="run",
        description=f"Run {len(children)} goal(s)",
        verify=None,
        timeout_ms=sum(child.timeout_ms for child in children) + 60_000.0,
        children=children,
    )

    return RunSpec(
        profile=str(data["profile"]),
        target=str(data["target"]),
        mode=str(data["mode"]),
        goal=root,
        checks=tuple(checks),
        artifacts=dict(artifacts),
        engine=data.get("engine"),
        persona=data.get("persona"),
        control_scheme=data.get("control_scheme"),
        source=source,
    )


def load_run_spec(path: str | Path) -> RunSpec:
    path = Path(path)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise DslError(f"{path}: invalid YAML: {exc}") from exc
    return spec_from_dict(data, source=str(path))
