"""The coverage report (FR-9.1): one run measured against the known map."""
from __future__ import annotations

from dataclasses import dataclass


def _percent(value: float) -> str:
    return f"{value * 100:.1f}%"


@dataclass(frozen=True)
class CoverageReport:
    known_nodes: int
    visited_nodes: int
    new_nodes: int
    node_coverage: float
    possible_edges: int
    exercised_edges: int
    transition_coverage: float
    new_edges: int
    known_edges: int
    orphan_nodes: tuple[int, ...]
    stranded_nodes: tuple[int, ...]
    dead_ends: tuple[int, ...]
    top_visited: tuple[dict, ...]
    observations: int
    duration_ms: float

    def as_dict(self) -> dict:
        return {
            "nodes": {
                "visited": self.visited_nodes,
                "known": self.known_nodes,
                "new": self.new_nodes,
                "coverage": round(self.node_coverage, 4),
            },
            "transitions": {
                "exercised": self.exercised_edges,
                "possible": self.possible_edges,
                "coverage": round(self.transition_coverage, 4),
                "new": self.new_edges,
                "known": self.known_edges,
            },
            "run": {
                "observations": self.observations,
                "duration_ms": round(self.duration_ms, 1),
            },
            "orphan_nodes": list(self.orphan_nodes),
            "stranded_nodes": list(self.stranded_nodes),
            "dead_ends": list(self.dead_ends),
            "top_visited": [dict(entry) for entry in self.top_visited],
        }

    def render(self) -> str:
        lines = [
            f"coverage  {self.visited_nodes}/{self.known_nodes} nodes "
            f"({_percent(self.node_coverage)}), {self.new_nodes} new",
            f"edges     {self.exercised_edges}/{self.possible_edges} possible "
            f"({_percent(self.transition_coverage)}), {self.new_edges} new, "
            f"{self.known_edges} known",
            f"run       {self.observations} observations over {self.duration_ms / 1000:.1f}s",
        ]
        if self.orphan_nodes:
            lines.append(f"orphans   {', '.join(map(str, self.orphan_nodes))}")
        if self.stranded_nodes:
            lines.append(f"stranded  {', '.join(map(str, self.stranded_nodes))}")
        if self.dead_ends:
            lines.append(f"dead ends {', '.join(map(str, self.dead_ends))}")
        if self.top_visited:
            top = ", ".join(f"#{entry['id']} {entry['visits']}x" for entry in self.top_visited)
            lines.append(f"top       {top}")
        return "\n".join(lines)
