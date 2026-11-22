# ADR-001 — Telemetry-supervised, vision-actuated testing

**Status:** Accepted · 2026-11-19

## Context

The tester must work on the build that ships, but we also own the game and can add code to it.
Pure black-box vision is honest but learns slowly: no ground truth for state, no way to decompose
input latency, no labels for training. Pure telemetry-driven testing is powerful but would prove
nothing about the release build and could accidentally let the agent cheat by reading game state.

## Decision

Two channels with a hard separation:

1. **Decision + actuation channel** — frames → perception → policy → gestures. Always on, works on
   a release APK with no integration.
2. **Supervision channel** — a telemetry bridge compiled into instrumented builds only. It emits
   state, events, semantic marks and input echo. It observes, labels and measures; it never drives.

**Invariant:** telemetry is never on the reflex path and never required for a run to succeed. If it
disconnects, the run degrades to `blackbox` and continues.

**Enforcement:** the reflex module must not import telemetry types. The dependency direction is
checked in CI (`cognition/reflex.py` may not import `ingest` or `telemetry` symbols).

Build variants, because a Unity/Unreal *development* build is 2–5× slower and would corrupt every
performance finding:

| Variant | Dev flag | Telemetry | Use |
|---|---|---|---|
| A | ✓ | ✓ | authoring, labelling, tester debugging |
| B | ✗ | ✓ | **perf-accurate instrumented runs** |
| C | ✗ | ✗ | release/blackbox parity and ship validation |
| D | ✓ | ✗ | manual debugging |

Run modes: `instrumented` (variant A/B), `blackbox` (C), `shadow` (C, vision under test with
telemetry as oracle), `replay` (recorded frames + actions).

## Consequences

**Positive**
- Auto-labelling: every instrumented run yields `(frame, state, entities, affordances, action)`
  tuples, which train the distilled reflex model.
- Exact latency decomposition: `input echo` (`event.getEventTime()`) + `Image.timestampUs` split
  the pipeline into capture / inference / transport / dispatch / render.
- Release parity becomes measurable: ≥97 % agreement gates a release.
- Softlock and coverage assertions get ground truth in instrumented runs.

**Negative**
- Telemetry perturbs the system it measures; budget < 3 % frame-time impact, verified by comparing
  variant B against C.
- Two code paths to maintain per engine.
- Risk of over-fitting to telemetry; mitigated by `shadow` mode in CI.

## Alternatives rejected

| Alternative | Why not |
|---|---|
| Telemetry always on | Proves nothing about the shipped build; game could "help" the agent. |
| Vision only | Cannot measure true input latency or generate labels; reflex model stays weak. |
| Separate debug and test builds | Diverges from what ships; perf results meaningless. |

## Verification

- AC-1: reflex module has no telemetry imports (CI check).
- AC-2: run completes with telemetry disabled mid-session.
- AC-3: variant B vs C frame-time delta < 3 %.
- AC-4: `shadow` parity report produced for every release candidate.
