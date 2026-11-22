"""In-process OpenAI-compatible stub: for tests and `testerd model-probe --stub`.

It is a stub, not a model: it replays scripted assistant messages over real HTTP so the adapter,
prompt composition, image encoding and JSON extraction are exercised end to end without a runtime.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DEFAULT_RESPONSE = (
    '```json\n{"action":"tap","target":{"x":0.5,"y":0.5,"label":"continue"},"confidence":0.9}\n```'
)


class StubModelServer:
    def __init__(self, responses=None, status: int = 200) -> None:
        self.responses = list(responses) if responses else [DEFAULT_RESPONSE]
        self.status = int(status)
        self.requests: list[dict] = []
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        if self._server is None:
            raise RuntimeError("server is not running")
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}/v1/chat/completions"

    def start(self) -> "StubModelServer":
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 - stdlib naming
                length = int(self.headers.get("Content-Length", 0) or 0)
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    payload = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    payload = {}
                outer.requests.append(
                    {"path": self.path, "headers": dict(self.headers), "payload": payload}
                )
                index = min(len(outer.requests) - 1, len(outer.responses) - 1)
                content = outer.responses[index]
                body = json.dumps(
                    {"choices": [{"message": {"role": "assistant", "content": content}}]}
                ).encode("utf-8")
                self.send_response(outer.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args) -> None:  # silence the default stderr logger
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        )
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            self._thread = None

    def __enter__(self) -> "StubModelServer":
        return self.start()

    def __exit__(self, *exc_info: object) -> None:
        self.stop()
