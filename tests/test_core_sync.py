"""The C++ telemetry core is single-sourced; every shipped copy must be byte-identical."""
from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CANONICAL = ROOT / "packages" / "telemetry-core-cpp"
TARGETS = (
    "engines/unreal/GameTesterTelemetry/Source/GameTesterTelemetry/Private/Core",
    "engines/custom/core",
)
FILES = ("GameTesterCore.h", "GameTesterJson.cpp", "GameTesterProtocol.cpp")


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("name", FILES)
def test_copy_matches_canonical(name: str, target: str) -> None:
    source = CANONICAL / name
    destination = ROOT / target / name

    assert source.is_file(), f"canonical core file is missing: {source}"
    assert destination.is_file(), (
        f"copy is missing: {destination}; run scripts/sync_telemetry_core.py"
    )
    assert source.read_bytes() == destination.read_bytes(), (
        f"{destination} has drifted from the canonical core; "
        "run scripts/sync_telemetry_core.py"
    )


def test_canonical_core_is_complete() -> None:
    for name in FILES:
        assert (CANONICAL / name).is_file(), f"missing canonical file {name}"
