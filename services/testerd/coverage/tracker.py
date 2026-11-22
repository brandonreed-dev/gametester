"""Run-scoped coverage bookkeeping (FR-9.1).

The state graph is the persistent map. Coverage is a question about **one run** against that map:
which nodes were visited, which transitions were exercised, and what was discovered for the first
time. That is a different object, so it lives beside the graph rather than inside it — the graph's
serialized format stays unchanged, and a run's numbers cannot be confused with another's.

Definitions, stated once because coverage numbers are easy to make meaningless:

* **node coverage** = nodes visited this run / nodes known after it (new ones included).
* **transition coverage** = distinct edges exercised / directed pairs among the visited nodes
  (`visited × (visited − 1)`). The denominator is the transitions that *could* exist between screens
  the run actually saw — not the whole graph, which would make one run look terrible for not visiting
  a screen it never reached.
* **new** = first observed in this run, measured against a snapshot taken at construction.
* **stranded** = known nodes with no path from the run's start node through known edges.
* **dead end** = known node with no outgoing edge at all.
"""
from __future__ import annotations

from collections import Counter

from ..perception.state_graph import StateGraph


class CoverageTracker:
    def __init__(self, graph: StateGraph | None = None) -> None:
        self.graph = graph if graph is not None else StateGraph()
        self._pre_nodes = set(self.graph.nodes)
        self._pre_edges = {
            (node_id, target)
            for node_id, node in self.graph.nodes.items()
            for target in node.transitions
        }
        self.run_nodes: set[int] = set()
        self.run_edges: set[tuple[int, int]] = set()
        self.visits: Counter[int] = Counter()
        self.new_nodes: set[int] = set()
        self.observations = 0
        self.first_node: int | None = None
        self.started_ms: float | None = None
        self.ended_ms: float | None = None
        self._last_node: int | None = None

    def observe(self, fingerprint, t_ms: float) -> tuple[int, bool]:
        """Feed one frame's fingerprint. Returns (node id, is_new_node_this_run)."""
        node_id, is_new_node = self.graph.observe(fingerprint, t_ms)

        if self.started_ms is None:
            self.started_ms = float(t_ms)
            self.first_node = node_id
        self.ended_ms = float(t_ms)

        if node_id not in self._pre_nodes:
            self.new_nodes.add(node_id)
        self.run_nodes.add(node_id)
        self.visits[node_id] += 1
        self.observations += 1

        if self._last_node is not None and self._last_node != node_id:
            self.run_edges.add((self._last_node, node_id))
        self._last_node = node_id
        return node_id, node_id in self.new_nodes

    # -- metrics ------------------------------------------------------------------------
    @property
    def duration_ms(self) -> float:
        if self.started_ms is None or self.ended_ms is None:
            return 0.0
        return max(0.0, self.ended_ms - self.started_ms)

    def new_edges(self) -> set[tuple[int, int]]:
        return self.run_edges - self._pre_edges

    def known_edges(self) -> set[tuple[int, int]]:
        return {
            (node_id, target)
            for node_id, node in self.graph.nodes.items()
            for target in node.transitions
        }

    def _reachable(self, start: int) -> set[int]:
        adjacency: dict[int, set[int]] = {}
        for source, target in self.known_edges():
            adjacency.setdefault(source, set()).add(target)
        seen = {start}
        frontier = [start]
        while frontier:
            current = frontier.pop()
            for target in adjacency.get(current, ()):
                if target not in seen:
                    seen.add(target)
                    frontier.append(target)
        return seen

    def report(self):
        from .report import CoverageReport

        known_nodes = set(self.graph.nodes)
        visited = len(self.run_nodes)
        known = len(known_nodes)
        possible_edges = visited * (visited - 1) if visited > 1 else 0
        exercised = len(self.run_edges)

        stranded: tuple[int, ...] = ()
        if self.first_node is not None and known_nodes:
            reachable = self._reachable(self.first_node)
            stranded = tuple(sorted(known_nodes - reachable - {self.first_node}))

        dead_ends = tuple(
            sorted(node_id for node_id, node in self.graph.nodes.items() if not node.transitions)
        )
        orphans = tuple(sorted(known_nodes - self.run_nodes))
        top = sorted(self.visits.items(), key=lambda item: (-item[1], item[0]))[:5]

        return CoverageReport(
            known_nodes=known,
            visited_nodes=visited,
            new_nodes=len(self.new_nodes),
            node_coverage=(visited / known) if known else 0.0,
            possible_edges=possible_edges,
            exercised_edges=exercised,
            transition_coverage=(exercised / possible_edges) if possible_edges else 0.0,
            new_edges=len(self.new_edges()),
            known_edges=len(self.known_edges()),
            orphan_nodes=orphans,
            stranded_nodes=stranded,
            dead_ends=dead_ends,
            top_visited=tuple(
                {
                    "id": node_id,
                    "visits": count,
                    "total_visits": self.graph.nodes[node_id].visits,
                }
                for node_id, count in top
                if node_id in self.graph.nodes
            ),
            observations=self.observations,
            duration_ms=self.duration_ms,
        )
