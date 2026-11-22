# ADR-015 — The adapter speaks the protocol models already speak

**Status:** Accepted · 2026-11-19

## Context

The semantic tier needs a `ground(frame, intent, repair)` that talks to a local vision model. Three
constraints shaped the choice:

* **No new runtime dependency.** The harness installs grpcio, protobuf, numpy, pillow and pyyaml; a
  model SDK would add a second HTTP stack and its own retry policy.
* **The prompt belongs to the contract.** A family contract must be able to change wording without a
  code change, and its template contains a JSON example full of braces.
* **Two kinds of failure must not be confused.** "The server did not answer" is terminal for this
  tick; "the server answered with prose instead of JSON" is exactly what the contract's one repair
  retry is for.

Two defects surfaced while building it, both worth recording:

* `urllib` honoured `HTTP_PROXY` even for `127.0.0.1`, so the first end-to-end test failed with
  `WinError 10054` — a proxy connection error wearing a model error's clothes. It is the same trap
  the gRPC channel hit in P0.
* My first version let `ModelOutputError` escape the tier's parse/repair path: non-JSON text became a
  terminal `model_error`, so the repair retry never ran. The tier now treats *any* malformed model
  output as repairable.

## Decision

**1. OpenAI-compatible `/v1/chat/completions` over `urllib`.** llama.cpp's server, Ollama and vLLM all
speak it; nothing else is installed. `ChatConfig(url, model, api_key, timeout_s, max_tokens,
temperature)` with `temperature=0`.

**2. The frame goes as a PNG data URL**, downscaled so its longest edge is at most
`input.max_edge_px` from the contract (1280 by default). PNG, not JPEG: UI text is the signal.

**3. Prompt composition is literal substitution**, `{goal}`, `{intent}`, `{labels}` — not
`str.format`, which would choke on the template's `{"action": ...}` example.

**4. JSON extraction tolerates fences and prose** and balances braces while respecting strings, so
`Here you go: {"a": {"b": 1}, "note": "a } inside"}` parses. Anything else raises.

**5. Typed errors with a policy.** `ModelTransportError` (unreachable, timeout, HTTP error) is
terminal for the attempt; `ModelOutputError` (no JSON object) is a parse failure and spends the
repair retry. The tier catches both — no model exception reaches the worker loop.

**6. Proxies are bypassed unconditionally.** The adapter talks to a local endpoint; a system proxy
must never intercept it.

**7. A stub server ships with the harness** (`cognition/stub_server.py`) so the whole path — prompt,
image, HTTP, extraction, tier gates, dispatch — is tested and demonstrable with `model-probe --stub`.
It is a stub, and says so.

## Consequences

Positive: the adapter is ~150 lines, dependency-free, and its failure modes are typed. The end-to-end
test through a real HTTP server covers a repair retry (`not json at all` → repaired → dispatched),
a forbidden target, an HTTP 500, and a dead endpoint.

Negative: **no real model was available in this environment.** What is verified is the plumbing, not
the grounding quality; the first real run will need prompt tuning, and probably a model with a
vision projector. Streaming, token accounting and batching are not implemented — at 1–5 Hz they are
not yet needed.

## Alternatives rejected

| Option | Why not |
|---|---|
| `openai`/`httpx` SDK | a second HTTP stack and retry policy for one POST |
| llama.cpp's native `/completion` | not portable to Ollama/vLLM; chat framing is what models are tuned for |
| JPEG data URLs | smaller, but UI text is exactly what degrades |
| `response_format: json_object` | server-specific; the extractor handles prose anyway |
| Retrying transport errors inside the adapter | the tier's latest-wins queue has already superseded the request |
| Formatting the prompt with `str.format` | the template's JSON example raises `KeyError` |

## Verification

* `tests/test_model_adapter.py` (20 items): extraction (plain/fenced/prose/nested/braces-in-strings),
  prompt composition and repair note, PNG encoding and downscaling, request shape, auth header,
  HTTP 500, unreachable endpoint, non-JSON content, and three end-to-end tier runs.
* `testerd model-probe --stub` exits 0 with a parsed payload; against a dead endpoint it prints
  `ModelTransportError` and exits 1.
