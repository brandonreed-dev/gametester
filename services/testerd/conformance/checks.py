"""Executable conformance checks.

Every check is a pure function over a `Capture` (messages + frames + injected taps + vision
samples). That keeps the checklist testable without an emulator and lets the same suite run against
a recorded session later.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass, field

from ..device.frames import Frame
from ..metrics import percentile as _percentile
from ..telemetry.messages import TelemetryMessage

PROTOCOL_VERSION = 1


@dataclass(frozen=True)
class VisionSample:
    """A tracked position, timestamped on the host clock at receive."""

    t_ms: float
    x: float
    y: float


@dataclass(frozen=True)
class TapRecord:
    pointer: int
    x: float
    y: float
    sent_monotonic: float
    sent_epoch_ms: float


@dataclass
class Capture:
    messages: list[TelemetryMessage]
    frames: list[Frame] = field(default_factory=list)
    vision: list[VisionSample] = field(default_factory=list)
    taps: list[TapRecord] = field(default_factory=list)
    ingest_stats: dict = field(default_factory=dict)

    def of_type(self, message_type: str) -> list[TelemetryMessage]:
        return [message for message in self.messages if message.type == message_type]

    @property
    def states(self) -> list[TelemetryMessage]:
        return self.of_type("state")

    @property
    def capabilities(self) -> TelemetryMessage | None:
        for message in self.messages:
            if message.type == "capabilities":
                return message
        return None

    @property
    def display(self) -> tuple[int, int] | None:
        caps = self.capabilities
        return caps.display if caps is not None else None

    def measured_state_hz(self) -> float | None:
        states = self.states
        if len(states) < 2:
            return None
        stamps = [state.t_mono_ms for state in states if state.t_mono_ms is not None]
        if len(stamps) < 2 or stamps[-1] <= stamps[0]:
            return None
        return (len(stamps) - 1) * 1000.0 / (stamps[-1] - stamps[0])

    def screen_scale(self) -> float:
        """Capture pixels per guest pixel."""
        display = self.display
        if not display or not self.frames:
            return 1.0
        return self.frames[-1].width / float(display[0])


@dataclass
class Expectations:
    engine: str = "unity"
    variants: tuple[str, ...] = ("A", "B")
    state_hz: float = 30.0
    state_hz_tolerance: float = 0.25
    echo_latency_max_ms: float = 300.0
    vision_tolerance_px: float = 24.0
    vision_agreement_min: float = 0.90
    min_states: int = 10
    require_perf: bool = True
    require_marks: bool = True


@dataclass
class CheckResult:
    name: str
    ok: bool
    detail: str = ""
    severity: str = "error"

    def render(self) -> str:
        mark = "PASS" if self.ok else ("WARN" if self.severity == "warning" else "FAIL")
        suffix = f"  ({self.detail})" if self.detail else ""
        return f"[{mark}] {self.name}{suffix}"


@dataclass
class ConformanceReport:
    engine: str
    checks: list[CheckResult] = field(default_factory=list)
    stats: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return all(check.ok for check in self.checks if check.severity != "warning")

    def add(self, name: str, ok: bool, detail: str = "", severity: str = "error") -> None:
        self.checks.append(CheckResult(name, ok, detail, severity))

    def render(self) -> str:
        lines = [f"Conformance: {self.engine}"]
        lines.extend(check.render() for check in self.checks)
        lines.append("")
        passed = sum(1 for check in self.checks if check.ok)
        lines.append(f"{passed}/{len(self.checks)} checks passed — {'PASS' if self.ok else 'FAIL'}")
        return "\n".join(lines)

    def as_dict(self) -> dict:
        return {
            "engine": self.engine,
            "ok": self.ok,
            "passed": sum(1 for check in self.checks if check.ok),
            "total": len(self.checks),
            "checks": [
                {"name": c.name, "ok": c.ok, "severity": c.severity, "detail": c.detail}
                for c in self.checks
            ],
            "stats": self.stats,
        }


# -- checks ---------------------------------------------------------------------------


def check_handshake(capture: Capture, expectations: Expectations) -> CheckResult:
    hellos = capture.of_type("hello")
    if not hellos:
        return CheckResult("handshake", False, "no hello received")

    if len(hellos) > 1:
        return CheckResult("handshake", True, f"{len(hellos)} hello messages", "warning")

    hello = hellos[0]
    problems: list[str] = []

    if hello.protocol != PROTOCOL_VERSION:
        problems.append(f"protocol {hello.protocol} != {PROTOCOL_VERSION}")

    engine = str(hello.get("engine", ""))
    if engine != expectations.engine:
        problems.append(f"engine {engine!r} != {expectations.engine!r}")

    variant = str(hello.get("variant", ""))
    if expectations.variants and variant not in expectations.variants:
        problems.append(f"variant {variant!r} not in {list(expectations.variants)}")

    if not hello.get("build_id"):
        problems.append("missing build_id")

    if problems:
        return CheckResult("handshake", False, "; ".join(problems))

    return CheckResult(
        "handshake",
        True,
        f"engine={engine} variant={variant} build={hello.get('build_id')}",
    )


def check_capabilities(capture: Capture, expectations: Expectations) -> CheckResult:
    caps_list = capture.of_type("capabilities")
    if not caps_list:
        return CheckResult("capabilities", False, "no capabilities message")

    caps = caps_list[0]
    state_seen = False
    for message in capture.messages:
        if message is caps:
            if state_seen:
                return CheckResult("capabilities", False, "capabilities arrived after the first state")
            break
        if message.type == "state":
            state_seen = True

    required = ("entities", "ui_affordances", "frame_timing", "input_echo", "marks")
    missing = [name for name in required if name not in caps.data]
    if missing:
        return CheckResult("capabilities", False, f"missing {', '.join(missing)}")

    declared_hz = caps.get("state_hz")
    if not isinstance(declared_hz, (int, float)) or declared_hz <= 0:
        return CheckResult("capabilities", False, "state_hz missing or invalid")

    if len(caps_list) > 1:
        return CheckResult("capabilities", True, f"{len(caps_list)} capabilities messages", "warning")

    if caps.display is None:
        return CheckResult(
            "capabilities",
            True,
            "no display size declared; coordinate scaling falls back to 1.0",
            "warning",
        )

    return CheckResult(
        "capabilities",
        True,
        f"state_hz={declared_hz} display={caps.display[0]}x{caps.display[1]}",
    )


def check_state_rate(capture: Capture, expectations: Expectations) -> CheckResult:
    states = capture.states
    if len(states) < expectations.min_states:
        return CheckResult(
            "state rate",
            False,
            f"only {len(states)} states, need {expectations.min_states}",
        )

    stamps = [state.t_mono_ms for state in states if state.t_mono_ms is not None]
    if len(stamps) > 1 and any(b < a for a, b in zip(stamps, stamps[1:])):
        return CheckResult("state rate", False, "t_mono_ms is not monotonic")

    measured = capture.measured_state_hz()
    if measured is None:
        return CheckResult("state rate", False, "could not measure state rate")

    caps = capture.capabilities
    declared = (
        float(caps.get("state_hz"))
        if caps is not None and caps.get("state_hz")
        else expectations.state_hz
    )
    deviation = abs(measured - declared) / declared

    detail = f"measured {measured:.1f} Hz vs declared {declared:.0f} Hz ({deviation:.1%} off)"
    return CheckResult("state rate", deviation <= expectations.state_hz_tolerance, detail)


def check_state_shape(capture: Capture, expectations: Expectations) -> CheckResult:
    states = capture.states
    if not states:
        return CheckResult("state shape", False, "no state messages")

    caps = capture.capabilities
    max_entities = int(caps.get("max_entities", 64)) if caps is not None else 64

    problems: list[str] = []
    for state in states:
        if not state.get("scene"):
            problems.append(f"#{state.index} missing scene")
        player = state.get("player")
        if not isinstance(player, dict):
            problems.append(f"#{state.index} player not an object")
        else:
            pos = player.get("pos")
            if not (isinstance(pos, list) and len(pos) == 2):
                problems.append(f"#{state.index} player.pos invalid")
        entities = state.get("entities") or []
        if isinstance(entities, list) and len(entities) > max_entities:
            problems.append(f"#{state.index} {len(entities)} entities > max {max_entities}")
        if len(problems) >= 3:
            break

    if problems:
        return CheckResult("state shape", False, "; ".join(problems[:3]))

    return CheckResult("state shape", True, f"{len(states)} states")


def check_input_echo(capture: Capture, expectations: Expectations) -> CheckResult:
    if not capture.taps:
        return CheckResult("input echo", True, "no taps injected; skipped", "warning")

    echoes = capture.of_type("input_echo")
    if not echoes:
        return CheckResult("input echo", False, "no input_echo messages")

    latencies: list[float] = []
    problems: list[str] = []

    for tap in capture.taps:
        matching = [echo for echo in echoes if int(echo.get("pointer", -1)) == tap.pointer]
        down = [
            echo
            for echo in matching
            if echo.get("action") == "DOWN" and echo.received_epoch_ms >= tap.sent_epoch_ms - 10
        ]
        up = [
            echo
            for echo in matching
            if echo.get("action") == "UP" and echo.received_epoch_ms >= tap.sent_epoch_ms - 10
        ]

        if not down:
            problems.append(f"pointer {tap.pointer}: no DOWN echo")
            continue
        if not up:
            problems.append(f"pointer {tap.pointer}: no UP echo")

        latencies.append(down[0].received_epoch_ms - tap.sent_epoch_ms)

    if problems:
        return CheckResult("input echo", False, "; ".join(problems))

    worst = max(latencies)
    detail = (
        f"{len(latencies)} taps, p50 {_percentile(latencies, 50):.1f} ms, "
        f"p95 {_percentile(latencies, 95):.1f} ms, max {worst:.1f} ms"
    )
    return CheckResult("input echo", worst <= expectations.echo_latency_max_ms, detail)


def check_clock(capture: Capture, expectations: Expectations) -> CheckResult:
    hellos = capture.of_type("hello")
    if not hellos:
        return CheckResult("clock", False, "no hello")

    hello = hellos[0]
    clock = hello.get("clock")
    if not isinstance(clock, dict) or "uptime_ms" not in clock:
        return CheckResult("clock", False, "hello.clock.uptime_ms missing")

    problems: list[str] = []
    utc_ms = clock.get("utc_ms")
    if isinstance(utc_ms, (int, float)) and utc_ms > 0:
        skew = hello.received_epoch_ms - float(utc_ms)
        if abs(skew) > 5000.0:
            problems.append(f"device UTC differs from host by {skew / 1000.0:.1f} s")

    if capture.frames:
        stamps = [frame.timestamp_us for frame in capture.frames if frame.timestamp_us]
        if len(stamps) > 1 and any(b < a for a, b in zip(stamps, stamps[1:])):
            problems.append("frame timestamps are not monotonic")

    if problems:
        return CheckResult("clock", False, "; ".join(problems))

    detail = f"uptime={clock.get('uptime_ms')}ms"
    if capture.frames:
        detail += f", {len(capture.frames)} frame timestamps"
    return CheckResult("clock", True, detail)


def check_perf(capture: Capture, expectations: Expectations) -> CheckResult:
    if not expectations.require_perf:
        return CheckResult("perf", True, "not required", "warning")

    perf = capture.of_type("perf")
    if len(perf) < 2:
        return CheckResult("perf", False, f"only {len(perf)} perf messages")

    span_s = (perf[-1].received_epoch_ms - perf[0].received_epoch_ms) / 1000.0
    rate = (len(perf) - 1) / span_s if span_s > 0 else 0.0

    bad_frames = [
        message.get("frame_ms")
        for message in perf
        if not isinstance(message.get("frame_ms"), (int, float))
        or not 0 < float(message.get("frame_ms")) <= 1000.0
    ]
    if bad_frames:
        return CheckResult("perf", False, f"{len(bad_frames)} invalid frame_ms values")

    ok = 0.5 <= rate <= 1.5
    return CheckResult("perf", ok, f"{len(perf)} messages at {rate:.2f} Hz")


def check_marks(capture: Capture, expectations: Expectations) -> CheckResult:
    caps = capture.capabilities
    if not expectations.require_marks or caps is None or not caps.get("marks"):
        return CheckResult("marks", True, "not required", "warning")

    marks = capture.of_type("mark")
    if not marks:
        return CheckResult("marks", False, "capability declared but no marks received")

    labels = sorted({str(mark.get("label")) for mark in marks})[:3]
    return CheckResult("marks", True, f"{len(marks)} marks, e.g. {labels}")


def check_vision_agreement(capture: Capture, expectations: Expectations) -> CheckResult:
    if not capture.vision:
        return CheckResult("vision agreement", True, "no vision samples; skipped", "warning")

    states = [state for state in capture.states if isinstance(state.get("player"), dict)]
    if not states:
        return CheckResult("vision agreement", False, "no states to compare against")

    scale = capture.screen_scale()
    errors: list[float] = []

    for sample in capture.vision:
        nearest = min(states, key=lambda state: abs(state.received_epoch_ms - sample.t_ms))
        if abs(nearest.received_epoch_ms - sample.t_ms) > 150.0:
            continue

        position = nearest.get("player", {}).get("pos")
        if not (isinstance(position, list) and len(position) == 2):
            continue

        guest_x = sample.x / scale
        guest_y = sample.y / scale
        errors.append(((guest_x - position[0]) ** 2 + (guest_y - position[1]) ** 2) ** 0.5)

    if not errors:
        return CheckResult("vision agreement", True, "no time-aligned pairs", "warning")

    within = sum(1 for error in errors if error <= expectations.vision_tolerance_px)
    agreement = within / len(errors)
    median = _percentile(errors, 50)

    detail = (
        f"{agreement:.1%} within {expectations.vision_tolerance_px:.0f} px, "
        f"median error {median:.1f} px, n={len(errors)}, scale={scale:.2f}"
    )
    return CheckResult(
        "vision agreement",
        agreement >= expectations.vision_agreement_min,
        detail,
    )


def check_ingest_health(capture: Capture, expectations: Expectations) -> CheckResult:
    stats = capture.ingest_stats or {}
    if not stats:
        return CheckResult("ingest health", True, "no ingest stats; skipped", "warning")

    parse_errors = int(stats.get("parse_errors", 0))
    invalid = int(stats.get("invalid_messages", 0))
    if parse_errors or invalid:
        return CheckResult("ingest health", False, f"parse errors={parse_errors}, invalid={invalid}")

    return CheckResult("ingest health", True, f"{stats.get('messages', 0)} messages")


def run_checks(capture: Capture, expectations: Expectations | None = None) -> ConformanceReport:
    active = expectations or Expectations()
    report = ConformanceReport(engine=active.engine)

    for check in (
        check_handshake,
        check_capabilities,
        check_clock,
        check_state_rate,
        check_state_shape,
        check_input_echo,
        check_perf,
        check_marks,
        check_vision_agreement,
        check_ingest_health,
    ):
        report.checks.append(check(capture, active))

    report.stats = {
        "messages": len(capture.messages),
        "frames": len(capture.frames),
        "states": len(capture.states),
        "taps": len(capture.taps),
        "vision": len(capture.vision),
        "screen_scale": round(capture.screen_scale(), 4),
    }
    return report
