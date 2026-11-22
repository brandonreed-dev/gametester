"""Control schemes (FR-13.2): the same motor layer, three very different games.

A scheme is a *data-driven* adapter between an abstract intent and touch primitives. It is not a
policy: it does not decide *what* to do, only how a stick deflection or a lane swipe becomes touch
samples.

| Scheme | Primitive | Ownership |
|---|---|---|
| `tap_only` | tap / hold / drag | one pointer per gesture, released immediately |
| `dual_stick` | two pinned sticks + fire taps | **pinned** pointers 0 and 1, fire on 2 |
| `swipe_lanes` | quantized swipe | one pointer per swipe, path resampled at 60 Hz |

Continuous touches (sticks) are immediate-mode: a press, then `move` updates. Anything with a
deadline goes through `GestureScheduler` instead — that is where slip windows and the APM ceiling
live. Construct the scheduler with the scheme's pinned ids so it never steals a stick finger.
"""
from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class StickConfig:
    center: tuple[float, float]
    radius: float = 140.0
    deadzone: float = 0.12
    # Calibration outputs: how the game maps deflection to movement, and the shortest press it sees.
    response_gamma: float = 1.0
    min_hold_ms: float = 0.0

    def __post_init__(self) -> None:
        if self.radius <= 0:
            raise ValueError("stick radius must be > 0")
        if not 0.0 <= self.deadzone < 1.0:
            raise ValueError("deadzone must be in [0, 1)")
        if self.response_gamma <= 0:
            raise ValueError("response_gamma must be > 0")
        if self.min_hold_ms < 0:
            raise ValueError("min_hold_ms must be >= 0")


@dataclass(frozen=True)
class DualStickConfig:
    move: StickConfig
    aim: StickConfig
    move_pointer: int = 0
    aim_pointer: int = 1
    fire_pointer: int = 2
    update_hz: float = 30.0
    fire_hold_ms: float = 55.0


@dataclass(frozen=True)
class SwipeLanesConfig:
    center: tuple[float, float]
    lane_offset: float = 120.0
    duration_ms: float = 180.0
    steps_hz: int = 60


class TapOnlyScheme:
    name = "tap_only"
    pinned_pointers: tuple[int, ...] = ()

    def __init__(self, injector, *, hold_ms: float = 60.0) -> None:
        self._injector = injector
        self.hold_ms = float(hold_ms)

    def tap(self, x: float, y: float, hold_ms: float | None = None) -> None:
        self._injector.tap(x, y, self.hold_ms if hold_ms is None else hold_ms)

    def hold(self, x: float, y: float, duration_ms: float) -> None:
        self._injector.tap(x, y, duration_ms)

    def drag(self, path, duration_ms: float = 300.0) -> None:
        self._injector.swipe(path, duration_ms)

    def close(self) -> None:
        self._injector.release_all()


class DualStickScheme:
    """Two pinned sticks and a fire finger, with deadzone and a 30 Hz update ceiling."""

    name = "dual_stick"

    def __init__(self, injector, config: DualStickConfig) -> None:
        self._injector = injector
        self.config = config
        self._points: dict[int, tuple[float, float]] = {}
        self._last_update: dict[int, float] = {}
        self._move = (0.0, 0.0)
        self._aim = (0.0, 0.0)

    @property
    def pinned_pointers(self) -> tuple[int, ...]:
        return (self.config.move_pointer, self.config.aim_pointer)

    @property
    def move_vector(self) -> tuple[float, float]:
        return self._move

    @property
    def aim_vector(self) -> tuple[float, float]:
        return self._aim

    def _apply(self, stick: StickConfig, pointer: int, dx: float, dy: float, now_ms: float | None) -> bool:
        magnitude = math.hypot(dx, dy)
        if magnitude < stick.deadzone:
            dx = dy = 0.0
        elif magnitude > 1.0:
            dx /= magnitude
            dy /= magnitude

        x = stick.center[0] + dx * stick.radius
        y = stick.center[1] + dy * stick.radius

        if pointer not in self._injector.active_pointers:
            self._injector.press(x, y, pointer_id=pointer)
            self._points[pointer] = (x, y)
            self._last_update[pointer] = now_ms if now_ms is not None else 0.0
            return True

        if now_ms is not None:
            last = self._last_update.get(pointer)
            if last is not None and now_ms - last < 1000.0 / self.config.update_hz:
                return False

        previous = self._points.get(pointer, (x, y))
        if math.hypot(x - previous[0], y - previous[1]) < 1.0:
            return False

        self._injector.move(pointer, x, y)
        self._points[pointer] = (x, y)
        self._last_update[pointer] = now_ms if now_ms is not None else 0.0
        return True

    def move(self, dx: float, dy: float, now_ms: float | None = None) -> bool:
        self._move = (float(dx), float(dy))
        return self._apply(self.config.move, self.config.move_pointer, float(dx), float(dy), now_ms)

    def deflection_for_output(self, output: float, stick: StickConfig | None = None) -> float:
        """Invert the calibrated curve: a desired *game* output fraction → stick deflection."""
        stick = self.config.move if stick is None else stick
        unit = min(1.0, max(0.0, float(output)))
        if unit <= 0.0:
            return 0.0
        shaped = unit ** (1.0 / max(stick.response_gamma, 1e-3))
        return stick.deadzone + (1.0 - stick.deadzone) * shaped

    def move_output(self, dx: float, dy: float, now_ms: float | None = None) -> bool:
        """Command movement by *how much the game should respond*, not by raw deflection."""
        magnitude = math.hypot(float(dx), float(dy))
        if magnitude <= 1e-9:
            return self.move(0.0, 0.0, now_ms)
        scale = self.deflection_for_output(min(1.0, magnitude)) / magnitude
        return self.move(dx * scale, dy * scale, now_ms)

    def aim(self, dx: float, dy: float, now_ms: float | None = None) -> bool:
        self._aim = (float(dx), float(dy))
        return self._apply(self.config.aim, self.config.aim_pointer, float(dx), float(dy), now_ms)

    def fire(self) -> tuple[float, float]:
        """Tap the aim stick's current point with a third finger. Returns the tap point."""
        point = self._points.get(self.config.aim_pointer, self.config.aim.center)
        hold_ms = max(self.config.fire_hold_ms, self.config.aim.min_hold_ms)
        self._injector.tap(point[0], point[1], hold_ms, pointer_id=self.config.fire_pointer)
        return point

    def release_all(self) -> None:
        self._injector.release_all()
        self._points.clear()
        self._last_update.clear()
        self._move = (0.0, 0.0)
        self._aim = (0.0, 0.0)

    def close(self) -> None:
        self.release_all()


