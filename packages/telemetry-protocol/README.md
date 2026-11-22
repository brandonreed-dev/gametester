# Telemetry Wire Protocol v1

The contract between a game build and GameTester. Three engine SDKs implement it; the host speaks
only this. **The protocol is authoritative — SDKs are adapters.**

## Transports

| Channel | Default | Carries | Why |
|---|---|---|---|
| UDP | `10.0.2.2:9871` | `state`, `perf` | Non-blocking, zero-allocation emit path; loss is acceptable |
| TCP | `10.0.2.2:9872` | `hello`, `capabilities`, `event`, `mark`, `input_echo`, `assert` | Ordered, reliable |
| logcat | tag `GameTester` | any message as one JSON line | Zero-integration fallback (~80 % of value) |

`10.0.2.2` is the guest's alias for the host loopback in the Android emulator. A physical device
uses `adb reverse tcp:9871 tcp:9871` and `tcp:9872`, then connects to `127.0.0.1`.

## Envelope

Every message is a single JSON object with `type` and `protocol` (major). Additional fields are
ignored by older hosts (forward compatibility).

```jsonc
{ "type": "state", "protocol": 1, "schema": "a91c3f", "t_mono_ms": 912371, "...": "..." }
```

| Field | Type | Notes |
|---|---|---|
| `type` | string | `hello` · `capabilities` · `state` · `perf` · `event` · `mark` · `input_echo` · `assert` · `bye` |
| `protocol` | int | Major version. Host rejects unknown majors, warns on minors. |
| `schema` | string | Short hash of the emitted field set; used for drift detection. |
| `t_mono_ms` | int | Guest monotonic clock (ms). Never wall-clock for ordering. |

## Messages

### `hello` (TCP, once, ≤ 1 s after boot)

```jsonc
{ "type": "hello", "protocol": 1, "schema": "a91c3f",
  "engine": "unity", "engine_version": "6000.3.1f1",
  "build_id": "0f3c9a1", "game_version": "0.9.4",
  "variant": "B", "seed": 8812,
  "clock": { "uptime_ms": 912340, "utc_ms": 1763500000000 },
  "target": { "abi": "x86_64", "api": 36, "device": "sdk_gphone64_x86_64" } }
```

`variant` is A–D per ADR-001. `seed` enables reproducible procedural content where supported.

### `capabilities` (TCP, once, after `hello`)

```jsonc
{ "type": "capabilities", "protocol": 1,
  "entities": true, "entity_velocity": true, "entity_hitbox": true,
  "ui_affordances": true, "frame_timing": true,
  "input_echo": true, "marks": true, "rng_seed": true,
  "max_entities": 64, "state_hz": 30,
  "display": { "width": 1080, "height": 2400, "rotation": 0 } }
```

`display` is optional but important: telemetry positions are in **guest display pixels**, while the
host captures at a lower resolution (480p by default). Without it the host cannot scale vision
coordinates to compare or drive input. If it is absent, the host falls back to a scale of 1.0 and
reports a conformance warning.

Host behaviour is derived from this message only. A missing capability is never assumed.

### `state` (UDP, 10–30 Hz)

```jsonc
{ "type": "state", "protocol": 1, "t_mono_ms": 912371,
  "scene": "level_01", "state": "combat",
  "player": { "pos": [1240, 880], "vel": [0, 0], "hp": 74, "res": { "gold": 320 } },
  "entities": [
    { "id": 91, "type": "projectile", "pos": [900, 410], "vel": [-12.4, 3.1],
      "r_hit": 22, "ttl_ms": 480 }
  ],
  "ui": { "screen": "hud", "dialogs": [],
          "affordances": [ { "id": "btn_pause", "label": "Pause",
                             "bounds": [1180, 12, 100, 100], "enabled": true } ] } }
```

Coordinates are **guest display pixels**, origin top-left, orientation already applied. Entity
arrays are capped at `max_entities`; overflow drops the farthest from the player.

### `perf` (UDP, 1 Hz)

```jsonc
{ "type": "perf", "protocol": 1, "t_mono_ms": 912900,
  "frame_ms": 16.8, "fps": 59.5, "cpu_ms": 9.1, "gpu_ms": 11.2,
  "draw_calls": 143, "tris": 210000, "mem_mb": 812 }
```

### `event` (TCP, on occurrence)

```jsonc
{ "type": "event", "protocol": 1, "t_mono_ms": 913400, "ev": "level_complete",
  "level": "level_01", "duration_ms": 84210 }
```

Reserved `ev` values: `level_start` · `level_complete` · `death` · `checkpoint` · `dialog_open` ·
`dialog_close` · `purchase` · `error` · `softlock_hint` · `resume` · `pause`. Custom values must be
namespaced (`mystudio:boss_phase`).

### `mark` (TCP, on demand)

```jsonc
{ "type": "mark", "protocol": 1, "t_mono_ms": 912900,
  "label": "boss_phase_2", "note": "shield dropped" }
```

A mark is a **training label**: the host binds it to the nearest frame and stores a labelled sample.
This is the cheapest and highest-value signal in the protocol.

### `input_echo` (TCP, immediately on receipt)

```jsonc
{ "type": "input_echo", "protocol": 1, "t_mono_ms": 912368,
  "ev": "touch", "event_time_ms": 912368, "action": "DOWN",
  "x": 1204, "y": 812, "pointer": 0 }
```

`event_time_ms` must be the platform's own event timestamp (`MotionEvent.getEventTime()`,
`Touch.time`, `FPointerEvent::GetEventTimestamp()`), **not** the time the handler ran. That
distinction is what makes latency decomposition meaningful.

### `assert` (TCP, on demand)

```jsonc
{ "type": "assert", "protocol": 1, "t_mono_ms": 913500,
  "id": "inventory_never_negative", "ok": false,
  "message": "gold = -12 after purchase", "severity": "high" }
```

### `bye` (TCP, on shutdown)

Signals a clean exit; its absence plus a missing heartbeat marks the run as crashed.

## Failure handling

| Condition | Host behaviour |
|---|---|
| No `hello` within 10 s | Run starts in `blackbox`; a warning is recorded |
| Capability missing | Feature disabled for that run; never simulated |
| `protocol` major mismatch | Bridge refused; `blackbox` fallback |
| No `state` for 3 s | Marked degraded; planner told to rely on vision |
| `bye` absent + no heartbeat 5 s | Run marked crashed; repro bundle captured |

## Versioning

- **Major** — breaking field changes or removed messages.
- **Minor** — additive fields; host ignores unknown fields.
- `schema` hash changes whenever the field set changes, so drift is visible in reports.

The JSON Schema lives at `schema/v1.json`. See `conformance/CHECKLIST.md` for what an SDK must pass.
