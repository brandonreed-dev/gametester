# ADR-018 — Discovery reads headers and refuses to guess pairings

**Status:** Accepted · 2026-11-19

## Context

§9.2 describes a flat folder of 26 GGUF files and 69 GB, including `mmproj-*` projectors, `mtp-*`
draft heads, two generators and an orphan projector the registry notes already flagged
(`mmproj-Qwythos-9B-v2-BF16.gguf`). "Which files are models, which belong together, and which are
not testers at all" has to be answered in seconds and without loading weights.

Filename heuristics alone are not enough: `mmproj-Qwythos-9B-v2-BF16` extends a base named
`Qwythos-9B-v2-Q4_K_M`, where neither stem is a prefix of the other. And a wrong pairing is worse
than a reported gap — attaching a 4B projector to a 2B model produces confident nonsense.

## Decision

**1. Read the GGUF header, never the weights.** Magic, version, tensor count and the metadata table
(architecture, context length, block/embedding size, file type, parameter count, vision keys). Strings
and arrays are bounds-checked so a corrupt file reads as unreadable, not as an allocation.

**2. Identity is the hash of the first 4 KiB plus the file size** — deterministic, cheap, and
sufficient to tell two bundles apart.

**3. Roles are explicit:** `mmproj-` projector, `mtp-` draft, `*image*|*TI2V*|*video*` generator,
everything else a base. A generator is listed as `unusable_generator`, never as a model.

**4. Pairing uses the longest token-boundary common prefix**, with two guards:
* if the tokens after the shared prefix are both size-like and differ (`2b` vs `4b`), the files are
  different models — no pair;
* if two bases tie for the same prefix, the result is `ambiguous base (X or Y)`.

An unpaired projector or draft becomes an `incomplete_bundle` with the reason, which is exactly the
state the registry notes predicted.

**5. The registry file is validated, not interpreted.** `models/registry.yaml` supplies providers,
pairing prefixes and slot definitions; discovery policy lives in code so a bad pairing can be tested.

## The scan on the real folder

```
22 bundle(s), 19 usable
  base               LFM3-Omni-2B-Q4_K_M        (lfm3, ctx 128000, +projector)
  base               gemma-4-E2B-it-qat-…        (gemma4, ctx 131072, +draft)
  base               Qwen2.5-0.5B-Instruct-IQ2_M (qwen2, ctx 32768, IQ2_M)
  base               Qwen3.5-4b                 (qwen35, ctx 262144, Q4_K_M, vision)
  incomplete_bundle  mmproj-Qwythos-9B-v2-BF16   — no matching base
  unusable_generator qwen-image-2.1-Q4_K_M
  unusable_generator Wan2.2-TI2V-5B-Q4_K_M
```

68.3 GB of the 69 GB the registry notes recorded, one projector and two draft heads attached, the
documented orphan reproduced, and both generators excluded.

Real data corrected the quantisation table: `general.file_type` **29** is IQ2_M, not unknown — the
file is literally named `IQ2_M`. The enum now covers the full llama.cpp range (19–38).

## A projector can be named at either end — and belongs to one size

Adding `Qwen3.5-4B.BF16-mmproj.gguf` broke an assumption: role detection only knew the `mmproj-`
prefix, so the file was classified as a **base** (a 21st "usable" bundle that cannot load). The role
token may lead or trail; `_role` now checks tokens on both ends, and `_rest` strips the token wherever
it sits before pairing.

The pairing itself stays one projector → one base, and hardware settled why:

```
Qwen3.8-4B-Q4_K_M + this mmproj   → loaded multimodal, probed 66.7% (mean 29.4 px), benched 77.8% hit
qwen3_8_9B       + this mmproj   → mismatch between text model (n_embd = 4096) and mmproj (n_embd = 2560)
                                   hint: you may be using wrong mmproj
qwen3_8_9B       + mmproj-Qwen3.5-9B-BF16 → loaded multimodal, benched 55.6% hit
```

A projector is bound to its model's hidden size, so "works with all the Qwen models" holds inside a
size class, not across sizes. Auto-pairing must therefore not attach one projector to a family — it
would produce a bundle that loads for one base and fails for the next. `runtime-plan --mmproj PATH`
and `sim-swap --live --mmproj PATH` exist for the caller who knows better, and the server's own log
(`--log-file`, now a config option) carries the mismatch reason instead of an unexplained exit code.

The auto-paired base is itself broken in this llama.cpp build:
`Qwen3.5-4b.gguf` fails with `key qwen35.rope.dimension_sections has wrong array length; expected 4,
got 3` — a converter mismatch, so the bundle with the projector attached is unloadable until the file
is re-converted or the runtime supports it. The 3.5-family 9 B (`Qwen3.5-9b.gguf`) has the same
mismatch; the 3.8-family files load.

Separators are not consistent either: `mmproj-Ornith-1.5-9B-BF16` names a base called
`Ornith1.5-9B-BF16`, so the first pass found no match and reported an orphan. `_match_base` now
compares stems with separators removed before giving up, which pairs the file without loosening the
prefix rules (the size guard still applies to every prefix match). A second variant then arrived:
`mmproj-MiniCPM-V4.7-1B-f16-4x` names `MiniCPM-V-4_7-1B-Q4_K_M` — separators differ in *placement*,
not just presence. A last-resort pass compares separator-free stems with a 12-character minimum shared
prefix and refuses a shared prefix that continues into a different size token.

## Big-endian GGUF exists

`Granite-Vision-3.3-2B-BE-Q4_K_M.gguf` failed the header reader with "string length … is implausible".
The bytes decode as **big-endian** GGUF: the version field reads `0x03000000` little-endian and `3`
big-endian. The reader now detects endianness from the version field and parses both layouts, and
`GgufInfo.big_endian` is reported so the scan and `runtime-plan` can say so.

The runtime matters here: llama.cpp **refuses** a big-endian file — `this GGUF file version 50331648
is extremely large, is there a mismatch between the host and model endianness` — so discovery reading
it is not the same as the bundle being servable. `runtime-plan` prints the warning next to the command
rather than letting a plan look ready. Re-converting the file on a little-endian host is the fix.

## Consequences

Positive: discovery is one command, the numbers match the hand-written notes, and an incomplete
bundle is a named finding rather than a silent skip.

Negative: name-based pairing will still be wrong for adversarial names, and it fails *closed*
(reported as incomplete) rather than open; headers are sampled (first 4 KiB, 256 keys), which
identifies a model but is not a full metadata dump; files with no `general.file_type` report
`None` rather than parsing the quantisation out of the filename.

## Alternatives rejected

| Option | Why not |
|---|---|
| Load each model with llama.cpp to identify it | minutes per file and gigabytes of RAM for a listing |
| Pair by filename prefix only | fails the documented Qwythos case |
| Hash whole files for identity | 69 GB read per scan |
| Treat unknown `.gguf` as a model | generators would enter the bench |
| Parse the full metadata table | unnecessary for identification, and slower on huge tokeniser arrays |

## Verification

* `tests/test_registry.py` (23): synthetic GGUF writer and header parsing (metadata, vision, arrays,
  bad magic, truncation, hash stability, quantisation enum), registry validation, pairing across
  quant suffixes, size-mismatch refusal, orphan projector and draft, generator exclusion, unreadable
  bases, summary counts, and the CLI's three exit codes.
* `testerd models scan <dir>` on the real 69 GB folder: 22 bundles, 19 usable, 68.3 GB accounted.
