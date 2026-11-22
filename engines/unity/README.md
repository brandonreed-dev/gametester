# Unity SDK

```
com.gametester.telemetry/     UPM package (install from this path)
  Runtime/Core/               Unity-free core — compiled and tested by ../validation
  Runtime/Unity/              MonoBehaviour adapter, input echo, config
  Editor/                     define toggle + test mark menu
  Samples~/MinimalSetup/      drop-in provider example
validation/                   .NET 9 harness that compiles Core with C# 9 and asserts behaviour
```

## Why the core is Unity-free

Unity can't be invoked from CI here, but the protocol logic can. `Runtime/Core` has
`noEngineReferences: true` in its asmdef and is compiled by `validation/Validation.csproj` with
`LangVersion 9` — Unity 2021.3+ uses C# 9. If the core compiles and passes there, the risky part of
the SDK (serialization, framing, ring buffer, transport) is known-good; only the thin Unity adapter
remains unverified until it runs in the editor.

```powershell
# core behaviour (compiles Core with C# 9)
dotnet run --project engines/unity/validation

# wire format against the host schema
dotnet run --project engines/unity/validation -- --emit build/samples
.venv\Scripts\python engines\unity\validation\check_schema.py
```

## Build variants

Telemetry is compiled out unless `GAMETESTER_TELEMETRY` is defined. It is deliberately independent
of Unity's *development build* flag, because a development build is 2–5× slower and would corrupt
performance measurements. See ADR-001.

| Variant | Development build | Define | Use |
|---|---|---|---|
| A | yes | yes | authoring, labelling |
| B | no | yes | perf-accurate instrumented runs |
| C | no | no | release / blackbox parity |
| D | yes | no | manual debugging |

## Samples

| Sample | Purpose |
|---|---|
| `MinimalSetup` | smallest possible `IStateProvider`, for wiring your own game |
| `Conformance` | known-signal scene for `testerd conformance`: moving target, orbiter, flash, tap marks |

## Deliberate limitations

- **No Input System dependency.** Legacy `Input` touches are echoed automatically; with the new
  Input System, call `GameTesterTelemetry.EchoTouch(...)` from your input handler.
- **No frame capture.** The host captures via the emulator's gRPC stream; the game never sends pixels.
- **`FrameTimingManager` requires it to be enabled** in Player Settings; otherwise `perf` falls back
  to `Time.unscaledDeltaTime` and reports no CPU/GPU split.
- **Input echo uses observation time** (`Time.realtimeSinceStartupAsDouble`), not the hardware event
  timestamp. That includes up to one frame of latency, which is part of the real dispatch pipeline;
  the `ClockModel` absorbs the constant offset.
