"""Per-model launch flags: data, not special cases (ADR-039)."""
from __future__ import annotations

from pathlib import Path

import pytest

from testerd.runtime.launch import LaunchArgsError, load_launch_args
from testerd.runtime.llama_cpp import LlamaCppConfig, LlamaCppRuntime


class FakeProcess:
    def __init__(self) -> None:
        self.exit_code = None

    def poll(self):
        return self.exit_code

    def terminate(self):
        self.exit_code = 0

    def kill(self):
        self.exit_code = -9

    def wait(self, timeout=None):
        return self.exit_code


def test_the_repository_recipe_covers_the_models_that_need_it():
    args = load_launch_args()

    assert "--override-kv" in args["Julia-1-Q8_0"]
    assert args["LFM3-1.7B-Q8_0"] == ("--reasoning-budget", "0")
    assert args["granite-4.2-3b-Q4_K_M"] == ("--reasoning-budget", "0")


def test_a_missing_file_means_no_flags(tmp_path):
    assert load_launch_args(tmp_path / "nope.yaml") == {}


def test_the_parser_names_the_alias_it_rejects(tmp_path):
    cases = [
        ("- just\n- a list\n", "mapping"),
        ("Julia:\n  - ok\n  1: nope\n", "invalid YAML"),
        ("Julia:\n  - ok\nbad: not-a-list\n", "bad"),
    ]
    for text, message in cases:
        path = tmp_path / "launch.yaml"
        path.write_text(text, encoding="utf-8")
        with pytest.raises(LaunchArgsError, match=message):
            load_launch_args(path)


def test_flags_are_applied_to_one_alias_only(tmp_path):
    base = tmp_path / "base.gguf"
    base.touch()
    config = LlamaCppConfig(
        extra_args=("--threads", "8"),
        per_model_args={"thinking": ("--reasoning-budget", "0")},
    )

    with_flag = config.command(base, alias="thinking")
    without = config.command(base, alias="plain")
    unaliased = config.command(base)

    assert with_flag[-2:] == ["--reasoning-budget", "0"]
    assert with_flag.index("--threads") < with_flag.index("--reasoning-budget")
    assert "--reasoning-budget" not in without
    assert "--reasoning-budget" not in unaliased


def test_the_runtime_launches_with_the_alias_flags(tmp_path):
    base = tmp_path / "b.gguf"
    base.touch()
    launched: list[list[str]] = []
    runtime = LlamaCppRuntime(
        LlamaCppConfig(per_model_args={"vision": ("--flag-for-vision",)}),
        lambda alias: (base, None, None),
        launcher=lambda args: launched.append(args) or FakeProcess(),
        opener=lambda url, timeout=None: (_ for _ in ()).throw(AssertionError("no probes here")),
    )

    runtime.start("vision")

    assert launched and launched[0][-1] == "--flag-for-vision"
    runtime.stop()
