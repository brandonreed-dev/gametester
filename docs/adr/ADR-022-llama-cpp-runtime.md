# ADR-022 — One process per slot, and a dead process outranks a 200

**Status:** Accepted · 2026-11-19

## Context

ADR-021 defines the swap transaction and deliberately knows nothing about processes. FR-12.7 asks for
the same contract across runtimes (`ollama`, `llama_cpp`, `onnx`, `openai_compat`, `manual`). The
first one to build is `llama_cpp`, because the box has 19 servable bundles and no Ollama.

## Decision

**1. The adapter owns exactly one process.** `LlamaCppRuntime.start(bundle)` resolves the bundle to
paths, builds the command (`--model`, `--mmproj`, `--model-draft`, `--host`, `--port`, `--ctx-size`,
`--n-gpu-layers`, `--no-webui`) and spawns `llama-server`, returning as soon as the process exists.
Load time is not hidden inside `start()` — it is the `warmup` phase ADR-021 measures.

**2. The health gate is `/health`, not the port.** llama-server answers `{"status":"ok"}` when ready
and 503 while loading, so a process that is up but not serving is correctly "not healthy yet".

**3. Identity comes from `/props`.** `model_alias`, else `model_path` without the extension. The slot
compares it with the requested bundle (ADR-021 §7), which is what catches a server that kept the old
model after a failed load.

**4. Exit outranks health.** `failure()` is polled *before* `healthy()` in the warm loop. Once our
process has exited, a 200 on that port is not ours — it is a leftover from an earlier start or another
model entirely — and trusting it would mark a dead swap as successful. The cost of the ordering is
zero and the failure is immediate: a crash rolls back in one poll with `llama-server exited with code
2`, instead of waiting out a 30 s timeout and then reporting "never became healthy".

**5. Both side effects are injectable.** The process launcher and the HTTP opener are constructor
parameters. Tests drive a `FakeProcess` and a route table; production drives `subprocess` and
`urllib`. No binary and no 4 GB download are needed to test the adapter's logic.

**6. Loopback probes bypass the proxy unconditionally.** `urllib` honours `HTTP_PROXY` even for
`127.0.0.1`; this is the third place the harness has had to say so, so it now has a test that sets
`HTTP_PROXY` to a dead port and still reads `/health` from a local server.

**7. An incomplete bundle never spawns.** `locator_from_bundles` raises `BundleNotServable` with the
bundle's kind and reason, so an `incomplete_bundle` from discovery becomes a clear error instead of a
server that fails to load a missing projector.

**8. `--no-webui` is the default.** The harness is headless; serving a chat UI is wasted memory.

## Evidence

```
$ testerd runtime-plan --models ~/.lofiaistudio/models/text
19 servable bundle(s) · llama-server would listen on http://127.0.0.1:8080
  gemma-4-E2B-it-qat-UD-Q4_K_XL
    llama-server --model …\gemma-4-E2B-it-qat-UD-Q4_K_XL.gguf --host 127.0.0.1 --port 8080
                  --ctx-size 8192 --n-gpu-layers -1 --no-webui
                  --model-draft …\mtp-gemma-4-E2B-it-Q4_0.gguf
```

The 19 commands come from the same 26-file scan that produced the bundles (ADR-017), so the pairing
guards apply: a draft head is attached only where the token-boundary match was unambiguous.

## Consequences

Positive: the adapter is fully tested without the binary; a crash is diagnosed with its exit code;
the command for any bundle is inspectable before anything is spawned.

