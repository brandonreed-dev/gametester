# Telemetry Conformance Checklist

An SDK is conformant when every item is checked against the host. The host ships a conformance
scene/app per engine that emits known signals; results are recorded in
`conformance/results/<engine>.json`.

## 1. Handshake

- [ ] `hello` arrives within 1 s of first frame, and within 10 s of process start.
- [ ] `hello.protocol` = 1 and `schema` matches the host's expected hash.
- [ ] `engine` and `variant` are correct for the build under test.
- [ ] `clock.uptime_ms` is monotonic and matches guest `SystemClock.uptimeMillis()` within 5 ms.
- [ ] A second `hello` on the same connection is ignored, not fatal.

## 2. Capabilities

- [ ] `capabilities` is sent exactly once, after `hello`, before any `state`.
- [ ] Every declared capability is actually implemented (host cross-checks with a probe).
- [ ] Every undeclared capability is genuinely absent (no accidental extra fields relied upon).
- [ ] `state_hz` matches the observed send rate within ±10 %.

## 3. Clock alignment

- [ ] Host↔guest offset estimated from ≥ 30 samples agrees with the reference clock within ±3 ms.
- [ ] Drift over a 10-minute run stays within ±3 ms after correction.
- [ ] Ordering is preserved: no `state` with a `t_mono_ms` earlier than a previously received one.

## 4. State fidelity

- [ ] Known scene name and state string match the conformance scene.
- [ ] Entity positions match ground truth within 1 px at 1080×2400.
- [ ] Entity velocity matches ground truth within 2 % (when `entity_velocity` declared).
- [ ] Affordance bounds match ground truth within 1 px (when `ui_affordances` declared).
- [ ] Entity cap respected: with 200 entities and `max_entities=64`, exactly 64 are sent.
- [ ] No `state` payload exceeds 8 KB.

## 5. Input echo

- [ ] A synthetic tap produces exactly one `DOWN` and one `UP` echo.
- [ ] `event_time_ms` is the platform event time, not handler time (verified by injecting a known
      delay before the handler runs; the reported time must not move).
- [ ] Echo arrives within 50 ms of the touch being applied.
- [ ] Pointer ids are preserved for multi-touch (two fingers → two ids).

## 6. Performance

- [ ] `perf` arrives at 1 Hz ± 20 % while the scene renders.
- [ ] `frame_ms` matches the engine's own frame timing within 5 %.
- [ ] Emit path allocates zero bytes per message (verified by profiler or allocator hook).
- [ ] Variant B vs C frame time delta < 3 % on the same scene.

## 7. Reliability

- [ ] Kill the TCP listener: the game keeps running, does not block or crash, and reconnects when
      the listener returns (or stays silent without harming the frame loop).
- [ ] Fill the UDP socket buffer: emits are dropped, never queued unboundedly.
- [ ] `bye` is sent on graceful shutdown; absence is correctly interpreted as a crash.
- [ ] A 30-minute soak shows no memory growth attributable to telemetry.

## 8. Engine-specific

### Unity
- [ ] Package installs via UPM with no compile errors on IL2CPP and Mono.
- [ ] `GAMETESTER_TELEMETRY` define present/absent produces variant A/B vs C/D.
- [ ] Works with both the legacy Input Manager and the new Input System.

### Unreal
- [ ] Plugin builds in `Development` and `Shipping` configurations (telemetry disabled in Shipping
      unless explicitly enabled for variant B/C testing).
- [ ] `FTSTicker` callback does not run on the render thread.
- [ ] Touch echo uses `FPointerEvent::GetEventTimestamp()`.

### Custom
- [ ] Header-only integration compiles as C99 and C++17.
- [ ] Rust crate passes `cargo test` including the loopback test.
- [ ] logcat adapter produces valid messages with monotonic `t_mono_ms`.

## 9. Result

| Field | Value |
|---|---|
| Engine / version | |
| Build variant | |
| Date / host | |
| Passed / total | |
| Notes | |
