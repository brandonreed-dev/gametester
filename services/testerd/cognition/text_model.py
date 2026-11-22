"""Text-only structured-output adapter (router and planner roles).

Same transport rules as the other adapters — standard library, loopback bypasses `HTTP_PROXY`,
transport failures raise — but no image and no coordinates: the caller gets the model's raw text and
the bench decides whether it satisfies the schema.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass

from .chat_model import ChatConfig, ModelOutputError, ModelTransportError
from .text_prompts import TEXT_SYSTEM


@dataclass(frozen=True)
class TextCompletion:
    """What a chat endpoint actually returned: the answer, and the thinking it may hide behind.

    Reasoning models put their chain of thought in `reasoning_content` and leave `content` empty
    until they are done. Without this, a model that is *still thinking* is indistinguishable from a
    model that answered nothing — LFM3 and tev1 were both scored as `empty_response` for that reason.
    """

    text: str
    reasoning: str = ""
    finish_reason: str | None = None


class HttpTextModel:
    def __init__(self, config: ChatConfig | None = None, *, opener=None) -> None:
        self.config = config or ChatConfig(max_tokens=192)
        if opener is None:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({})).open
        self._open = opener
        self.calls = 0

    def complete(self, prompt: str) -> str:
        return self.complete_with_meta(prompt).text

    def complete_with_meta(self, prompt: str) -> TextCompletion:
        payload = {
            "model": self.config.model,
            "temperature": 0.0,
            "max_tokens": self.config.max_tokens,
            "messages": [
                {"role": "system", "content": TEXT_SYSTEM},
                {"role": "user", "content": prompt},
            ],
        }
        body = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"

        request = urllib.request.Request(self.config.url, data=body, headers=headers, method="POST")
        self.calls += 1
        try:
            with self._open(request, timeout=self.config.timeout_s) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            try:
                detail = exc.read().decode("utf-8", "replace")[:200]
            except Exception:  # noqa: BLE001 - body is diagnostic only
                detail = ""
            raise ModelTransportError(f"http_{exc.code}: {detail}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ModelTransportError(f"unreachable: {exc}") from exc

        try:
            envelope = json.loads(raw.decode("utf-8"))
            choice = envelope["choices"][0]
            message = choice["message"]
            text = message["content"]
            reasoning = message.get("reasoning_content") or ""
            finish_reason = choice.get("finish_reason")
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
            raise ModelOutputError(f"bad_envelope: {exc}") from exc
        if isinstance(text, list):
            text = "".join(part.get("text", "") for part in text if isinstance(part, dict))
        if not isinstance(text, str):
            raise ModelOutputError("content_not_text")
        if not isinstance(reasoning, str):
            reasoning = ""
        return TextCompletion(text.strip(), reasoning.strip(), finish_reason)
