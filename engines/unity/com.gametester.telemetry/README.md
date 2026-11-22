# GameTester Telemetry (Unity)

Implements `packages/telemetry-protocol` v1 inside a Unity game. It is **supervision only**:
it reports state, timing, marks and asserts to the host. It never drives input and it is compiled
out unless `GAMETESTER_TELEMETRY` is defined.

## Install

Local path (recommended while developing):

```text
Window → Package Manager → + → Add package from disk…
  → engines/unity/com.gametester.telemetry/package.json
```

Or add to `Packages/manifest.json`:

```json
"com.gametester.telemetry": "file:../../engines/unity/com.gametester.telemetry"
```

## Build variants

The define is independent of the development-build flag, because a Unity *development* build is
2–5× slower and would corrupt every performance measurement.

| Variant | Development build | `GAMETESTER_TELEMETRY` | Use |
|---|---|---|---|
| A | yes | yes | authoring, labelling |
| B | no | yes | **perf-accurate instrumented runs** |
| C | no | no | release / blackbox parity |
| D | yes | no | manual debugging |

Toggle it from `GameTester → Telemetry → Toggle GAMETESTER_TELEMETRY`, or set it in
`Project Settings → Player → Scripting Define Symbols`.

## Minimal setup

```csharp
using GameTester.Telemetry;
using UnityEngine;

public sealed class MyGameTelemetry : MonoBehaviour, IStateProvider
{
    [SerializeField] private Transform player;

    private void OnEnable() => GameTesterTelemetry.RegisterProvider(this);
    private void OnDisable() => GameTesterTelemetry.RegisterProvider(null);

    public void FillCapabilities(Capabilities caps)
    {
        caps.Entities = true;
        caps.EntityVelocity = true;
        caps.EntityHitbox = true;
        caps.UiAffordances = true;
        caps.FrameTiming = true;
        caps.Marks = true;
    }

    public void FillState(StateSnapshot s)
    {
        s.Scene = "level_01";
        s.State = "combat";
        s.Player.X = player.position.x;
        s.Player.Y = player.position.y;

        s.Entities.Add(new EntityState
        {
            Id = 91,
            Type = "projectile",
            X = 900, Y = 410,
            VX = -12.4f, VY = 3.1f,
            HitRadius = 22,
            TtlMs = 480
        });
    }
}
```

Then from anywhere:

```csharp
GameTesterTelemetry.Mark("boss_phase_2", "shield dropped");
GameTesterTelemetry.Event("level_complete", "level_01");
GameTesterTelemetry.Assert("gold_never_negative", gold >= 0, $"gold={gold}");
```

## Configuration

Create `Assets/Resources/GameTesterTelemetryConfig.asset` (`Create → GameTester → Telemetry Config`)
to override the endpoint, ports, state rate and variant. Without it, defaults apply:

| Setting | Android default | Desktop default |
|---|---|---|
| host | `10.0.2.2` (emulator → host loopback) | `127.0.0.1` |
| UDP state/perf | `9871` | `9871` |
| TCP reliable | `9872` | `9872` |
| state rate | 30 Hz | 30 Hz |

## Input echo

Legacy `UnityEngine.Input` touches are echoed automatically when
`ENABLE_LEGACY_INPUT_MANAGER` is defined.

If you use the **new Input System** or a custom input backend, forward touches yourself so the host
can decompose latency:

```csharp
GameTesterTelemetry.EchoTouch(pointerId: 0, phase: TouchEchoPhase.Down, x: 1204, y: 812);
GameTesterTelemetry.EchoTouch(pointerId: 0, phase: TouchEchoPhase.Up,   x: 1204, y: 812);
```

`timeMs` is optional and defaults to `Time.realtimeSinceStartupAsDouble * 1000`.

## What this package does not do

- It does not send frames. Capture is the host's job via the emulator gRPC stream.
- It does not read the network, take screenshots, or inject input.
- It does not include the Input System package. That is deliberate: no forced dependency.

## Threading and allocation

Messages are serialized into a reused buffer on the main thread and published to a bounded ring;
a background thread sends them. Full rings drop messages and increment a counter rather than
blocking the frame loop. Steady-state state publishing performs no managed allocations.

## Validation

The Unity-free core (`Runtime/Core`) is compiled and exercised by a .NET harness:

```powershell
cd engines/unity/validation
dotnet run
```
