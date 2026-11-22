"""Protocol v1 message model and lightweight validation.

Full JSON-Schema validation at 30 Hz would cost more than the messages themselves, so ingest does
cheap structural checks (known type, protocol, required fields, a few value shapes) and leaves the
strict schema to the conformance suite.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable

PROTOCOL_VERSION = 1

KNOWN_TYPES = (
    "hello",
    "capabilities",
    "state",
    "perf",
    "event",
    "mark",
    "input_echo",
    "assert",
    "bye",
)

REQUIRED_FIELDS: dict[str, tuple[str, ...]] = {
    "hello": ("engine", "build_id", "variant", "clock"),
    "capabilities": ("entities", "ui_affordances", "frame_timing", "input_echo", "marks"),
    "state": ("t_mono_ms", "scene", "player"),
    "perf": ("frame_ms",),
    "event": ("ev",),
    "mark": ("label", "t_mono_ms"),
    "input_echo": ("ev", "event_time_ms"),
    "assert": ("id", "ok"),
    "bye": (),
}

TOUCH_ACTIONS = ("DOWN", "MOVE", "UP", "CANCEL")


@dataclass
class TelemetryMessage:
    type: str
    data: dict[str, Any]
    received_monotonic: float
    received_epoch_ms: float
    index: int = 0

    @property
    def protocol(self) -> int:
        return int(self.data.get("protocol", 0) or 0)

    @property
    def schema(self) -> str:
        return str(self.data.get("schema", ""))

    @property
    def t_mono_ms(self) -> float | None:
        value = self.data.get("t_mono_ms")
        return float(value) if isinstance(value, (int, float)) else None

    @property
    def display(self) -> tuple[int, int] | None:
        """Guest display size, if the capabilities message declared one."""
        size = self.data.get("display")
        if not isinstance(size, dict):
            return None
        width = size.get("width")
        height = size.get("height")
        if isinstance(width, int) and isinstance(height, int) and width > 0 and height > 0:
            return width, height
        return None

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def validate(self) -> list[str]:
        problems: list[str] = []

        if self.type not in KNOWN_TYPES:
            problems.append(f"unknown type {self.type!r}")
            return problems

        protocol = self.protocol
        if protocol != PROTOCOL_VERSION:
            problems.append(f"unsupported protocol {protocol}")

        for field in REQUIRED_FIELDS[self.type]:
            if field not in self.data:
                problems.append(f"missing field {field!r}")

        if self.type == "state":
            player = self.data.get("player")
            if not isinstance(player, dict):
                problems.append("player is not an object")
            else:
                pos = player.get("pos")
                if not (isinstance(pos, list) and len(pos) == 2):
                    problems.append("player.pos must be [x, y]")

        if self.type == "input_echo":
            action = self.data.get("action")
            if action is not None and action not in TOUCH_ACTIONS:
                problems.append(f"unknown input action {action!r}")

        if self.type == "assert" and not isinstance(self.data.get("ok"), bool):
            problems.append("assert.ok must be a boolean")

        if self.type == "capabilities" and self.display is None:
            # Optional, but if present it must be well formed.
            if "display" in self.data:
                problems.append("display must be {width:int, height:int}")

        return problems


def parse(
    raw: bytes | str,
    received_monotonic: float,
    received_epoch_ms: float,
    index: int = 0,
) -> TelemetryMessage:
    text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
    text = text.strip()
    if not text:
        raise ValueError("empty message")

    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("message is not a JSON object")

    message_type = data.get("type")
    if not isinstance(message_type, str):
        raise ValueError("message has no type")

    return TelemetryMessage(
        type=message_type,
        data=data,
        received_monotonic=received_monotonic,
        received_epoch_ms=received_epoch_ms,
        index=index,
    )


def from_json_line(line: str) -> dict[str, Any]:
    data = json.loads(line)
    if not isinstance(data, dict):
        raise ValueError("message is not an object")
    return data


def filter_type(messages: list[TelemetryMessage], message_type: str) -> list[TelemetryMessage]:
    return [message for message in messages if message.type == message_type]


def first(messages: list[TelemetryMessage], message_type: str) -> TelemetryMessage | None:
    for message in messages:
        if message.type == message_type:
            return message
    return None


def find(
    messages: list[TelemetryMessage],
    message_type: str,
    predicate: Callable[[TelemetryMessage], bool],
) -> TelemetryMessage | None:
    for message in messages:
        if message.type == message_type and predicate(message):
            return message
    return None
