"""Prompt composition, JSON extraction and the HTTP model adapter (FR-5.6)."""
from __future__ import annotations

import base64
import io
import json
import socket

import numpy as np
import pytest
from PIL import Image

from testerd.cognition.chat_model import (
    ChatConfig,
    HttpGroundingModel,
    ModelOutputError,
    ModelTransportError,
    encode_frame,
    extract_json,
)
from testerd.cognition.contract import GroundingContract
from testerd.cognition.prompts import build_messages
from testerd.cognition.semantic import SemanticTier
from testerd.cognition.stub_server import StubModelServer
from testerd.device.frames import Frame

MARKER = (0.25, 0.2)


def frame(width: int = 480, height: int = 270) -> Frame:
    pixels = np.zeros((height, width, 3), dtype=np.uint8)
    pixels[..., 1] = 120
    return Frame(
        index=0,
        seq=0,
        timestamp_us=0,
        width=width,
        height=height,
        channels=3,
        pixels=pixels,
        received_monotonic=0.0,
    )


def marker_json() -> str:
    return json.dumps(
        {
            "action": "tap",
            "target": {"x": MARKER[0], "y": MARKER[1], "label": "marker"},
            "confidence": 0.95,
        }
    )


def good_json() -> str:
    return json.dumps(
        {"action": "tap", "target": {"x": 0.5, "y": 0.5, "label": "continue"}, "confidence": 0.9}
    )


# -- JSON extraction ----------------------------------------------------------------------------

def test_extract_json_plain_fenced_and_prose_wrapped():
    assert extract_json('{"a": 1}') == {"a": 1}
    assert extract_json('```json\n{"a": 2}\n```') == {"a": 2}
    assert extract_json('```\n{"a": 3}\n```') == {"a": 3}
    assert extract_json('Sure! Here is the answer: {"a": 4} — hope it helps.') == {"a": 4}


def test_extract_json_handles_nesting_and_braces_inside_strings():
    text = 'prefix {"outer": {"inner": 1}, "note": "a brace } inside", "x": 2} suffix'
    assert extract_json(text) == {"outer": {"inner": 1}, "note": "a brace } inside", "x": 2}


def test_extract_json_takes_the_first_object():
    assert extract_json('{"first": true} {"second": false}') == {"first": True}


@pytest.mark.parametrize("text", ["", "no json here", "{unterminated", "```\nplain text\n```"])
def test_extract_json_rejects_non_json(text):
    with pytest.raises(ModelOutputError):
        extract_json(text)


# -- prompts ------------------------------------------------------------------------------------

def test_prompt_uses_the_contract_templates_and_survives_braces():
    contract = GroundingContract.generic()
    messages = build_messages(contract, "press play", labels=["Play", "Buy"])

    assert messages[0]["role"] == "system"
    assert "game-testing vision agent" in messages[0]["content"]
    user = messages[1]["content"][0]["text"]
    assert "press play" in user
    assert "Play, Buy" in user
    assert '{"action"' in user  # the template's JSON example is not treated as a placeholder


def test_repair_note_is_appended_only_on_repair():
    contract = GroundingContract.generic()
    plain = build_messages(contract, "x")[1]["content"][0]["text"]
    repair = build_messages(contract, "x", repair=True)[1]["content"][0]["text"]
    assert len(repair) > len(plain)
    assert "not valid JSON" in repair


def test_custom_contract_template_is_used_verbatim():
    contract = GroundingContract.from_dict(
        {
            "id": "custom",
            "prompt": {"system": "SYS", "user_template": "GOAL={goal} INTENT={intent} L={labels}"},
        }
    )
    messages = build_messages(contract, "tap start", goal="finish tutorial")
    assert messages[0]["content"] == "SYS"
    assert messages[1]["content"][0]["text"] == "GOAL=finish tutorial INTENT=tap start L=(none)"


# -- image encoding -----------------------------------------------------------------------------

def test_encode_frame_produces_a_decodable_png_data_url():
    url = encode_frame(frame())
    assert url.startswith("data:image/png;base64,")
    raw = base64.b64decode(url.split(",", 1)[1])
    image = Image.open(io.BytesIO(raw))
    assert image.size == (480, 270)
    assert image.format == "PNG"


def test_encode_frame_downscales_to_the_max_edge():
    url = encode_frame(frame(2000, 1000), max_edge=1280)
    raw = base64.b64decode(url.split(",", 1)[1])
    assert Image.open(io.BytesIO(raw)).size == (1280, 640)


# -- the adapter over real HTTP -----------------------------------------------------------------

