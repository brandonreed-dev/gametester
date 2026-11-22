"""Per-model llama-server flags as data (ADR-039).

Two measured winners need a flag to be usable at all: `Julia-1-Q8_0` refuses to load without a
vocabulary override, and `LFM3-1.7B` answers nothing until its reasoning budget is disabled. Keeping the
flags in YAML rather than in code means the measurement and the launch recipe travel together, and a
bundle that needs no flags is not special-cased.
"""
from __future__ import annotations

from pathlib import Path

import yaml

DEFAULT_PATH = Path(__file__).resolve().parents[3] / "models" / "launch.yaml"


class LaunchArgsError(ValueError):
    """The launch-arguments file is malformed; the message names the alias."""


def load_launch_args(path: str | Path | None = None) -> dict[str, tuple[str, ...]]:
    target = Path(path) if path is not None else DEFAULT_PATH
    if not target.is_file():
        return {}
    try:
        data = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise LaunchArgsError(f"{target}: invalid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise LaunchArgsError(f"{target}: expected a mapping of alias to a list of flags")
    result: dict[str, tuple[str, ...]] = {}
    for alias, flags in data.items():
        if not isinstance(alias, str) or not alias.strip():
            raise LaunchArgsError(f"{target}: alias {alias!r} is not a non-empty string")
        if not isinstance(flags, list) or not all(isinstance(flag, str) for flag in flags):
            raise LaunchArgsError(f"{target}: {alias}: expected a list of strings")
        result[alias] = tuple(flags)
    return result
