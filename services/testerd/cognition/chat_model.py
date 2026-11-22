"""OpenAI-compatible chat adapter for a local vision model (FR-5.1, FR-5.6).

The adapter is deliberately thin: build the contract's prompt, attach the frame as a PNG data URL,
POST to `/v1/chat/completions`, and extract the JSON object from whatever prose the model wrapped it
in. Anything it cannot parse raises, and the tier treats that as a repair-then-abstain case — the
adapter never guesses.

Standard library only (`urllib`), so the harness gains no dependency to talk to llama.cpp, Ollama or
any other OpenAI-compatible server.
"""
from __future__ import annotations

import base64
import io
import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass

import numpy as np
from PIL import Image

from .grounding import ModelOutputError
from .prompts import build_messages, max_edge_px


class ModelError(RuntimeError):
    """Base class for adapter failures."""


class ModelTransportError(ModelError):
    """The server could not be reached, timed out, or answered with an HTTP error."""


_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def extract_json(text: str) -> dict:
    """Return the first JSON object in `text`, tolerating fences and prose."""
    if not isinstance(text, str) or not text.strip():
        raise ModelOutputError("empty_response")

    fenced = _FENCE.search(text)
    candidate_text = fenced.group(1) if fenced else text

    start = candidate_text.find("{")
    if start < 0:
        raise ModelOutputError("no_json_object")

    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(candidate_text)):
        char = candidate_text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                snippet = candidate_text[start : index + 1]
                try:
                    parsed = json.loads(snippet)
                except json.JSONDecodeError as exc:
                    raise ModelOutputError(f"invalid_json: {exc}") from exc
                if not isinstance(parsed, dict):
                    raise ModelOutputError("json_not_an_object")
                return parsed

    raise ModelOutputError("unterminated_json")


def encode_frame(frame, max_edge: int = 1280) -> str:
    """PNG data URL for a frame, downscaled so its longest edge is at most `max_edge`."""
    pixels = np.asarray(frame.pixels)
    if pixels.ndim == 3 and pixels.shape[2] == 1:
        pixels = pixels[..., 0]
    image = Image.fromarray(pixels.astype(np.uint8))
    longest = max(image.size)
    if longest > max_edge:
        scale = max_edge / float(longest)
        image = image.resize(
            (max(1, int(image.width * scale)), max(1, int(image.height * scale))),
            Image.BILINEAR,
        )
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


@dataclass
class ChatConfig:
    url: str = "http://127.0.0.1:8080/v1/chat/completions"
    model: str = "local"
    api_key: str | None = None
    timeout_s: float = 20.0
    max_tokens: int = 256
    temperature: float = 0.0


class HttpGroundingModel:
    """A `GroundingModel` over any OpenAI-compatible chat endpoint."""

    def __init__(self, contract, config: ChatConfig | None = None, *, opener=None) -> None:
        self.contract = contract
        self.config = config or ChatConfig()
        # A local model server must never be reached through the system proxy. `urllib` honours
        # HTTP_PROXY even for 127.0.0.1, which turns a loopback call into a connection to whatever
        # the proxy is — the same trap the gRPC channel hit (WinError 10054, not a model error).
        if opener is None:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({})).open
        self._open = opener
        self.calls = 0

    def _payload(self, frame, intent: str, repair: bool) -> dict:
        messages = build_messages(self.contract, intent, repair=repair)
        messages[1]["content"].append(
            {
                "type": "image_url",
                "image_url": {"url": encode_frame(frame, max_edge_px(self.contract))},
            }
        )
        return {
            "model": self.config.model,
            "temperature": self.config.temperature,
            "max_tokens": self.config.max_tokens,
            "messages": messages,
        }

    def ground(self, frame, intent: str, repair: bool = False) -> dict:
        body = json.dumps(self._payload(frame, intent, repair)).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"

        request = urllib.request.Request(
            self.config.url, data=body, headers=headers, method="POST"
        )
        self.calls += 1
        try:
            with self._open(request, timeout=self.config.timeout_s) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            try:
                detail = exc.read().decode("utf-8", "replace")[:200]
            except Exception:
                detail = ""
            raise ModelTransportError(f"http_{exc.code}: {detail}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ModelTransportError(f"unreachable: {exc}") from exc

        try:
            envelope = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ModelOutputError(f"bad_envelope: {exc}") from exc

        try:
            text = envelope["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ModelOutputError("missing_choices") from exc
        if isinstance(text, list):  # some servers return content parts
            text = "".join(
                part.get("text", "") for part in text if isinstance(part, dict)
            )
        if not isinstance(text, str):
            raise ModelOutputError("content_not_text")
        try:
            return extract_json(text)
        except ModelOutputError as exc:
            # Keep what the model actually said. "no JSON" from a silent model and "no JSON" from a
            # model that answered in prose are different failures, and only the snippet shows which.
            snippet = " ".join(text.split())[:160]
            raise ModelOutputError(f"{exc} (model said: {snippet!r})") from exc

