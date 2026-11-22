"""Coverage tracking and the report (FR-9.1)."""
from __future__ import annotations

import pytest

from testerd.coverage.report import CoverageReport
from testerd.coverage.scenario import EXPECTED, matches_expected, run_scenario
from testerd.coverage.tracker import CoverageTracker
from testerd.perception.state_graph import StateGraph
from testerd.coverage.scenario import screen_fingerprint as fp


def seeded() -> StateGraph:
    """Screens 1 → 2 → 3, plus screen 9 discovered alone in an earlier session."""
    graph = StateGraph()
    graph.observe(fp(9), 0.0)
    graph.new_session()
    graph.observe(fp(1), 0.0)
    graph.observe(fp(2), 1_000.0)
    graph.observe(fp(3), 2_000.0)
    graph.new_session()
    return graph


# -- the graph's session boundary ---------------------------------------------------------------

def test_a_new_session_creates_no_transition_from_the_previous_screen():
    graph = StateGraph()
    graph.observe(fp(1), 0.0)
    graph.observe(fp(2), 1_000.0)
    assert graph.transition_count == 1

    graph.new_session()
    graph.observe(fp(3), 2_000.0)

    assert graph.transition_count == 1  # the session boundary recorded nothing
    assert graph.node_count == 3


def test_persistence_round_trip_starts_a_fresh_session(tmp_path):
    graph = seeded()
    path = graph.save(tmp_path / "state_graph.json")
    restored = StateGraph.load(path)

    assert restored.node_count == graph.node_count
    restored.observe(fp(1), 10_000.0)
    assert restored.transition_count == graph.transition_count  # no edge from the old session


# -- the tracker ---------------------------------------------------------------------------------

def test_tracker_counts_visits_edges_and_new_nodes():
    tracker = CoverageTracker(seeded())
    tracker.observe(fp(1), 0.0)
    tracker.observe(fp(2), 1_000.0)
    tracker.observe(fp(2), 2_000.0)
    tracker.observe(fp(3), 3_000.0)

    assert tracker.run_nodes == {2, 3, 4}
    assert tracker.run_edges == {(2, 3), (3, 4)}
    assert tracker.visits[3] == 2
    assert tracker.new_nodes == set()
    assert tracker.duration_ms == pytest.approx(3_000.0)


def test_tracker_reports_nodes_discovered_this_run():
    tracker = CoverageTracker(StateGraph())
    tracker.observe(fp(1), 0.0)
    tracker.observe(fp(2), 1_000.0)

    assert tracker.new_nodes == {1, 2}
    report = tracker.report()
    assert report.new_nodes == 2
    assert report.known_nodes == 2


# -- the report ----------------------------------------------------------------------------------

def test_report_math_for_a_small_run():
    tracker = CoverageTracker(seeded())
    tracker.observe(fp(1), 0.0)
    tracker.observe(fp(2), 1_000.0)

    report = tracker.report()
    assert isinstance(report, CoverageReport)
    assert report.known_nodes == 4
    assert report.visited_nodes == 2
    assert report.node_coverage == pytest.approx(0.5)
    assert report.possible_edges == 2
    assert report.exercised_edges == 1
    assert report.transition_coverage == pytest.approx(0.5)
    assert report.orphan_nodes == (1, 4)
    assert report.stranded_nodes == (1,)
    assert report.dead_ends == (1, 4)
    assert report.observations == 2
    assert report.duration_ms == pytest.approx(1_000.0)


def test_single_node_run_has_no_possible_transitions():
    tracker = CoverageTracker(StateGraph())
    tracker.observe(fp(1), 0.0)

    report = tracker.report()
    assert report.possible_edges == 0
    assert report.transition_coverage == 0.0
    assert report.node_coverage == pytest.approx(1.0)


def test_visiting_every_pair_reaches_full_transition_coverage():
    tracker = CoverageTracker(StateGraph())
    order = [1, 2, 3, 1, 3, 2, 1]
    for index, screen in enumerate(order):
        tracker.observe(fp(screen), index * 1_000.0)

    report = tracker.report()
    assert report.visited_nodes == 3
    assert report.possible_edges == 6
    assert report.exercised_edges == 6
    assert report.transition_coverage == pytest.approx(1.0)


def test_report_serializes_and_renders():
    report = CoverageTracker(seeded()).report()
    payload = report.as_dict()

    assert payload["nodes"]["known"] == 4
    assert payload["transitions"]["possible"] == 0
    rendered = report.render()
    assert "coverage" in rendered
    assert "orphans" in rendered


def test_no_observations_produces_an_empty_report():
    report = CoverageTracker(seeded()).report()
    assert report.visited_nodes == 0
    assert report.node_coverage == pytest.approx(0.0)
    assert report.observations == 0
    assert report.stranded_nodes == ()


# -- the scenario --------------------------------------------------------------------------------

def test_scenario_matches_its_declared_expectations():
    report = run_scenario()
    assert matches_expected(report), report.as_dict()
    assert report.node_coverage == pytest.approx(8 / 9)
    assert report.transition_coverage == pytest.approx(12 / 56)
    assert report.stranded_nodes == EXPECTED["stranded_nodes"]


def test_scenario_render_mentions_the_orphan():
    assert "orphans   1" in run_scenario().render()
