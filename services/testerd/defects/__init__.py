"""Defect detection: crashes, softlocks, regressions and visual faults (FR-9.4 .. FR-9.9).

A defect is a claim with a signature and a witness. The signature makes de-duplication and cross-run
identity possible; the witness (log excerpt, frozen state window, frame percentiles, flagged frame)
is what a person needs to believe it without re-running the test.

Detection is deliberately separated from the *run*: the detector consumes an immutable
`RunEvidence` snapshot, so a recorded run can be re-analysed with new thresholds, and every rule has
a fixture that fails if it stops firing.
"""
from __future__ import annotations

from .models import CLASSES, Defect, DefectReport
from .signatures import CrashEvent, LogcatScanner

__all__ = [
    "CLASSES",
    "BugDetector",
    "CrashEvent",
    "Defect",
    "DefectReport",
    "LogcatScanner",
    "RunEvidence",
]
