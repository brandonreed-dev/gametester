"""Synthetic coverage scenario: a map learned last session, a walk this session.

The seeded graph represents what previous runs discovered: screens 1–8 chained, 8 looping back to 1,
and screen 9 seen once from a session that started there — so it exists, nothing links to it, and it
can never be reached from the main loop. This run walks the loop and back, which discovers new
back-edges and leaves screen 9 as an orphan, stranded and a dead end.

Node ids follow the seeding order: screen 9 becomes node 1, screen *n* becomes node *n + 1*.
"""
from __future__ import annotations

import numpy as np

from ..perception.fingerprint import HIST_TOTAL, Fingerprint
from ..perception.state_graph import StateGraph
from .tracker import CoverageTracker

SCREENS = 9
_MASK = (1 << 64) - 1

EXPECTED = {
    "known_nodes": 9,
    "visited_nodes": 8,
    "new_nodes": 0,
    "orphan_nodes": (1,),
    "stranded_nodes": (1,),
    "dead_ends": (1,),
    "possible_edges": 56,
    "exercised_edges": 12,
    "new_edges": 5,
    "known_edges": 13,
}


def screen_fingerprint(screen: int) -> Fingerprint:
    """One-hot histograms make screens orthogonal; the histogram alone separates them."""
    histogram = np.zeros(HIST_TOTAL, dtype=np.float32)
    histogram[screen % HIST_TOTAL] = 1.0
    return Fingerprint(hash64=(0x9E3779B97F4A7C15 * (screen + 1)) & _MASK, histogram=histogram)


def seed_graph() -> StateGraph:
    graph = StateGraph()
    graph.observe(screen_fingerprint(9), 0.0)  # session A started at screen 9 and was killed
    graph.new_session()  # the graph persists, the current screen does not
    for index, screen in enumerate(range(1, 9)):
        graph.observe(screen_fingerprint(screen), 1_000.0 + index * 1_000.0)
    graph.observe(screen_fingerprint(1), 9_000.0)  # 8 -> 1
    graph.new_session()
    return graph


def run_walk() -> CoverageTracker:
    tracker = CoverageTracker(seed_graph())
    walk = [1, 2, 3, 4, 5, 6, 7, 8, 7, 6, 5, 4, 3]
    for index, screen in enumerate(walk):
        tracker.observe(screen_fingerprint(screen), index * 1_000.0)
    return tracker


def run_scenario():
    return run_walk().report()


def matches_expected(report) -> bool:
    return all(getattr(report, key) == value for key, value in EXPECTED.items())
