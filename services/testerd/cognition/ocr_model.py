"""OCR adapter: one image in, plain text out (FR-12.10's OCR metric).

Deliberately *not* `HttpGroundingModel`: grounding asks for JSON with coordinates, OCR asks for text.
A model that transcribes well and grounds badly (or the reverse) is a fact the bench needs to see, so
the two paths are separate down to the prompt.

Same transport rules as the grounding adapter: standard library, loopback bypasses `HTTP_PROXY`
unconditionally, and a transport failure raises instead of returning an empty string that would score
as "read nothing".
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

from .chat_model import ModelOutputError, ModelTransportError, encode_frame
from .prompts import max_edge_px

OCR_SYSTEM = (
    "You are an OCR engine. Transcribe every line of text visible in the image exactly as written. "
    "Output only the transcription, one line per text line, no commentary, no markdown."
)
OCR_PROMPT = "Transcribe the text in this image."


class HttpOcrModel:
    def __init__(self, config=None, *, opener=None) -> None:
        from .chat_model import ChatConfig

        self.config = config or ChatConfig(max_tokens=256)
        if opener is None:
            # A local model server must never be reached through the system proxy.
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({})).open
        self._open = opener
        self.calls = 0

    def transcribe(self, frame) -> str:
        payload = {
            "model": self.config.model,
            "temperature": 0.0,
            "max_tokens": self.config.max_tokens,
            "messages": [
                {"role": "system", "content": OCR_SYSTEM},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": OCR_PROMPT},
                        {
                            "type": "image_url",
                            "image_url": {"url": encode_frame(frame, max(1280, max_edge_px(None)))},
                        },
                    ],
                },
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
            except Exception:  # noqa: BLE001 - the body is diagnostic only
                detail = ""
            raise ModelTransportError(f"http_{exc.code}: {detail}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ModelTransportError(f"unreachable: {exc}") from exc

        try:
            envelope = json.loads(raw.decode("utf-8"))
            text = envelope["choices"][0]["message"]["content"]
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
            raise ModelOutputError(f"bad_envelope: {exc}") from exc
        if isinstance(text, list):  # content parts
            text = "".join(part.get("text", "") for part in text if isinstance(part, dict))
        if not isinstance(text, str):
            raise ModelOutputError("content_not_text")
        return text.strip()
