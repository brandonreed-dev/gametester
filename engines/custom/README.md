# GameTester Telemetry (custom engine)

Header-only C++17 SDK. No dependencies beyond BSD sockets (Winsock on Windows). It implements the
same protocol v1 as the Unity and Unreal SDKs, using the byte-identical core in `core/`.

```
gametester_telemetry.h   the SDK: Config, StateWriter, portable sockets, Outbox, Telemetry
core/                    synced copy of packages/telemetry-core-cpp (do not edit)
validation/              MSVC harness: 23 checks incl. real UDP/TCP loopback + schema samples
```

## Integration

```cpp
#include "gametester_telemetry.h"

GameTester::Telemetry Telemetry;

Telemetry.Configure(GameTester::Config{
    /* .Host */ "10.0.2.2",      // emulator → host; 127.0.0.1 on desktop
    /* .UdpPort */ 9871,
    /* .TcpPort */ 9872,
    /* .StateHz */ 30,
    /* .bSendPerf */ true,
    /* .bEnableInputEcho */ true,
    /* .Variant */ "B",
    /* .GameVersion */ "0.1.0",
    /* .Seed */ 8812,
    /* .DisplayWidth */ 1080,
    /* .DisplayHeight */ 2400
});

Telemetry.SetStateProvider([](GameTester::StateWriter& State) {
    State.Scene("level_01");
    State.State("combat");
    State.Player(x, y, vx, vy, /*bHasVelocity*/ true, /*hp*/ 74.0f, /*gold*/ 320, /*bHasGold*/ true);

    State.Entity(91, "projectile", ex, ey, evx, evy,
                 /*bHasVelocity*/ true, /*hitRadius*/ 22.0f, /*ttlMs*/ 480, /*bHasTtl*/ true);
});

Telemetry.Start();

// every frame:
Telemetry.Tick(DeltaSeconds);

// anywhere on the main thread:
Telemetry.Mark("boss_phase_2", "shield dropped");
Telemetry.Event("level_complete", "level_01", 84210.0);
Telemetry.TelemetryAssert("gold_never_negative", gold >= 0, "gold went negative", "high");
Telemetry.EchoTouch(0, "DOWN", touchX, touchY);

// shutdown:
Telemetry.Stop();
```

`Tick` publishes `hello` once, `capabilities` once (before the first state), state at the configured
rate, and `perf` at 1 Hz. `Stop` flushes `bye`.

## Threading contract

| Call | Thread |
|---|---|
| `Configure`, `SetStateProvider`, `SetCapabilitiesProvider`, `Start`, `Tick`, `Mark`, `Event`, `TelemetryAssert`, `EchoTouch`, `Stop` | **main thread only** |
| socket send, reconnect, queue drain | the SDK's sender thread |

The sender thread never calls your provider. Publishing is a memcpy into a pooled buffer plus a
bounded-queue push; it does not block on the network.

## Display size matters

Telemetry positions are **guest display pixels**. The host captures at 480p, so it scales vision
coordinates by `capture_width / display.width`. Set `DisplayWidth`/`DisplayHeight` (or implement
`SetCapabilitiesProvider` and set them there) or the host falls back to a scale of 1.0 and reports a
conformance warning.

## Platform notes

| Platform | Notes |
|---|---|
| Windows | Winsock initialised once; `ws2_32.lib` linked automatically under MSVC |
| Linux | link with `-pthread`; no other libraries |
| Android | needs the `INTERNET` permission; `10.0.2.2` reaches the emulator host; a physical device uses `adb reverse tcp:9871 tcp:9871` and `tcp:9872 tcp:9872` |

## Validation

```powershell
engines\custom\validation\build.bat
engines\custom\validation\build.bat --emit build\custom_samples
.venv\Scripts\python engines\unity\validation\check_schema.py build\custom_samples
```

The harness binds real loopback sockets, runs the sender thread, and asserts the exact messages
received — hello, capabilities, mark, event, assert, input echo, bye and state.

## Not implemented yet

- **logcat fallback** (FR-11.6): an Android sink that writes JSON lines with the `GameTester` tag.
  The UDP/TCP transport is the supported path today.
- **Automatic touch hooking**: your engine calls `EchoTouch` from its input layer, exactly like the
  Unreal plugin.
