# Conformance scene

A known-signal scene for `testerd conformance`. It builds its own camera and objects, so setup is:

1. New empty scene.
2. Add an empty GameObject, add `ConformanceScene` to it.
3. Define `GAMETESTER_TELEMETRY` (`GameTester → Telemetry → Toggle GAMETESTER_TELEMETRY`).
4. Build **variant B** (development build **off**, telemetry **on**) for Android.
5. Run:

```powershell
.venv\Scripts\testerd conformance --seconds 15 --engine unity --json --out build\conformance.json
```

## What it produces

| Signal | Purpose |
|---|---|
| cyan target on a triangle wave at `TargetSpeedPx` (320 px/s) | tracker velocity accuracy and vision-vs-telemetry agreement |
| orange orbiter at `OrbitDegreesPerSecond` (90 °/s) | a second track with analytically known velocity |
| white flash every 3 s for 120 ms | tap-to-visual-onset latency, and a large visual change |
| tap changes the border colour and increments the counter | input echo plus a visible response |
| `flash_start` / `tap_received` marks | label binding |

## Coordinate mapping

The camera is orthographic with `orthographicSize = Screen.height / 2`, so **1 world unit = 1 screen
pixel**. Telemetry reports:

```
pixel_x = world_x + Screen.width  / 2
pixel_y = Screen.height / 2 - world_y
```

The host captures at 480p, so it scales vision coordinates by
`capture_width / display.width`; the SDK sends `display` in the capabilities message for exactly
this reason.

## Tuning

- `TargetSpeedPx` — keep the target inside the margins (default 120 px) for the whole run.
- `FlashPeriodSeconds` — shorter periods give more latency samples per run.
- `OrbitRadiusPx` — must fit vertically (`< Screen.height / 2 - 0.15 * Screen.height`).

## Expected result

All checks pass except `vision agreement`, which should report ≥ 90 % within 24 guest px once the
tracker has converged (the first second is a ramp-up and is included, so expect ~85–95 % on a short
run).
