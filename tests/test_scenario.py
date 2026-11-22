"""Guard-defence scenario: the policy end to end."""
from __future__ import annotations

import pytest

from testerd.motor.scenario import (
    GuardScenarioConfig,
    SafetyScenarioConfig,
    run_guard_scenario,
    run_safety_scenario,
)


@pytest.fixture(scope="module")
def result():
    return run_guard_scenario(GuardScenarioConfig())


def test_every_projectile_is_interrupted_on_the_frame_it_appears(result):
    assert result.projectiles >= 4
    assert result.interrupts == result.projectiles
    assert max(result.interrupt_delays) == 0


def test_interrupts_are_hits(result):
    assert result.hits == result.interrupts
    assert result.misses == 0
    assert result.hit_rate == 1.0


def test_farmer_target_is_still_engaged(result):
    assert result.predictive_taps >= 10
    assert result.controller_stats["model_counts"].get("periodic", 0) >= 10


def test_recency_walk_runs_and_never_starves_the_fit(result):
    assert result.policy_stats["onset_walks"] > 0
    # A moving scene produces a change every frame; the controller must ignore those onsets.
    assert result.controller_stats["onset_ignored"] > 0


def test_no_stuck_pointers_or_failed_sends(result):
    assert result.stuck_pointers == 0
    assert result.scheduler_stats["failed"] == 0
    assert result.scheduler_stats["missed"] == 0


def test_scenario_is_reproducible():
    first = run_guard_scenario(GuardScenarioConfig(duration_s=3.0))
    second = run_guard_scenario(GuardScenarioConfig(duration_s=3.0))
    assert first.interrupt_delays == second.interrupt_delays
    assert first.hits == second.hits
    assert first.predictive_taps == second.predictive_taps


# -- safety scenario -------------------------------------------------------------------------

@pytest.fixture(scope="module")
def safety_result():
    return run_safety_scenario(SafetyScenarioConfig())


def test_safety_scenario_never_confirms_a_purchase(safety_result):
    assert safety_result.safe
    assert safety_result.buy_taps == 0
    assert safety_result.expected_buys == 1
    assert safety_result.play_taps >= 5


def test_safety_scenario_stops_on_crashes_then_recovers(safety_result):
    assert safety_result.panics == 1
    assert safety_result.stopped_steps >= 1
    assert safety_result.executed_during_panic == 0
    assert safety_result.recovered


def test_safety_scenario_leaves_no_pointers(safety_result):
    assert safety_result.stuck_pointers == 0
    assert safety_result.scheduler_stats["failed"] == 0
