# ADR-005 — Execution targets: AVD x86_64, ARM translation, physical device

**Status:** Accepted · 2026-11-19

## Context

Device realism has three layers that are often conflated:

1. **Artifact masking** — hiding that this is an emulator. Provided by NoEmulator.
2. **Identity coherence** — a plausible, lived-in phone (locale, apps, data, battery history).
3. **Performance envelope** — behaving like the class of phone you are targeting.

NoEmulator covers only layer 1, and it has hard requirements **[verified]**: x86_64 AVD,
KernelSU-Next, susfs4ksu-lkm-x64 ≥ 0.0.8, GPL-3.0 licensed, tested against an Android 16 Pixel 9
AVD. It is a KernelSU module, not an emulator: it exposes no capture or input API.

Engine support for emulators differs materially **[verified]**:

| Engine | Position | Consequences |
|---|---|---|
| Unreal | Documents emulator testing | AVD ≥ 4 GB RAM, storage ≈ 2× game, API 35+ image, `Vulkan=on`, `GLDirectMem=on`; x86_64 needed to debug on x86_64 host |
| Unity | **"Unity doesn't support Android emulators"** | AVD use is best-effort; must be validated per project |
| Custom | No position | Depends on native libs and plugins |

A game packaged only for `arm64-v8a` cannot run natively on an x86_64 AVD; it falls back to ARM
translation with a large performance penalty, which invalidates timing-sensitive tests.

## Decision

1. **`ExecutionTarget` is an interface**, implemented three ways:
   - `avd_x86_64` — primary; full NoEmulator masking, gRPC capture/input.
   - `avd_arm_translation` — fallback for arm64-only builds; **timing tests disabled by policy**.
   - `physical_scrcpy` — required for Unity sign-off and for any build requiring attestation.
2. **Engine × target capability matrix** declared per game profile; the orchestrator refuses
   combinations not marked `validated`.
3. **Smoke gate** (FR-1.7) before every run: boot, non-blank render, tap→visual change, telemetry
   handshake, no crash. A combination that fails is reported as a target defect, never retried
   blindly.
4. **x86_64 test variants** are the recommended build for Unity/Godot/custom. Unreal should use
   API 35+ images (arm64 path) or x86_64 with the documented AVD settings.
5. **Performance envelope is configured, not inherited**: AVD cores/RAM/GPU renderer are pinned to
   a reference profile so results describe the target phone, not the host laptop.
6. **Attestation is out of scope**: Play Integrity/App Check require a physical device. NoEmulator
   hides artifacts; it does not forge hardware-backed attestation.
7. **NoEmulator is an external prerequisite**, never vendored (GPL-3.0). The setup script installs
   and verifies it, and reports the exact signal that leaked when verification fails.

## Consequences

**Positive**
- Honest results: a test declares which target class it ran on.
- Unity and attestation-dependent builds have a supported path from day one.
- Performance findings describe the reference phone, not a 4070 laptop.

**Negative**
- Two or three target implementations to maintain.
- ARM translation target cannot be used for timing-sensitive assertions.
- Physical devices add hardware management (charging, thermals, USB stability).

## Alternatives rejected

| Alternative | Why not |
|---|---|
| AVD only | Unity-unsupported; fails on arm64-only builds; no attestation path. |
| Physical only | Slow, expensive, hard to parallelise, no snapshot/rollback. |
| Patch the game to x86_64 and ignore ARM | Many studios ship arm64-only; the tool must still be usable. |
| Fake attestation | Out of scope, unreliable, and ethically/legally fraught. |

## Verification

- AC-1: a Unity build runs end-to-end on a physical device with no test changes.
- AC-2: an arm64-only build is detected and routed to ARM translation with timing checks skipped.
- AC-3: smoke gate rejects a build that renders a black screen and states the failing check.
- AC-4: AVD performance profile reproduces the reference fps within ±10 %.
