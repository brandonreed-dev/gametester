"""Goal engine and verification (FR-6.1, FR-6.3, FR-6.5)."""
from __future__ import annotations

import pytest

from testerd.planner.engine import GoalEngine
from testerd.planner.goals import PASSED, Goal
from testerd.planner.simulation import run_goal_scenario
from testerd.planner.verification import Event, Observation, VerifyError, verify


class Actions:
    def __init__(self, actions=()):
        self.actions = list(actions)
        self.retries: list[tuple[str, int]] = []

    def step(self, goal, observation, attempt):
        return self.actions.pop(0) if self.actions else None

    def on_retry(self, goal, attempt):
        self.retries.append((goal.id, attempt))


def leaf(goal_id="g", verify_spec=None, timeout_ms=10_000.0, retries=0):
    return Goal(
        id=goal_id,
        description=goal_id,
        verify=verify_spec or {"event": "done"},
        timeout_ms=timeout_ms,
        retries=retries,
    )


# -- verification -----------------------------------------------------------------------------

def test_event_verification_matches_name_and_fields():
    observation = Observation(events=(Event("level_complete", {"level": "level_01"}),))
    assert verify({"event": "level_complete"}, observation)
    assert verify({"event": "level_complete", "level": "level_01"}, observation)
    assert not verify({"event": "level_complete", "level": "level_02"}, observation)
    assert not verify({"event": "tutorial_complete"}, observation)


def test_vision_verification_matches_state_or_labels():
    observation = Observation(state="level_1_hud", labels=("enemy",))
    assert verify({"vision": "level_1_hud"}, observation)
    assert verify({"vision": "enemy"}, observation)
    assert not verify({"vision": "menu"}, observation)


def test_composites():
    observation = Observation(state="results", events=(Event("win"),))
    assert verify({"all": [{"vision": "results"}, {"event": "win"}]}, observation)
    assert verify({"any": [{"vision": "menu"}, {"event": "win"}]}, observation)
    assert not verify({"all": [{"vision": "results"}, {"event": "lose"}]}, observation)


def test_invalid_specs_are_rejected():
    with pytest.raises(VerifyError):
        verify({}, Observation())
    with pytest.raises(VerifyError):
        verify({"screenshot": "x"}, Observation())
    with pytest.raises(VerifyError):
        verify({"all": []}, Observation())
    with pytest.raises(VerifyError):
        verify({"event": ""}, Observation())


def test_a_goal_needs_a_spec_or_children():
    with pytest.raises(ValueError):
        Goal(id="empty", description="", verify=None)


# -- engine -----------------------------------------------------------------------------------

def test_a_goal_passes_when_its_event_arrives():
    strategy = Actions(["tap", "tap"])
    engine = GoalEngine(leaf(), strategy)

    assert engine.tick(0.0, Observation()).action == "tap"
    assert engine.tick(1_000.0, Observation()).action == "tap"
    result = engine.tick(2_000.0, Observation(events=(Event("done"),)))

    assert result.status == "done"
    assert engine.status == "done"
    assert engine.actions == ["tap", "tap"]
    assert engine.episodes[-1].outcome == PASSED
    assert engine.episodes[-1].elapsed_ms == pytest.approx(2_000.0)


def test_waiting_does_not_act():
    engine = GoalEngine(leaf(), Actions([]))
    result = engine.tick(0.0, Observation())
    assert result.status == "running"
    assert result.action is None
    assert engine.actions == []


def test_timeout_retries_with_the_attempt_number():
    strategy = Actions(["a", "b", "c"])
    engine = GoalEngine(leaf(timeout_ms=1_000.0, retries=1), strategy)

    assert engine.tick(0.0, Observation()).status == "running"
    retry = engine.tick(1_500.0, Observation())
    assert retry.status == "retrying"
    assert strategy.retries == [("g", 2)]

    result = engine.tick(2_000.0, Observation(events=(Event("done"),)))
    assert result.status == "done"
    assert engine.episodes[0].outcome == "timed_out"
    assert engine.episodes[-1].outcome == PASSED


def test_exhausted_retries_abort_with_a_repro():
    strategy = Actions(["a", "b"])
    engine = GoalEngine(leaf(timeout_ms=1_000.0, retries=1), strategy)

    engine.tick(0.0, Observation())
    engine.tick(1_500.0, Observation())  # retry
    result = engine.tick(3_000.0, Observation())

    assert result.status == "aborted"
    assert result.finished
    assert engine.status == "aborted"
    assert engine.repro["goal"] == "g"
    assert engine.repro["reason"] == "timeout"
    assert engine.repro["attempts"] == 1
    assert engine.repro["actions"] == ["a"]  # the second tick timed out before it could act


def test_children_run_before_their_parent():
    reach = leaf("reach", {"vision": "hud"})
    finish = leaf("finish", {"event": "win"})
    root = Goal(id="root", description="", verify=None, children=(reach, finish))
    engine = GoalEngine(root, Actions([]))

    engine.tick(0.0, Observation(state="hud"))
    assert reach.status == PASSED
    assert finish.status == "running"
    engine.tick(1_000.0, Observation(events=(Event("win"),)))
    assert engine.status == "done"


def test_a_goal_clock_starts_when_it_becomes_active_not_when_it_is_pushed():
    slow = Goal(id="slow", description="", verify={"event": "slow_done"}, timeout_ms=60_000.0)
    quick = Goal(id="quick", description="", verify={"event": "quick_done"}, timeout_ms=5_000.0)
    root = Goal(id="root", description="", verify=None, children=(slow, quick))
    engine = GoalEngine(root, Actions([]))

    # `quick` is pushed at t=0 but only becomes active after `slow` finishes at t=40 s.
    engine.tick(0.0, Observation())
    engine.tick(40_000.0, Observation(events=(Event("slow_done"),)))
    assert engine.active_goal.id == "quick"

    result = engine.tick(44_000.0, Observation())
    assert result.status == "running"  # 4 s into its own 5 s budget, not 44 s into it


def test_checkpoints_are_taken_when_goals_pass():
    checkpoints: list[str] = []
    goal = leaf()
    engine = GoalEngine(goal, Actions([]), checkpoint=checkpoints.append)

    engine.tick(0.0, Observation(events=(Event("done"),)))
    assert checkpoints == ["g"]


def test_done_is_terminal():
    engine = GoalEngine(leaf(), Actions([]))
    engine.tick(0.0, Observation(events=(Event("done"),)))
    after = engine.tick(10_000.0, Observation())
    assert after.status == "done"
    assert after.reason == "finished"


# -- the ladder end to end ----------------------------------------------------------------------

def test_scenario_completes_the_tutorial_and_level_unattended():
    result = run_goal_scenario()

    assert result.status == "done"
    assert all(goal["status"] in ("passed", "running") for goal in result.goal_summary)
    assert result.actions >= 8


def test_softlock_triggers_retry_then_backtrack_then_abort():
    result = run_goal_scenario(softlock=True)

    assert result.status == "aborted"
    assert result.backtracks == 1
    assert result.repro is not None
    assert result.repro["goal"] == "complete_level"
    assert result.repro["reason"] == "timeout"
    outcomes = [episode["outcome"] for episode in result.repro["episodes"]]
    assert outcomes.count("timed_out") >= 3
    # The backtrack re-ran the level's subtree: reach_level passed twice.
    reached = [episode for episode in result.repro["episodes"] if episode["goal"] == "reach_level"]
    assert len(reached) == 2