DIRECTIONS: dict[str, tuple[float, float]] = {
    "up": (0.0, -1.0),
    "down": (0.0, 1.0),
    "left": (-1.0, 0.0),
    "right": (1.0, 0.0),
}


class SwipeLanesScheme:
    """Quantized swipes from a fixed origin — runners, match-3, lane switchers."""

    name = "swipe_lanes"
    pinned_pointers: tuple[int, ...] = ()

    def __init__(self, injector, config: SwipeLanesConfig) -> None:
        self._injector = injector
        self.config = config

    @staticmethod
    def quantize(dx: float, dy: float) -> str:
        if abs(dx) >= abs(dy):
            return "right" if dx >= 0 else "left"
        return "down" if dy >= 0 else "up"

    def swipe(self, direction: str, *, offset: float | None = None) -> tuple[float, float]:
        """Swipe in a compass direction. Returns the end point."""
        if direction not in DIRECTIONS:
            raise ValueError(f"unknown direction {direction!r}; expected one of {sorted(DIRECTIONS)}")
        ux, uy = DIRECTIONS[direction]
        distance = self.config.lane_offset if offset is None else float(offset)
        start = self.config.center
        end = (start[0] + ux * distance, start[1] + uy * distance)
        self._injector.swipe(
            [start, end], self.config.duration_ms, steps_hz=self.config.steps_hz
        )
        return end

    def swipe_towards(self, dx: float, dy: float, *, offset: float | None = None) -> tuple[float, float]:
        return self.swipe(self.quantize(dx, dy), offset=offset)

    def close(self) -> None:
        self._injector.release_all()


class DragMergeScheme:
    """Drag one element onto another — match-3, inventory, merge games (FR-13.2).

    One pointer for the whole gesture: press on the source, move along a path, settle on the target,
    release. With a persona the landing point is jittered and the path bends, which is the difference
    between a scripted drag and a thumb.
    """

    name = "drag_merge"
    pinned_pointers: tuple[int, ...] = ()

    def __init__(self, injector, *, steps: int = 12) -> None:
        self._injector = injector
        self.steps = max(2, int(steps))

    def drag(
        self,
        source: tuple[float, float],
        target: tuple[float, float],
        *,
        pointer_id: int = 0,
        persona=None,
        rng=None,
    ) -> tuple[float, float]:
        landing = (float(target[0]), float(target[1]))
        control = (
            (source[0] + target[0]) / 2.0,
            (source[1] + target[1]) / 2.0,
        )
        if persona is not None and rng is not None:
            from ..persona.path import jittered_point

            landing = jittered_point(target, persona, rng, width=1e9, height=1e9)
            control = (
                control[0] + rng.gauss(0.0, persona.path_jitter_px),
                control[1] + rng.gauss(0.0, persona.path_jitter_px),
            )

        self._injector.press(source[0], source[1], pointer_id=pointer_id)
        for index in range(1, self.steps + 1):
            s = index / self.steps
            a = (1 - s) * (1 - s)
            b = 2 * (1 - s) * s
            c = s * s
            x = a * source[0] + b * control[0] + c * landing[0]
            y = a * source[1] + b * control[1] + c * landing[1]
            self._injector.move(pointer_id, x, y)
        self._injector.release(pointer_id)
        return landing

    def close(self) -> None:
        self._injector.release_all()


