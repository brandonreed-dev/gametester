"""Prompt composition from the contract (FR-5.6).

The prompt is data: a family contract can change the wording without touching the adapter. Only three
placeholders are substituted — `{goal}`, `{intent}`, `{labels}` — by literal replacement, not
`str.format`, because the contract's user template contains a JSON example full of braces.

The enum is spelled out in prose and shown once in an example, never as a quoted placeholder inside the
JSON skeleton: a 2 B model copied `"action":"tap|hold|swipe|none"` back verbatim, which is valid JSON
and useless. The example itself must parse (`test_the_prompt_example_is_actionable`).
"""
from __future__ import annotations

DEFAULT_SYSTEM = (
    "You are a game-testing vision agent. You see one screenshot of an Android game. "
    "Ground the requested intent to a single on-screen target. "
    "Output JSON only. No prose, no markdown."
)
DEFAULT_USER = (
    "Goal: {goal}\n"
    "Intent: {intent}\n"
    "Visible labels (if any): {labels}\n"
    'Reply with one JSON object, no prose and no markdown.\n'
    '"action" must be exactly one of: tap, hold, swipe, none.\n'
    '"x" and "y" must be numbers between 0 and 1.\n'
    'Example: {"action":"tap","target":{"x":0.5,"y":0.5,"label":"start"},"confidence":0.9}'
)

REPAIR_NOTE = (
    "\n\nYour previous answer was not valid JSON for the required schema. "
    "Return ONLY the JSON object, with numeric x and y in [0, 1]."
)


def _template(contract, key: str, default: str) -> str:
    prompt = (contract.raw.get("prompt") or {}) if contract is not None else {}
    value = prompt.get(key)
    return value if isinstance(value, str) and value.strip() else default


def build_user_prompt(contract, intent: str, *, goal: str = "", labels=()) -> str:
    template = _template(contract, "user_template", DEFAULT_USER)
    label_text = ", ".join(str(label) for label in labels) if labels else "(none)"
    return (
        template.replace("{goal}", goal or intent)
        .replace("{intent}", intent)
        .replace("{labels}", label_text)
    )


def build_messages(contract, intent: str, *, goal: str = "", labels=(), repair: bool = False) -> list[dict]:
    """Chat messages in the OpenAI shape, before the image part is attached."""
    system = _template(contract, "system", DEFAULT_SYSTEM)
    user = build_user_prompt(contract, intent, goal=goal, labels=labels)
    if repair:
        user += REPAIR_NOTE
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": [{"type": "text", "text": user}]},
    ]


def max_edge_px(contract, default: int = 1280) -> int:
    settings = (contract.raw.get("input") or {}) if contract is not None else {}
    value = settings.get("max_edge_px", default)
    try:
        return max(64, int(value))
    except (TypeError, ValueError):
        return default