def test_adapter_sends_contract_prompt_and_image():
    contract = GroundingContract.generic()
    with StubModelServer([good_json()]) as server:
        model = HttpGroundingModel(contract, ChatConfig(url=server.url, model="test-model"))
        payload = model.ground(frame(), "tap continue")

    assert payload["action"] == "tap"
    assert len(server.requests) == 1
    body = server.requests[0]["payload"]
    assert server.requests[0]["path"] == "/v1/chat/completions"
    assert body["model"] == "test-model"
    assert body["temperature"] == 0
    assert body["messages"][0]["role"] == "system"
    parts = body["messages"][1]["content"]
    assert parts[0]["type"] == "text" and "tap continue" in parts[0]["text"]
    assert parts[1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_adapter_sends_a_bearer_token_when_configured():
    with StubModelServer([good_json()]) as server:
        model = HttpGroundingModel(
            GroundingContract.generic(), ChatConfig(url=server.url, api_key="secret")
        )
        model.ground(frame(), "tap continue")
    assert server.requests[0]["headers"].get("Authorization") == "Bearer secret"


def test_adapter_reports_http_errors():
    with StubModelServer([good_json()], status=500) as server:
        model = HttpGroundingModel(GroundingContract.generic(), ChatConfig(url=server.url))
        with pytest.raises(ModelTransportError, match="http_500"):
            model.ground(frame(), "tap continue")


def test_adapter_reports_unreachable_servers():
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()

    model = HttpGroundingModel(
        GroundingContract.generic(),
        ChatConfig(url=f"http://127.0.0.1:{port}/v1/chat/completions", timeout_s=0.5),
    )
    with pytest.raises(ModelTransportError):
        model.ground(frame(), "tap continue")


def test_adapter_reports_non_json_content():
    with StubModelServer(["I cannot help with that."]) as server:
        model = HttpGroundingModel(GroundingContract.generic(), ChatConfig(url=server.url))
        with pytest.raises(ModelOutputError) as caught:
            model.ground(frame(), "tap continue")

    # The prose the model actually produced must survive into the error: a describer and a silent
    # model both fail, but only one of them said something.
    assert "model said" in str(caught.value)
    assert "I cannot help with that." in str(caught.value)


# -- end to end: HTTP → parse → tier → dispatch --------------------------------------------------

def test_tier_repairs_a_bad_answer_over_http_and_dispatches():
    responses = [marker_json(), "not json at all", good_json()]
    dispatched = []
    with StubModelServer(responses) as server:
        model = HttpGroundingModel(GroundingContract.generic(), ChatConfig(url=server.url))
        tier = SemanticTier(
            model,
            GroundingContract.generic(),
            dispatch=dispatched.append,
            probe_frame=frame(),
        )
        result = tier.run_once(frame(), "tap continue")

    assert result.dispatched
    assert result.attempts == 2
    assert len(dispatched) == 1
    assert len(server.requests) == 3  # probe, attempt, repair
    repair_text = server.requests[2]["payload"]["messages"][1]["content"][0]["text"]
    assert "not valid JSON" in repair_text


def test_tier_abstains_when_the_model_is_unreachable():
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()

    model = HttpGroundingModel(
        GroundingContract.generic(),
        ChatConfig(url=f"http://127.0.0.1:{port}/v1/chat/completions", timeout_s=0.5),
    )
    dispatched = []
    tier = SemanticTier(
        model, GroundingContract.generic(), dispatch=dispatched.append, probe_frame=frame()
    )
    result = tier.run_once(frame(), "tap continue")

    assert result.status == "abstained"
    assert result.reason == "contract_mismatch" or result.reason.startswith(("model_error", "probe_"))
    assert dispatched == []


def test_tier_refuses_a_forbidden_target_from_the_model():
    responses = [marker_json(), good_json().replace("continue", "purchase_confirm")]
    dispatched = []
    with StubModelServer(responses) as server:
        model = HttpGroundingModel(GroundingContract.generic(), ChatConfig(url=server.url))
        tier = SemanticTier(
            model,
            GroundingContract.generic(),
            dispatch=dispatched.append,
            probe_frame=frame(),
        )
        result = tier.run_once(frame(), "confirm purchase")

    assert result.status == "abstained"
    assert result.reason == "forbidden_target"
    assert dispatched == []



def test_the_prompt_example_is_actionable():
    """The prompt's own example must survive the parser, or the model copies something useless."""
    from types import SimpleNamespace

    from testerd.cognition.chat_model import extract_json
    from testerd.cognition.contract import GroundingContract
    from testerd.cognition.grounding import parse_output
    from testerd.cognition.prompts import build_user_prompt

    prompt = build_user_prompt(GroundingContract.generic(), "press start")

    assert '"tap|hold' not in prompt  # the enum is prose, not a value to parrot
    example = prompt.split("Example: ", 1)[1].strip()
    action = parse_output(
        extract_json(example),
        SimpleNamespace(width=480, height=270),
        "top_left",
        require_target=True,
    )
    assert action.kind == "tap"
    assert action.label == "start"

