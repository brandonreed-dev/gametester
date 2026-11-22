"""State graph: which screens exist, how often they are visited, and what leads to what.

Nodes are fingerprint clusters. Edges are observed transitions. This is the coverage substrate:
"we have seen 14 of 19 screens, and settings is reachable only from pause" is a statement this
structure can support.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .fingerprint import Fingerprint


@dataclass
class StateNode:
    id: int
    fingerprint: Fingerprint
    visits: int = 0
    first_seen_ms: float = 0.0
    last_seen_ms: float = 0.0
    transitions: dict[int, int] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "fingerprint": self.fingerprint.as_dict(),
            "visits": self.visits,
            "first_seen_ms": self.first_seen_ms,
            "last_seen_ms": self.last_seen_ms,
            "transitions": {str(k): v for k, v in self.transitions.items()},
        }

    @classmethod
    def from_dict(cls, data: dict) -> "StateNode":
        return cls(
            id=int(data["id"]),
            fingerprint=Fingerprint.from_dict(data["fingerprint"]),
            visits=int(data.get("visits", 0)),
            first_seen_ms=float(data.get("first_seen_ms", 0.0)),
            last_seen_ms=float(data.get("last_seen_ms", 0.0)),
            transitions={int(k): int(v) for k, v in data.get("transitions", {}).items()},
        )


class StateGraph:
    def __init__(self, threshold: float = 0.18, max_nodes: int = 500) -> None:
        self.threshold = threshold
        self.max_nodes = max_nodes
        self.nodes: dict[int, StateNode] = {}
        self.observations = 0
        self.transition_count = 0
        self.overflow_observations = 0
        self._next_id = 1
        self._last_node: int | None = None

    # -- observation -------------------------------------------------------------------

    def observe(self, fingerprint: Fingerprint, t_ms: float) -> tuple[int, bool]:
        """Returns (node id, is_new_node)."""
        node = self._nearest(fingerprint)
        is_new = node is None

        if is_new and len(self.nodes) < self.max_nodes:
            node = StateNode(id=self._next_id, fingerprint=fingerprint, first_seen_ms=t_ms, last_seen_ms=t_ms)
            self.nodes[node.id] = node
            self._next_id += 1
        elif is_new:
            # At capacity: attach to the closest node rather than growing without bound.
            node = self._nearest(fingerprint, limit=float("inf"))
            self.overflow_observations += 1
            is_new = False

        node.visits += 1
        node.last_seen_ms = t_ms
        node.fingerprint = Fingerprint(
            fingerprint.hash64,
            0.8 * node.fingerprint.histogram + 0.2 * fingerprint.histogram,
        )

        if self._last_node is not None and self._last_node != node.id:
            previous = self.nodes.get(self._last_node)
            if previous is not None:
                previous.transitions[node.id] = previous.transitions.get(node.id, 0) + 1
                self.transition_count += 1

        self._last_node = node.id
        self.observations += 1
        return node.id, is_new

    def new_session(self) -> None:
        """Forget the current screen so the next observation records no transition.

        A persisted graph outlives a session; the last screen of the previous run is not the
        predecessor of the first screen of the next one.
        """
        self._last_node = None

    def _nearest(self, fingerprint: Fingerprint, limit: float | None = None) -> StateNode | None:
        best: StateNode | None = None
        best_distance = self.threshold if limit is None else limit

        for node in self.nodes.values():
            distance = node.fingerprint.distance(fingerprint)
            if distance <= best_distance:
                best_distance = distance
                best = node

        return best

    # -- reporting ---------------------------------------------------------------------

    @property
    def node_count(self) -> int:
        return len(self.nodes)

    def most_visited(self, count: int = 5) -> list[StateNode]:
        return sorted(self.nodes.values(), key=lambda n: n.visits, reverse=True)[:count]

    def summary(self) -> dict:
        return {
            "nodes": self.node_count,
            "observations": self.observations,
            "transitions": self.transition_count,
            "overflow": self.overflow_observations,
            "top_nodes": [
                {"id": node.id, "visits": node.visits, "edges": len(node.transitions)}
                for node in self.most_visited()
            ],
        }

    # -- persistence -------------------------------------------------------------------

    def to_dict(self) -> dict:
        return {
            "threshold": self.threshold,
            "max_nodes": self.max_nodes,
            "next_id": self._next_id,
            "observations": self.observations,
            "transition_count": self.transition_count,
            "nodes": [node.as_dict() for node in self.nodes.values()],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "StateGraph":
        graph = cls(
            threshold=float(data.get("threshold", 0.18)),
            max_nodes=int(data.get("max_nodes", 500)),
        )
        graph._next_id = int(data.get("next_id", 1))
        graph.observations = int(data.get("observations", 0))
        graph.transition_count = int(data.get("transition_count", 0))
        for entry in data.get("nodes", []):
            node = StateNode.from_dict(entry)
            graph.nodes[node.id] = node
        return graph

    def save(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(self.to_dict(), indent=2), encoding="utf-8")
        return target

    @classmethod
    def load(cls, path: str | Path) -> "StateGraph":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


def empty_histogram() -> np.ndarray:
    return np.zeros(64, dtype=np.float32)
