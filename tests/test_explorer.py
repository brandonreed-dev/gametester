"""Frontier exploration over the state graph (FR-9.1 -> FR-6.1)."""
from __future__ import annotations

import json

import pytest

from testerd.coverage.exploration import exploration_map, run_explorer_scenario
from testerd.coverage.explorer import ExplorationPlanner
from testerd.coverage.scenario import screen_fingerprint
from testerd.perception.state_graph import StateGraph


def build(sequence):
    graph = StateGraph()
    mapping: dict[int, int] = {}
    for index, screen in enumerate(sequence):
        node_id, _ = graph.observe(screen_fingerprint(screen), index * 1_000.0)
        mapping.setdefault(screen, node_id)
    return graph, mapping


def star():
    # 1 <-> 2, 1 <-> 3, 1 <-> 4 (screen 4 is a dead end)
    return build([1, 2, 1, 3, 1, 4])


def test_prefers_an_unvisited_neighbour():
    graph, mapping = star()
    target = ExplorationPlanner().choose(graph, mapping[1], {mapping[1]})

    assert target.kind == "unvisited"
    assert target.node_id == mapping[2]
    assert target.edge == (mapping[1], mapping[2])
    assert target.path == (mapping[1],)


def test_walks_to_a_frontier_at_distance():
    graph, mapping = star()
    target = ExplorationPlanner().choose(graph, mapping[2], {mapping[1], mapping[2]})

    assert target.kind == "frontier"
    assert target.node_id == mapping[3]
    assert target.path == (mapping[2], mapping[1])


def test_novelty_breaks_ties_between_equally_close_targets():
    graph, mapping = build([1, 2, 1, 2, 1, 2, 1, 3, 1, 4])
    assert graph.nodes[mapping[2]].visits == 3

    target = ExplorationPlanner().choose(graph, mapping[1], {mapping[1]})

    assert target.node_id == mapping[3]  # fewer visits beats the lower node id


def test_deepens_when_everything_reachable_has_been_visited():
    graph, mapping = star()
    visited = set(mapping.values())
    target = ExplorationPlanner().choose(graph, mapping[1], visited)

    assert target.kind == "deepen"
    assert target.edge is None
    assert target.node_id != mapping[1]
    assert "fewest visits" in target.reason


def test_exhausted_on_an_isolated_screen():
    graph, mapping = build([1])
    target = ExplorationPlanner().choose(graph, mapping[1], {mapping[1]})

    assert target.exhausted
    assert "nothing reachable" in target.reason


def test_unknown_current_node_is_reported():
    graph, mapping = star()
    target = ExplorationPlanner().choose(graph, 999, set())
    assert target.exhausted
    assert "not in the graph" in target.reason


def test_stranded_nodes_are_reported_not_chased():
    graph, mapping = build([1])
    graph.new_session()
    stranded, _ = graph.observe(screen_fingerprint(99), 50_000.0)
    graph.new_session()

    target = ExplorationPlanner().choose(graph, mapping[1], {mapping[1]})

    assert target.exhausted
    assert "stranded" in target.reason
    assert str(stranded) in target.reason


def test_scenario_reaches_every_reachable_screen():
    result = run_explorer_scenario()

    assert result.coverage == pytest.approx(1.0)
    assert len(result.steps) == 3
    assert result.stranded == ()
    assert [step.kind for step in result.steps] == ["frontier", "unvisited", "unvisited"]


def test_scenario_reports_a_stranded_screen_without_chasing_it():
    result = run_explorer_scenario(stranded=True)

    assert result.coverage == pytest.approx(1.0)
    assert len(result.stranded) == 1
    targeted = {step.node_id for step in result.steps}
    assert not (targeted & set(result.stranded))


def test_plans_are_deterministic():
    graph, mapping = exploration_map()
    first = ExplorationPlanner().choose(graph, mapping[4], {mapping[1], mapping[2], mapping[4]})
    second = ExplorationPlanner().choose(graph, mapping[4], {mapping[1], mapping[2], mapping[4]})
    assert json.dumps(first.as_dict(), sort_keys=True) == json.dumps(
        second.as_dict(), sort_keys=True
    )


def test_cli_exit_codes():
    from testerd.cli import main

    assert main(["sim-explore"]) == 0
    assert main(["sim-explore", "--stranded"]) == 0
