"""Keep the C++ telemetry core single-sourced and byte-identical across copies.

Canonical:  packages/telemetry-core-cpp/
Copies:     engines/unreal/.../Private/Core/   (self-contained UE plugin)
            engines/custom/core/              (self-contained custom SDK)

Both shipped copies must be self-contained so users can drop them into a project, but they must
never drift. This script is the only writer; `--check` is enforced by tests/test_core_sync.py.

Usage:
    python scripts/sync_telemetry_core.py
    python scripts/sync_telemetry_core.py --check
"""
from __future__ import annotations

import argparse
import filecmp
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CANONICAL = ROOT / "packages" / "telemetry-core-cpp"
TARGETS = (
    ROOT / "engines" / "unreal" / "GameTesterTelemetry" / "Source" / "GameTesterTelemetry" / "Private" / "Core",
    ROOT / "engines" / "custom" / "core",
)
FILES = (
    "GameTesterCore.h",
    "GameTesterJson.cpp",
    "GameTesterProtocol.cpp",
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail if any copy differs")
    args = parser.parse_args()

    missing = [name for name in FILES if not (CANONICAL / name).is_file()]
    if missing:
        print(f"error: canonical core is incomplete: {missing}", file=sys.stderr)
        return 2

    drift: list[str] = []
    for target in TARGETS:
        if not args.check:
            target.mkdir(parents=True, exist_ok=True)

        for name in FILES:
            source = CANONICAL / name
            destination = target / name
            identical = destination.is_file() and filecmp.cmp(source, destination, shallow=False)

            if args.check:
                if not identical:
                    drift.append(str(destination.relative_to(ROOT)))
                continue

            if not identical:
                shutil.copy2(source, destination)
                print(f"updated {destination.relative_to(ROOT)}")

    if args.check:
        if drift:
            print("telemetry core drift detected:", file=sys.stderr)
            for path in drift:
                print(f"  {path}", file=sys.stderr)
            print("run: python scripts/sync_telemetry_core.py", file=sys.stderr)
            return 1
        print("telemetry core copies are in sync")
        return 0

    print("telemetry core synced")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
