# GameTester Telemetry (Unreal)

Implements `packages/telemetry-protocol` v1 as a UE runtime plugin. It is **supervision only**: it
reports state, timing, marks and asserts. It never drives input.

## Layout

```
GameTesterTelemetry.uplugin
Source/GameTesterTelemetry/
├─ GameTesterTelemetry.Build.cs
├─ Public/
│  ├─ GameTesterTelemetryTypes.h        USTRUCTs + IGameTesterTelemetryProvider
│  ├─ GameTesterTelemetrySettings.h     Project Settings page
│  └─ GameTesterTelemetrySubsystem.h    Blueprint-facing API
└─ Private/
   ├─ Core/                             standard C++17, no UE types, validated by ../../validation
   ├─ GameTesterBridge.*                tick pump, bounded queues, sender thread
   ├─ GameTesterTransport.*             FSocket UDP + TCP
   ├─ GameTesterConformance.*           known-signal GameMode/HUD/Controller
   └─ GameTesterTelemetryModule.cpp
```

## Install

1. Copy `GameTesterTelemetry/` into `<Project>/Plugins/`.
2. Enable it in the `.uproject` (or Plugins browser). **Enable only for instrumented builds.**
3. Project Settings → Plugins → GameTester Telemetry: set host, ports, rate and variant.

Default host is `10.0.2.2` on Android (emulator → host loopback) and `127.0.0.1` elsewhere. A
physical device uses `adb reverse tcp:9871 tcp:9871` and `tcp:9872 tcp:9872`.

## Minimal integration

```cpp
#include "GameTesterTelemetrySubsystem.h"
#include "GameTesterTelemetryTypes.h"

class FMyGameTelemetry : public IGameTesterTelemetryProvider
{
public:
    virtual void FillTelemetryCapabilities_Implementation(FGameTesterCapabilities& Caps) override
    {
        Caps.bEntities = true;
        Caps.bEntityVelocity = true;
        Caps.bUiAffordances = true;
        Caps.bMarks = true;
    }

    virtual void FillTelemetryState_Implementation(FGameTesterStateSnapshot& Snapshot) override
    {
        Snapshot.Scene = TEXT("level_01");
        Snapshot.State = TEXT("combat");
        Snapshot.Player.Position = FVector2D(1240.0, 880.0);
        Snapshot.Player.Velocity = FVector2D(0.0, 0.0);
        Snapshot.Player.bHasVelocity = true;
        Snapshot.Player.Hp = 74.0f;

        FGameTesterEntityState Projectile;
        Projectile.Id = 91;
        Projectile.Type = TEXT("projectile");
        Projectile.Position = FVector2D(900.0, 410.0);
        Projectile.Velocity = FVector2D(-12.4, 3.1);
        Projectile.bHasVelocity = true;
        Projectile.HitRadius = 22.0f;
        Snapshot.Entities.Add(Projectile);
    }
};
```

Register it where you have a game instance:

```cpp
if (UGameInstance* GameInstance = GetGameInstance())
{
    if (UGameTesterTelemetrySubsystem* Telemetry =
            GameInstance->GetSubsystem<UGameTesterTelemetrySubsystem>())
    {
        Telemetry->RegisterProvider(MyProvider);
        Telemetry->Mark(TEXT("boss_phase_2"), TEXT("shield dropped"));
    }
}
```

Blueprint users can implement the same interface (`IGameTesterTelemetryProvider`) on any Actor or
Object and call `RegisterProvider`.

## Input echo

`InputTouch` is versatile across platforms, so forward it yourself (the conformance controller shows
how):

```cpp
Telemetry->EchoTouch(PointerId, EGameTesterTouchPhase::Down, ScreenPosition, TimeMs);
```

`TimeMs` is any monotonic clock in milliseconds; pass `-1` to use the current time. The host's
`ClockModel` absorbs the constant offset. Echo timestamps are **observation** times, which include
up to one frame of latency — that is part of the real dispatch path.

## Conformance scene

1. Set **GameMode Override** in World Settings to `GameTesterConformanceGameMode`.
2. Run on the emulator.
3. On the host:

```powershell
.venv\Scripts\testerd conformance --seconds 15 --engine unreal --json --out build\unreal_conformance.json
```

The HUD draws a cyan target on a triangle wave, an orange orbiter, a periodic flash, and reports
taps as ground truth. Positions are exact screen pixels because drawing uses `AHUD::DrawRect`.

## Validation

The wire core is standard C++17 and is compiled and checked against the protocol schema outside the
engine:

```powershell
engines\unreal\validation\build.bat
engines\unreal\validation\unreal_validation.exe --emit build\unreal_samples
.venv\Scripts\python engines\unity\validation\check_schema.py build\unreal_samples
```

## What is not validated here

There is no Unreal Engine installation in this repository's environment, so the **UE-facing**
files (bridge, transport, subsystem, conformance) are written against stable UE5 APIs but have not
been compiled by UBT. The first build will surface any version-specific signatures; the core
protocol layer is already proven.

Known API surface used: `FTSTicker`, `FRunnable`/`FRunnableThread`, `FEvent`, `TQueue` (SPSC),
`FSocket`/`ISocketSubsystem` (`SendTo`, `Connect`, `Send`), `UGameInstanceSubsystem`,
`UDeveloperSettings`, `AHUD::DrawRect/DrawText`, `AActor::InputTouch`, `FEngineVersion`, `FApp`,
`FPlatformMemory`.
