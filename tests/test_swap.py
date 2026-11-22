"""Hot-swap: quiesce -> load -> warmup -> atomic swap (FR-12.8, SM-7)."""
from __future__ import annotations

import pytest

from testerd.runtime.fake import FakeClock, FakeRuntime
from testerd.runtime.scenario import BOOTSTRAP, TARGET, run_swap_scenario
from testerd.runtime.swap import Slot, SwapPolicy


def make(*, policy: SwapPolicy | None = None, human_mode: bool = False, **runtime_kwargs):
    clock = FakeClock()
    runtime = FakeRuntime(clock, **runtime_kwargs)
    slot = Slot(
        runtime,
        policy or SwapPolicy(health_timeout_s=3.0),
        clock=clock,
        sleeper=clock.sleep,
        human_mode=human_mode,
    )
    return clock, runtime, slot


def test_a_cold_load_is_a_generation():
    _, runtime, slot = make()
    result = slot.swap("a")

    assert result.status == "swapped"
    assert result.previous is None
    assert result.generation == 1
    assert slot.serving and slot.bundle == "a"
    assert [name for name, _ in result.phases] == ["quiesce", "load", "warmup"]
    assert result.elapsed_s == pytest.approx(1.0)


def test_swap_replaces_the_slot_in_one_step():
    _, runtime, slot = make()
    slot.swap("a")
    result = slot.swap("b")

    assert result.status == "swapped"
    assert result.previous == "a" and slot.bundle == "b"
    assert result.generation == 2
    assert runtime.started == ["a", "b"] and runtime.stops == 1
    assert result.elapsed_s == pytest.approx(1.0)


def test_swapping_to_the_serving_bundle_is_a_noop():
    _, runtime, slot = make()
    slot.swap("a")
    result = slot.swap("a")

    assert result.status == "noop"
    assert result.elapsed_s == 0.0
    assert slot.generation == 1
    assert runtime.started == ["a"]


def test_a_slow_swap_is_reported_over_budget():
    clock = FakeClock()
    runtime = FakeRuntime(clock, start_s=4.2, warmup_s=1.6)
    slot = Slot(
        runtime,
        SwapPolicy(budget_s=5.0, health_timeout_s=3.0),
        clock=clock,
        sleeper=clock.sleep,
    )
    slot.swap("a")
    result = slot.swap("b")

    assert result.status == "swapped"  # it did swap; the budget is a metric, not a veto
    assert result.elapsed_s == pytest.approx(5.8)
    assert not result.within_budget


def test_an_unhealthy_bundle_rolls_back():
    _, runtime, slot = make(broken=("b",))
    slot.swap("a")
    result = slot.swap("b")

    assert result.status == "rolled_back"
    assert slot.bundle == "a" and slot.serving
    assert result.generation == 1
    assert "did not become healthy" in result.reason
    assert runtime.started == ["a", "b", "a"]
    assert [name for name, _ in result.phases] == ["quiesce", "load", "warmup", "rollback"]


def test_a_failed_rollback_leaves_the_slot_down():
    _, runtime, slot = make(broken=("b",))
    slot.swap("a")
    runtime.broken.add("a")
    result = slot.swap("b")

    assert result.status == "failed"
    assert not slot.serving
    assert slot.generation == 1
    assert "would not restart either" in result.reason


def test_mid_episode_is_refused_in_human_mode():
    _, runtime, slot = make(human_mode=True)
    slot.swap("a")
    result = slot.swap("b", mid_episode=True)

    assert result.status == "refused"
    assert result.elapsed_s == 0.0
    assert slot.bundle == "a" and slot.generation == 1
    assert runtime.started == ["a"]


def test_mid_episode_is_allowed_in_autonomous_mode():
    _, _, slot = make(human_mode=False)
    slot.swap("a")
    result = slot.swap("b", mid_episode=True)

    assert result.status == "swapped"
    assert slot.bundle == "b"


def test_a_server_serving_the_wrong_model_is_a_failed_swap():
    _, _, slot = make(wrong_identity={"qwen3-vl-4b": "qwen3-vl-9b"})
    slot.swap("qwen3-vl-9b")
    result = slot.swap("qwen3-vl-4b")

    assert result.status == "rolled_back"
    assert "reports" in result.reason
    assert slot.bundle == "qwen3-vl-9b"


def test_a_suffixed_identity_still_matches():
    _, _, slot = make(wrong_identity=None)
    slot.runtime.identity = lambda: "qwen3-vl-4b-instruct@q4_k_m"  # type: ignore[assignment]

    assert slot.swap("qwen3-vl-4b").status == "swapped"


def test_a_stop_failure_is_reported():
    _, _, slot = make(fail_stop=True)
    slot.swap("a")
    result = slot.swap("b")

    assert result.status == "failed"
    assert not slot.serving
    assert "quiesce" in result.reason


def test_generations_stay_in_step_with_the_served_bundle():
    _, _, slot = make()
    slot.swap("a")
    slot.swap("b")
    result = slot.swap("c")

    assert result.generation == 3
    assert slot.bundle == "c"


def test_stale_generations_are_detected():
    _, _, slot = make()
    slot.swap("a")
    captured = slot.generation
    slot.swap("b")

    assert slot.stale(captured)
    assert not slot.stale(slot.generation)


def test_scenario_fast_swaps_within_budget():
    result = run_swap_scenario("fast")

    assert [step.status for step in result.steps] == ["swapped", "refused", "swapped"]
    assert result.steps[-1].within_budget
    assert result.serving == TARGET
    assert result.generation == 2


def test_scenario_slow_is_over_budget():
    result = run_swap_scenario("slow")

    assert result.steps[-1].status == "swapped"
    assert not result.steps[-1].within_budget


def test_scenario_broken_rolls_back_to_the_previous_bundle():
    result = run_swap_scenario("broken")

    assert result.steps[-1].status == "rolled_back"
    assert result.serving == BOOTSTRAP
    assert result.generation == 1


def test_an_unknown_mode_is_rejected():
    with pytest.raises(ValueError):
        run_swap_scenario("turbo")


def test_the_swap_sequence_cold_loads_then_alternates():
    from testerd.cli import _swap_sequence

    assert _swap_sequence("a", "b", 1) == ["a", "b", "a"]
    assert _swap_sequence("a", "b", 2) == ["a", "b", "a", "b", "a"]
    assert _swap_sequence("a", "b", 0) == ["a", "b", "a"]


def test_live_swap_needs_its_arguments(tmp_path, capsys):
    from testerd.cli import main

    assert main(["sim-swap", "--live"]) == 2
    assert "--live needs" in capsys.readouterr().out

    assert main(["sim-swap", "--live", "--models", str(tmp_path)]) == 2
    assert "--live needs" in capsys.readouterr().out


def test_cli_exit_codes():
    from testerd.cli import main

    assert main(["sim-swap"]) == 0
    assert main(["sim-swap", "--slow"]) == 1
    assert main(["sim-swap", "--broken"]) == 0
