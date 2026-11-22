"""Numeric helpers shared by the check suites.

One definition of a percentile, so a conformance report and a run verdict cannot disagree about
what "p95" means.
"""
from __future__ import annotations


def percentile(values: list[float], q: float) -> float:
    """Linear-interpolated percentile (same definition as NumPy's default)."""
    if not values:
        return float("nan")
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (q / 100.0) * (len(ordered) - 1)
    low = int(rank)
    high = min(len(ordered) - 1, low + 1)
    weight = rank - low
    return ordered[low] * (1 - weight) + ordered[high] * weight
