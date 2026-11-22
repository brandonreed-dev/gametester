"""Validate an SDK's wire output against the host protocol schema.

Usage (from the repository root):
    # Unity
    dotnet run --project engines/unity/validation -- --emit build/samples
    .venv/Scripts/python engines/unity/validation/check_schema.py

    # Unreal
    engines/unreal/validation/build.bat --emit build/unreal_samples
    .venv/Scripts/python engines/unity/validation/check_schema.py build/unreal_samples

The optional argument is the directory holding one JSON file per message type.
"""
from __future__ import annotations

import glob
import json
import os
import sys

try:
    from jsonschema import Draft202012Validator
except ImportError:  # pragma: no cover - guidance beats a traceback
    print("error: jsonschema is required: pip install jsonschema", file=sys.stderr)
    raise SystemExit(2)

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
SCHEMA = os.path.join(ROOT, "packages", "telemetry-protocol", "schema", "v1.json")
SAMPLES = os.path.join(ROOT, "build", "samples")


def main() -> int:
    if not os.path.exists(SCHEMA):
        print(f"error: schema not found at {SCHEMA}", file=sys.stderr)
        return 2

    samples_dir = sys.argv[1] if len(sys.argv) > 1 else SAMPLES
    paths = sorted(glob.glob(os.path.join(samples_dir, "*.json")))
    if not paths:
        print(f"error: no samples in {samples_dir}. Run the --emit step first.", file=sys.stderr)
        return 2

    validator = Draft202012Validator(json.load(open(SCHEMA, encoding="utf-8")))
    failures = 0

    for path in paths:
        payload = json.load(open(path, encoding="utf-8"))
        errors = sorted(validator.iter_errors(payload), key=lambda e: list(e.path))
        if errors:
            failures += 1
            print(f"FAIL {os.path.basename(path)}")
            for error in errors[:3]:
                print(f"    {list(error.path)}: {error.message}")
        else:
            print(f"PASS {os.path.basename(path):<20} type={payload.get('type')}")

    print()
    print("ALL PASS" if failures == 0 else f"{failures} FAILED")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
