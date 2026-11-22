# ADR-002 — One wire protocol, three engine SDKs

**Status:** Accepted · 2026-11-19

## Context

We must support Unity, Unreal, and custom engines. Each has different idioms (C#, C++, raw loops),
different frame-timing sources, different input APIs, and different packaging rules. Writing three
bespoke integrations plus three host integrations would triple the surface area and let behaviour
drift. At the same time, the engines differ enough that no single SDK can be generated.

Verified platform differences that force per-engine adapters:

- **Unreal** documents emulator testing: ≥ 4 GB AVD RAM, storage ≈ 2× the game, API 35+ image,
  `AndroidFeatures.ini` needs `Vulkan=on` and `GLDirectMem=on`; x86_64 is required to debug on an
  x86_64 host.
- **Unity** states it does **not support Android emulators**, so every Unity × AVD combination is
  best-effort and must be empirically validated.
- **Custom** engines have no convention at all.

## Decision

The contract is the **protocol**, not the SDK. `packages/telemetry-protocol/` defines versioned
message types, a capability descriptor and a JSON Schema. Three thin SDKs implement it:

| Engine | Form | Frame timing | Input echo |
|---|---|---|---|
| Unity | UPM package `com.gametester.telemetry` (C#) | `FrameTimingManager`, `Time.unscaledDeltaTime` | `Input`/EnhancedTouch `Touch.time` |
| Unreal | `.uplugin` (C++) `UGameInstanceSubsystem` + `FTSTicker` | `FPlatformTime`, `FApp::GetDeltaTime`, `GAverageFPS` | `FSlateApplication` touch delegates, `FPointerEvent::GetEventTimestamp()` |
| Custom | header-only C + Rust crate + C# binding | caller's loop | caller's input layer |

Transport: **UDP `10.0.2.2:9871`** for `state`/`perf` (non-blocking, zero-allocation emit path),
**TCP `9872`** for `hello`, `capabilities`, `event`, `mark`, `input_echo`, `assert`. A `logcat`
JSON-lines adapter exists as a zero-integration fallback.

Every SDK emits a **capability descriptor** so the host degrades instead of failing:

```jsonc
{ "type": "capabilities", "protocol": 1, "schema_hash": "…", "engine": "unreal",
  "entities": true, "entity_velocity": true, "ui_affordances": true,
  "frame_timing": true, "input_echo": true, "marks": true, "rng_seed": false }
```

Version negotiation: the host rejects incompatible **major** versions, warns on minor, and
continues in `blackbox` if the bridge cannot be established.

## Consequences

**Positive**
- Adding a fourth engine means writing one adapter, not a new integration model.
- One **conformance suite** validates all SDKs against known signals.
- Host-side logic (labeling, latency, coverage) is engine-independent.
- The `logcat` fallback gives partial value with zero game changes.

**Negative**
- The lowest common denominator is whatever all engines can emit; engine-specific richness
  (Unreal Insights, Unity Profiler) is attached separately as artifacts, not as protocol fields.
- Requires disciplined schema evolution.

## Alternatives rejected

| Alternative | Why not |
|---|---|
| Per-engine bespoke protocols | Three host integrations, drifting semantics, triple the bugs. |
| gRPC from inside the game | Heavy dependency, awkward on mobile, port/lifecycle pain. |
| Only `logcat` | Too slow and rate-limited for 10–30 Hz state; no reliable ordering. |
| Plugin per engine with shared C ABI | Still needs per-engine glue, and Unity's IL2CPP/P-Invoke path adds packaging risk. |

## Verification

- AC-1: all three SDKs pass `packages/telemetry-protocol/conformance/CHECKLIST.md`.
- AC-2: clock alignment ±3 ms over 10 minutes on each engine.
- AC-3: adding a new field is backward-compatible for one minor version (schema test).
- AC-4: a run with the bridge removed still completes in `blackbox` mode.