**Measured on 2026-11-19** (llama-server b12556, CUDA 13.5 build, RTX 4070 Laptop 8 GB, page cache warm):
```
$ testerd sim-swap --live --models … --bootstrap Qwen2.5-0.5B-Instruct-IQ2_M \
                     --target Qwen3.5-2B-UD-Q4_K_XL
  swapped     Qwen2.5-0.5B-Instruct-IQ2_M        0.62s  gen 1  identity=Qwen2.5-0.5B-Instruct-IQ2_M
  swapped     Qwen3.5-2B-UD-Q4_K_XL              1.61s  gen 2  identity=Qwen3.5-2B-UD-Q4_K_XL
  swapped     Qwen2.5-0.5B-Instruct-IQ2_M        0.91s  gen 3  identity=Qwen2.5-0.5B-Instruct-IQ2_M
  SM-7: pass · worst swap 1.61s of the 5 s budget
```

The two phases behave as designed: `load` is 0.00–0.02 s (the process spawns and returns) and the wait
is `warmup`, which is where the model actually loads. Quiesce of the previous server costs 0.03–0.19 s.

**The production pairs, measured with `--repeat 3`** (text planner ↔ vision/OCR model):

```
Qwen2.5-0.5B ↔ Qwen3.8-4B + 4 B projector   swaps 6.42 / 4.73 / 4.05 s · cold load 0.62 s
Qwen2.5-0.5B ↔ MiniCPM-OCR-1.0              swaps 5.28 / 1.98 / 1.83 s · cold load 0.58 s
```

The **first** swap to each model is over budget (6.42 s and 5.28 s); steady-state swaps are 4.05–4.73 s
and 1.83–1.98 s respectively. That is page cache, not the transaction: re-running the OCR pair after the
file was cached gave **0.69 / 1.30 / 1.94 s** and passed. SM-7 is therefore a budget for *steady-state*
swaps; a cold first load is a different event and `sim-swap --live` prints both lines rather than blending
them.

**A 9 B bundle fails even at steady state — and says so:**

```
  swapped     Qwen3.8-9B-Q4_K_M                 17.47s  gen 2  [quiesce=0.06s load=0.02s warmup=17.39s]
  SM-7: fail · worst swap 17.47s of the 5 s budget
```

17.4 s for ~4.5 GB is ≈260 MB/s: disk-bound, not CPU-bound. Page cache warmth decides whether a 9 B
swap meets 5 s, so SM-7 is a **per-role, per-bundle** budget here — a planner-tier model can afford
17 s, a reflex-tier one cannot, and the slot resolver should treat the measured swap time as a
constraint rather than assuming one number for every bundle.

## Consequences

Positive: a failed promotion cannot take the slot down; the timeline explains where the seconds went;
the human-mode rule is enforced where the swap happens rather than trusted to every caller; and SM-7 is
now a measurement, not a claim, for small bundles.

Negative: **SM-7 is measured on small bundles only.** 0.5 B and 2 B load in under 2 s here; the 9 B
measured 17.5 s, so the swap budget is per-bundle, not universal, and SM-7 holds only for the roles
whose bundles fit it. The port is fixed per config, so two slots need two configs; and `stop()` signals
the server process alone — fine for llama-server, insufficient for a runtime that forks workers.

## Alternatives rejected

| Option | Why not |
|---|---|
| Shell out per inference request | no lifecycle, no health gate, seconds per decision |
| Block `start()` until healthy | hides load time inside a call the swap is measuring |
| Trust the port being open | llama.cpp listens before it can serve |
| Trust health after exit | a stale server on the same port would pass |
| Put process code inside `Slot` | untestable without the binary, and every runtime would re-implement it |

## Verification

* `tests/test_llama_runtime.py` (21): command shape, projector/draft/threads/extra args, start-twice
  refusal, locator errors, health 200/loading/503/unreachable, identity alias vs path vs 404, exit
  codes, terminate-then-kill, proxy bypass on a live loopback server, a crashed bundle rolling back
  without the timeout, and `runtime-plan` exit codes.
* `testerd runtime-plan` over the real folder: 19 servable bundles, one command each.
* `testerd sim-swap --live`: 0.62 / 1.61 / 0.91 s on real hardware, `SM-7: pass`; 17.47 s for a
  9 B bundle, `SM-7: fail` — reported, not hidden.
