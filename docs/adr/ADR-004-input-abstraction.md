# ADR-004 — Input abstraction: primitives plus named control schemes

**Status:** Accepted · 2026-11-19

## Context

The tools must play very different games: tap-only puzzle games, dual-stick shooters, runners with
lane swipes, merge games with drag-and-drop, rhythm games with multi-finger chords, and racers using
tilt. Each has different finger budgets, timing constraints and motor behaviour. A single "click at
x,y" action cannot express a joystick hold while tapping, and a raw coordinate list cannot express
*how* a human performs a swipe.

Two platform facts constrain the design:

- The emulator's `sendTouch` supports up to **10 simultaneous touches** with per-finger pressure;
  `pressure=0` is the only way to release an identifier, otherwise it stays registered
  (`Touch.expiration` defaults to 120 s).
- Touch events are **not scheduled** by the emulator; timing is entirely host-side, so the scheduler
  is part of the product, not an implementation detail.

## Decision

Two layers.

**1. Primitives** (what the motor layer can emit):

`tap`, `multi_tap`, `hold`, `swipe`, `flick`, `drag`, `joystick`, `steer`, `key`,
`gamepad_button`, `tilt`, `system`, `wait`, `noop`.

Each is a **gesture program**: an ordered list of `(t_offset_ms, touch_state)` samples plus an
intent and a confidence. Programs are delivered over `streamInputEvent`, paced at 30–120 Hz.

**2. Control schemes** (data, per game profile) bundle primitives with regions, hand parameters and
timing limits:

| Scheme | Genre | Notable behaviour |
|---|---|---|
| `tap_only` | puzzle, idle, VN | Fitts's law + jitter |
| `dual_stick` | shooters | velocity-space stick control, 30 Hz micro-corrections, aim lead |
| `swipe_lanes` | runners, match-3 | minimum-jerk swipes, direction quantisation, curvature noise |
| `drag_merge` | merge, cards | Bézier drag, grip noise, drop-point bias |
| `rhythm_multitouch` | rhythm, MOBA | per-finger jitter, 10–40 ms hand asynchrony |
| `tilt_steer` | racing | `setSensor` loop with human smoothing and overshoot |
| `hybrid` | RPG, action | composite of the above |

```yaml
control_scheme:
  name: dual_stick
  regions:
    move_stick: { center: [220, 1720], radius: 160, deadzone: 0.12 }
    aim_stick:  { center: [860, 1720], radius: 160, deadzone: 0.08 }
  hands:
    left:  { motor_sigma: 0.04, reaction_ms: 210 }
    right: { motor_sigma: 0.03, reaction_ms: 190 }
  timing: { min_hold_ms: 45, max_apm: 260, stick_update_hz: 30 }
```

**Scheduler responsibilities** (non-negotiable):

- Finger-slot allocator (0–9) with exclusivity masks — a joystick finger is pinned.
- Deadline queue with preemption only when a free finger exists.
- **Release guarantee** on completion, timeout and teardown.
- APM ceiling and minimum inter-tap interval enforced here, not in the policy.
- Post-gesture verification: confirm the expected effect (telemetry or vision); retry with adjusted
  parameters rather than repeating blindly.

## Consequences

**Positive**
- New games are configured, not coded: a profile plus a scheme.
- One scheduler enforces safety and plausibility for every model and every scheme.
- Calibration is measurable: input echo tells us exactly what the game received, so dead zones,
  response curves and `min_hold_ms` are fitted empirically in ~10 s.
- Scheme auto-detection (circular joystick UI + echo correlation) bootstraps new profiles.

**Negative**
- Schemes need per-hand parameters that must be calibrated per game.
- Wrong dead zone silently produces "the character didn't move" — mitigated by closed-loop
  verification and a calibration probe.

## Alternatives rejected

| Alternative | Why not |
|---|---|
| Single `tap(x,y)` action | Cannot express holds, drags, sticks or chords. |
| Raw event list from the model | No timing guarantees, no exclusivity, no safety. |
| `adb shell input tap` | 50–150 ms, single touch, unsuitable for gameplay. |
| Screen-record + monkey testing | No goal, no verification, no timing control. |

## Verification

- AC-1: two fingers held and moved independently for 60 s with zero stuck touches.
- AC-2: dual-stick movement confirmed by telemetry (position delta in the expected direction).
- AC-3: APM ceiling enforced against a policy that tries to exceed it.
- AC-4: calibration probe fits dead zone and `min_hold_ms` on a known test app.
