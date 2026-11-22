"""Coverage-driven exploration (FR-9.1 → FR-6.1).

Coverage tells you what is left; this chooses where to go next. The policy is frontier-based:

1. **unvisited / frontier** — the nearest edge whose destination has not been visited this run;
2. **deepen** — when everything reachable has been seen, revisit the least-visited node, which
   surfaces transitions the run has not exercised;
3. **exhausted** — nothing reachable is left; known-but-stranded nodes are reported, not chased,
   because there is no path to walk.

Ties break on node id and then on the shorter path, so the same graph always yields the same plan.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..perception.state_graph import StateGraph


@dataclass(frozen=True)
class ExplorationTarget:
    kind: str  # unvisited | frontier | deepen | exhausted
    node_id: int | None
    edge: tuple[int, int] | None
    path: tuple[int, ...]  # nodes to walk from the current one to the edge's source
    score: float
    reason: str

    @property
    def exhausted(self) -> bool:
        return self.kind == "exhausted"

    def as_dict(self) -> dict:
        return {
            "kind": self.kind,
            "node": self.node_id,
            "edge": list(self.edge) if self.edge else None,
            "path": list(self.path),
            "score": round(self.score, 4),
            "reason": self.reason,
        }


def _adjacency(graph: StateGraph) -> dict[int, list[int]]:
    return {
        node_id: sorted(node.transitions) for node_id, node in graph.nodes.items()
    }


def _bfs(adjacency: dict[int, list[int]], start: int) -> tuple[dict[int, int], dict[int, int | None]]:
    distance = {start: 0}
    parent: dict[int, int | None] = {start: None}
    frontier = [start]
    while frontier:
        nxt: list[int] = []
        for node in frontier:
            for target in adjacency.get(node, ()):
                if target in distance:
                    continue
                distance[target] = distance[node] + 1
                parent[target] = node
                nxt.append(target)
        frontier = nxt
    return distance, parent


def _path(parent: dict[int, int | None], node: int) -> tuple[int, ...]:
    path = [node]
    while parent.get(path[-1]) is not None:
        path.append(parent[path[-1]])
    return tuple(reversed(path))


class ExplorationPlanner:
    def __init__(self, *, novelty_weight: float = 0.5) -> None:
        self.novelty_weight = float(novelty_weight)

    def choose(
        self,
        graph: StateGraph,
        current: int,
        visited: set[int] | frozenset[int] = frozenset(),
    ) -> ExplorationTarget:
        if current not in graph.nodes:
            return ExplorationTarget(
                "exhausted", None, None, (), 0.0, f"current node {current} is not in the graph"
            )

        adjacency = _adjacency(graph)
        distance, parent = _bfs(adjacency, current)
        visited = set(visited)

        candidates: list[tuple[float, int, int, int]] = []
        for source, targets in adjacency.items():
            if source not in distance:
                continue
            for target in targets:
                if target in visited or target not in graph.nodes:
                    continue
                visits = graph.nodes[target].visits
                score = 1.0 / (1.0 + distance[source]) + self.novelty_weight / (1.0 + visits)
                candidates.append((score, distance[source], source, target))

        if candidates:
            candidates.sort(key=lambda item: (-item[0], item[1], item[2], item[3]))
            score, source_distance, source, target = candidates[0]
            kind = "unvisited" if source_distance == 0 else "frontier"
            return ExplorationTarget(
                kind=kind,
                node_id=target,
                edge=(source, target),
                path=_path(parent, source),
                score=score,
                reason=(
                    f"node {target} has not been visited this run "
                    f"({source_distance} edge(s) away)"
                ),
            )

        reachable = [node for node in distance if node != current]
        if reachable:
            node = min(reachable, key=lambda item: (graph.nodes[item].visits, distance[item], item))
            return ExplorationTarget(
                kind="deepen",
                node_id=node,
                edge=None,
                path=_path(parent, node),
                score=self.novelty_weight / (1.0 + graph.nodes[node].visits),
                reason=(
                    f"every reachable node has been visited; node {node} has the fewest visits "
                    f"({graph.nodes[node].visits})"
                ),
            )

        stranded = sorted(set(graph.nodes) - set(distance))
        detail = (
            f"; {len(stranded)} known node(s) are stranded: {', '.join(map(str, stranded))}"
            if stranded
            else ""
        )
        return ExplorationTarget(
            "exhausted", None, None, (), 0.0, f"nothing reachable from node {current}{detail}"
        )
