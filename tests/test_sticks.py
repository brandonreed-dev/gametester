"""Stick auto-detection: geometry proposes, echo disposes, a human confirms (FR-13.7)."""
from __future__ import annotations

import numpy as np
import pytest

from testerd.perception.sticks import (
    detect_sticks,
    evaluate_layout,
    find_circles,
    render_stick_frame,
    stick_echo,
)

TRUTH = ((270.0, 1500.0, 190.0), (810.0, 1500.0, 190.0))


def paused_frame() -> np.ndarray:
    return render_stick_frame()


def test_find_circles_locates_a_single_ring():
    frame = render_stick_frame(
        width=480, height=360, sticks=((140.0, 200.0, 80.0),), decoys=()
    )

    circles = find_circles(frame, min_radius=30.0, max_radius=140.0)

    assert circles, "a painted ring must produce a candidate"
    best = circles[0]
    assert abs(best.x - 140.0) <= 8.0
    assert abs(best.y - 200.0) <= 8.0
    assert abs(best.radius - 80.0) / 80.0 <= 0.12
    assert best.support == 1.0


def test_a_blank_frame_proposes_nothing():
    blank = np.full((360, 480, 3), 40, dtype=np.uint8)

    assert find_circles(blank, min_radius=30.0, max_radius=140.0) == ()


def test_vision_alone_cannot_separate_a_decorative_ring():
    layout = detect_sticks(paused_frame())

    assert len(layout.proposals) == 3
    assert all(proposal.echo is None for proposal in layout.proposals)


def test_echo_separates_real_sticks_from_a_decorative_ring():
    layout = detect_sticks(paused_frame(), probe=stick_echo(TRUTH))

    assert len(layout.proposals) == 3
    decoy = min(layout.proposals, key=lambda proposal: proposal.y)
    assert decoy.y < 500.0
    assert decoy.echo == 0.0
    assert not decoy.echo_confirmed
    confirmed = layout.confident_indices()
    assert len(confirmed) == 2
    assert all(layout.proposals[index].echo > 0.3 for index in confirmed)


def test_echo_confirmed_regions_rank_first():
    layout = detect_sticks(paused_frame(), probe=stick_echo(TRUTH))

    ranked = layout.ranked()

    assert all(proposal.echo_confirmed for proposal in ranked[:2])
    assert not ranked[-1].echo_confirmed


def test_confirmation_is_an_explicit_step():
    layout = detect_sticks(paused_frame(), probe=stick_echo(TRUTH))

    assert layout.confirmed is False
    with pytest.raises(ValueError, match="confirm"):
        layout.to_dual_stick()

    confirmed = layout.confirm(layout.confident_indices())
    assert confirmed.confirmed is True
    assert len(confirmed.sticks()) == 2
    with pytest.raises(IndexError, match="proposal 9"):
        confirmed.confirm([9])


def test_the_accepted_layout_becomes_a_dual_stick_without_code():
    layout = detect_sticks(paused_frame(), probe=stick_echo(TRUTH))
    config = layout.confirm(layout.confident_indices()).to_dual_stick(deadzone=0.14)

    assert config.move.center[0] < config.aim.center[0]
    assert abs(config.move.radius - 190.0) / 190.0 <= 0.10
    assert config.move.deadzone == 0.14
    assert (config.move_pointer, config.aim_pointer, config.fire_pointer) == (0, 1, 2)


def test_evaluate_layout_matches_both_ground_truth_sticks():
    layout = detect_sticks(paused_frame(), probe=stick_echo(TRUTH))
    report = evaluate_layout(layout.confirm(layout.confident_indices()), TRUTH)

    assert report["matched"] == 2
    assert report["missing"] == []
    assert report["accepted"] == 2
    for _, offset, radius_error in report["matches"]:
        assert offset <= 9.5
        assert abs(radius_error) <= 28.5


def test_detection_is_deterministic():
    first = detect_sticks(paused_frame(), probe=stick_echo(TRUTH))
    second = detect_sticks(paused_frame(), probe=stick_echo(TRUTH))

    assert first.proposals == second.proposals


def test_cli_detects_and_confirms_with_a_decoy(capsys):
    from testerd.cli import main

    assert main(["sim-sticks"]) == 0

    out = capsys.readouterr().out
    assert "rejected by echo" in out
    assert "RESULT PASS" in out


def test_cli_vision_only_reports_no_echo(capsys):
    import json

    from testerd.cli import main

    assert main(["sim-sticks", "--no-echo", "--json"]) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert all(item["echo"] is None for item in payload["proposed"])
    assert payload["decoy_rejected"] is False
