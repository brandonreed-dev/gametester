# ADR-039 — Per-model launch flags belong in data, not in a special case

**Status:** Accepted · 2026-11-20

## Context

Two measured models are unusable without a server flag:

* `Julia-1-Q8_0` refuses to load — `metaspace prepend_scheme 'always' is not supported for BPE vocab` —
  unless `--override-kv tokenizer.ggml.metaspace.prepend_scheme=str:never` is passed;
* `LFM3-1.7B-Q8_0` answers nothing at 192 tokens because it spends them thinking, and scores 4/4 only
  with `--reasoning-budget 0`.

The runtime had one global `extra_args` tuple. Putting either flag there would apply it to every bundle:
disabling reasoning for models that need it, or overriding tokenizer metadata for models that do not.

## Decision

**1. Flags are keyed by alias.** `LlamaCppConfig.per_model_args: Mapping[str, tuple[str, ...]]` is
appended in `command(..., alias=...)`, after global `extra_args`, and only for the bundle being launched.
`start()` passes the alias, so a swap cannot inherit the previous model's flags.

**2. The recipe is a file.** `models/launch.yaml` holds the two entries; `runtime/launch.py` loads it,
validates that every alias is a non-empty string and every value a list of strings, and names the alias
when it is not. A missing file means no flags, so the runtime works in a fresh checkout.

**3. Only measured models get entries.** Each line in the file corresponds to a model whose measurement
required it; this is not a place to tune sampling per model.

## Evidence

```
Julia-1-Q8_0:
  - --override-kv
  - tokenizer.ggml.metaspace.prepend_scheme=str:never
LFM3-1.7B-Q8_0:
  - --reasoning-budget
  - "0"
```

`tests/test_launch.py` (5): the repository recipe contains both entries; a missing file yields no flags;
the parser rejects a non-mapping, an integer alias, a non-list and a non-string flag with the message
naming the problem; flags reach only the matching alias and land after global args; and a real
`LlamaCppRuntime.start("vision")` launches with `--flag-for-vision` at the end of its command.

## Consequences

Positive: the two measured winners can be launched by the runtime as measured, and a third model that
needs a flag is a YAML edit rather than a code branch. Nothing leaks between bundles.

Negative: the flags are llama.cpp-specific strings with no validation — a typo produces a failed load
that only the server log explains. The file is keyed by alias, not by file hash, so renaming a bundle
loses its recipe silently. And the `models/launch.yaml` recipe is not yet consumed by the live bench
launcher in `out/`, which still passes its own overrides; wiring that path is follow-up work.