@dataclass(frozen=True)
class RhythmConfig:
    lanes: tuple[tuple[float, float], ...] = (
        (140.0, 800.0),
        (400.0, 800.0),
        (680.0, 800.0),
        (940.0, 800.0),
    )
    fingers: tuple[int, ...] = (0, 1, 2, 3)
    hold_ms: float = 40.0

    def __post_init__(self) -> None:
        if not self.lanes or len(self.lanes) != len(self.fingers):
            raise ValueError("rhythm lanes and fingers must be the same non-zero length")
        if len(set(self.fingers)) != len(self.fingers):
            raise ValueError("each lane needs its own finger")


class RhythmScheme:
    """Timed lane taps with a finger per lane, so simultaneous notes never collide (FR-13.3)."""

    name = "rhythm_multitouch"

    def __init__(self, injector, config: RhythmConfig | None = None) -> None:
        self._injector = injector
        self.config = config or RhythmConfig()

    @property
    def pinned_pointers(self) -> tuple[int, ...]:
        return tuple(self.config.fingers)

    def hits(self, notes, *, persona=None, rng=None) -> list[tuple[float, float, int]]:
        """Play `(t_ms, lane)` notes; returns `(actual_t_ms, planned_t_ms, finger)` per note."""
        import random

        rng = rng or random.Random(0)
        played = []
        for planned, lane in sorted(notes, key=lambda item: (item[0], item[1])):
            if lane < 0 or lane >= len(self.config.lanes):
                raise ValueError(f"lane {lane} outside 0..{len(self.config.lanes) - 1}")
            jitter = (
                rng.gauss(0.0, persona.timing_sigma_ms)
                if persona is not None and persona.timing_sigma_ms > 0
                else 0.0
            )
            when = max(0.0, float(planned) + jitter)
            x, y = self.config.lanes[lane]
            finger = self.config.fingers[lane]
            self._injector.tap(x, y, self.config.hold_ms, pointer_id=finger)
            played.append((when, float(planned), finger))
        return played

    def close(self) -> None:
        self._injector.release_all()


@dataclass(frozen=True)
class TiltConfig:
    max_deg: float = 30.0
    deadzone_deg: float = 1.5

    def __post_init__(self) -> None:
        if self.max_deg <= 0:
            raise ValueError("max_deg must be > 0")
        if not 0.0 <= self.deadzone_deg < self.max_deg:
            raise ValueError("deadzone_deg must be in [0, max_deg)")


class TiltSteerScheme:
    """Sensor steering with human smoothing, noise and a deadzone (FR-13.8).

    `send` receives an angle in degrees. The desired turn rate (-1..1) maps to an angle, an exponential
    moving average models the wrist's lag, and the persona's noise rides on top. With the `optimal`
    persona (zero smoothing, zero noise) the sample reaches the target immediately.
    """

    name = "tilt_steer"

    def __init__(self, send, *, persona=None, rng=None, config: TiltConfig | None = None) -> None:
        import random

        self._send = send
        self.persona = persona
        self.rng = rng or random.Random(0)
        self.config = config or TiltConfig()
        self._angle = 0.0

    def steer(self, commands) -> list[float]:
        angles = []
        for command in commands:
            target = max(-1.0, min(1.0, float(command))) * self.config.max_deg
            smoothing = self.persona.tilt_smoothing if self.persona is not None else 0.0
            self._angle = smoothing * self._angle + (1.0 - smoothing) * target
            noise = (
                self.rng.gauss(0.0, self.persona.tilt_noise_deg)
                if self.persona is not None and self.persona.tilt_noise_deg > 0
                else 0.0
            )
            value = self._angle + noise
            if abs(value) < self.config.deadzone_deg:
                value = 0.0
            value = max(-self.config.max_deg, min(self.config.max_deg, value))
            self._send(value)
            angles.append(value)
        return angles

    def close(self) -> None:
        self._send(0.0)


def create_scheme(name: str, injector, config=None, *, send=None, persona=None):
    """Build a scheme by name, so a game profile can select one without code changes."""
    if name == "tap_only":
        return TapOnlyScheme(injector)
    if name == "dual_stick":
        if not isinstance(config, DualStickConfig):
            raise ValueError("dual_stick requires a DualStickConfig")
        return DualStickScheme(injector, config)
    if name == "swipe_lanes":
        if not isinstance(config, SwipeLanesConfig):
            raise ValueError("swipe_lanes requires a SwipeLanesConfig")
        return SwipeLanesScheme(injector, config)
    if name == "drag_merge":
        return DragMergeScheme(injector)
    if name == "rhythm_multitouch":
        return RhythmScheme(injector, config if isinstance(config, RhythmConfig) else None)
    if name == "tilt_steer":
        if send is None:
            raise ValueError("tilt_steer requires send=<callable>")
        return TiltSteerScheme(
            send,
            persona=persona,
            config=config if isinstance(config, TiltConfig) else None,
        )
    raise ValueError(
        f"unknown control scheme {name!r}; known: "
        "['drag_merge', 'dual_stick', 'rhythm_multitouch', 'swipe_lanes', 'tap_only', 'tilt_steer']"
    )
