"""Exploration scenario: a six-screen map, three screens already seen (FR-6.1, FR-9.1).

The map is walked once to create exactly six transitions, then a run starts at screen 4 having seen
1, 2 and 4. A frontier planner should need three moves to see everything: 4 → 2 → 1 → 3, 3 → 5, 5 → 6.
The optional stranded screen is discovered in its own session and nothing links to it, so it must be
reported as unreachable rather than chased.
"""
from __future__ import annotations

from dataclasses import dataclass

from .explorer import ExplorationPlanner, ExplorationTarget, _adjacency, _bfs
from .scenario import screen_fingerprint


def exploration_map(stranded_screen: int = 0):
    graph = None
    from ..perception.state_graph import StateGraph

    graph = StateGraph()
    # The observation walk creates exactly these edges: 1→2, 2→4, 4→1, 1→3, 3→5, 5→6.
    counter = 0
    mapping: dict[int, int] = {}
    for screen in (1, 2, 4, 1, 3, 5, 6):
        node_id, _ = graph.observe(screen_fingerprint(screen), counter * 1_000.0)
        mapping.setdefault(screen, node_id)
        counter += 1

    if stranded_screen:
        graph.new_session()
        node_id, _ = graph.observe(screen_fingerprint(stranded_screen), counter * 1_000.0)
        mapping.setdefault(stranded_screen, node_id)
        graph.new_session()

    return graph, mapping


@dataclass
class ExplorerResult:
    steps: tuple[ExplorationTarget, ...]
    visited: int
    reachable: int
    nodes: int
    stranded: tuple[int, ...]

    @property
    def coverage(self) -> float:
        return self.visited / self.reachable if self.reachable else 0.0

    def as_dict(self) -> dict:
        return {
            "steps": [step.as_dict() for step in self.steps],
            "visited": self.visited,
            "reachable": self.reachable,
            "nodes": self.nodes,
            "coverage": round(self.coverage, 4),
            "stranded": list(self.stranded),
        }

    def summary(self) -> str:
        return (
            f"{self.steps[-1].kind if self.steps else 'none'} · {len(self.steps)} step(s) · "
            f"{self.visited}/{self.reachable} reachable visited ({self.coverage * 100:.0f}%) · "
            f"{len(self.stranded)} stranded"
        )


def run_explorer_scenario(*, stranded: bool = False, max_steps: int = 12) -> ExplorerResult:
    graph, mapping = exploration_map(stranded_screen=99 if stranded else 0)
    visited = {mapping[screen] for screen in (1, 2, 4)}
    current = mapping[4]
    planner = ExplorationPlanner()
    distance, _ = _bfs(_adjacency(graph), current)
    reachable = set(distance)

    steps: list[ExplorationTarget] = []
    for _ in range(max_steps):
        if reachable <= visited:
            break
        target = planner.choose(graph, current, visited)
        steps.append(target)
        if target.exhausted:
            break
        for node in target.path[1:]:
            visited.add(node)
            current = node
        if target.edge is not None:
            visited.add(target.edge[1])
            current = target.edge[1]

    return ExplorerResult(
        steps=tuple(steps),
        visited=len(visited & reachable),
        reachable=len(reachable),
        nodes=len(graph.nodes),
        stranded=tuple(sorted(set(graph.nodes) - reachable)),
    )
