"""Goal verification (FR-6.1): what "done" means, as data.

A verify spec is a small dict from the profile:

    {event: level_complete, level: level_01}   # telemetry event with field matches
    {vision: level_1_hud}                      # current state-graph node label
    {all: [...]} / {any: [...]}                # composites

`vision` here means "the current state node is this label". That is the state graph's judgement, not
a VLM oracle — the oracle layer (FR-9.3) replaces it with a grounded check when P5 lands. Keeping the
same spec shape means the profile does not change when it does.
"""
from __future__ import annotations

from dataclasses import dataclass, field


class VerifyError(ValueError):
    """The verify spec is not something this engine can evaluate."""


@dataclass(frozen=True)
class Event:
    name: str
    fields: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Observation:
    state: str | None = None
    events: tuple[Event, ...] = ()
    labels: tuple[str, ...] = ()

    def has_event(self, name: str, **fields) -> bool:
        for event in self.events:
            if event.name != name:
                continue
            if all(event.fields.get(key) == value for key, value in fields.items()):
                return True
        return False


def validate_spec(spec) -> None:
    """Fail fast on a malformed spec, naming the key that is wrong."""
    if not isinstance(spec, dict) or not spec:
        raise VerifyError("verify must be a non-empty mapping")

    if "event" in spec:
        if not isinstance(spec["event"], str) or not spec["event"]:
            raise VerifyError("verify.event must be a non-empty string")
        return
    if "vision" in spec:
        if not isinstance(spec["vision"], str) or not spec["vision"]:
            raise VerifyError("verify.vision must be a non-empty string")
        return
    for combinator in ("all", "any"):
        if combinator in spec:
            children = spec[combinator]
            if not isinstance(children, (list, tuple)) or not children:
                raise VerifyError(f"verify.{combinator} must be a non-empty list")
            for index, child in enumerate(children):
                try:
                    validate_spec(child)
                except VerifyError as exc:
                    raise VerifyError(f"verify.{combinator}[{index}]: {exc}") from exc
            return

    raise VerifyError(f"unknown verify kind: {sorted(spec)}")


def verify(spec: dict, observation: Observation) -> bool:
    validate_spec(spec)

    if "event" in spec:
        name = spec["event"]
        fields = {key: value for key, value in spec.items() if key != "event"}
        return observation.has_event(name, **fields)

    if "vision" in spec:
        target = spec["vision"]
        return observation.state == target or target in observation.labels

    if "all" in spec:
        return all(verify(child, observation) for child in spec["all"])
    return any(verify(child, observation) for child in spec["any"])
