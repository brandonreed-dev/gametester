"""llama.cpp runtime: command line, health gate, identity, process lifecycle (FR-12.7)."""
from __future__ import annotations

import io
import json
import struct
import subprocess
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from testerd.registry.bundles import BASE, INCOMPLETE, Bundle
from testerd.runtime.fake import FakeClock
from testerd.runtime.llama_cpp import (
    BundleNotServable,
    LlamaCppConfig,
    LlamaCppRuntime,
    locator_from_bundles,
)
from testerd.runtime.swap import Slot, SwapPolicy


class FakeProcess:
    def __init__(self, exit_code=None, *, stubborn: bool = False) -> None:
        self.exit_code = exit_code
        self.stubborn = stubborn
        self.terminated = 0
        self.killed = 0

    def poll(self):
        return self.exit_code

    def terminate(self):
        self.terminated += 1
        if not self.stubborn and self.exit_code is None:
            self.exit_code = 0

    def kill(self):
        self.killed += 1
        self.exit_code = -9

    def wait(self, timeout=None):
        if self.exit_code is None:
            raise subprocess.TimeoutExpired("llama-server", timeout)
        return self.exit_code


class FakeResponse:
    def __init__(self, status: int, payload: dict) -> None:
        self.status = status
        self._body = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def routes_opener(routes: dict[str, tuple[int, dict]]):
    calls: list[tuple[str, float | None]] = []

    def open_(url, timeout=None):
        calls.append((url, timeout))
        status, payload = routes.get(url, (0, {}))
        if status == 0:
            raise urllib.error.URLError("connection refused")
        if status >= 400:
            raise urllib.error.HTTPError(
                url, status, "error", {}, io.BytesIO(json.dumps(payload).encode())
            )
        return FakeResponse(status, payload)

    return open_, calls


def runtime(tmp_path: Path, *, process=None, routes=None, **config_kwargs):
    base = tmp_path / "base.gguf"
    base.touch()
    projector = tmp_path / "mmproj-base.gguf"
    projector.touch()

    def locate(alias):
        return base, projector if alias == "vision" else None, None

    launched: list[list[str]] = []

    def launcher(args):
        launched.append(args)
        return process if process is not None else FakeProcess()

    opener, calls = routes_opener(routes or {})
    subject = LlamaCppRuntime(
        LlamaCppConfig(**config_kwargs), locate, launcher=launcher, opener=opener
    )
    return subject, launched, calls


def test_command_for_a_plain_bundle(tmp_path):
    base = tmp_path / "base.gguf"
    config = LlamaCppConfig(port=8081, ctx_size=4096, gpu_layers=0)

    assert config.command(base) == [
        "llama-server",
        "--model",
        str(base),
        "--host",
        "127.0.0.1",
        "--port",
        "8081",
        "--ctx-size",
        "4096",
        "--n-gpu-layers",
        "0",
        "--no-webui",
    ]


def test_command_carries_projector_draft_threads_and_extra_args(tmp_path):
    base = tmp_path / "b.gguf"
    projector = tmp_path / "mmproj.gguf"
    draft = tmp_path / "draft.gguf"
    config = LlamaCppConfig(threads=8, extra_args=("--flash-attn",), no_webui=False)
    command = config.command(base, projector, draft)

    assert command[command.index("--mmproj") + 1] == str(projector)
    assert command[command.index("--model-draft") + 1] == str(draft)
    assert command[command.index("--threads") + 1] == "8"
    assert command[-1] == "--flash-attn"
    assert "--no-webui" not in command


def test_start_launches_the_located_bundle(tmp_path):
    subject, launched, _ = runtime(tmp_path)
    subject.start("vision")

    assert len(launched) == 1
    assert subject.command is not None and str(tmp_path / "base.gguf") in subject.command
    assert "--mmproj" in subject.command
    assert subject.bundle == "vision"


def test_start_twice_is_refused(tmp_path):
    subject, _, _ = runtime(tmp_path)
    subject.start("plain")

    with pytest.raises(RuntimeError, match="stop"):
        subject.start("plain")


def test_an_incomplete_bundle_is_not_servable():
    locate = locator_from_bundles({"broken": Bundle("broken", INCOMPLETE, reason="no projector")})

    with pytest.raises(BundleNotServable, match="incomplete_bundle"):
        locate("broken")
    with pytest.raises(BundleNotServable, match="no bundle"):
        locate("missing")


def test_a_complete_bundle_resolves_to_its_paths(tmp_path):
    base = tmp_path / "b.gguf"
    projector = tmp_path / "mmproj.gguf"
    locate = locator_from_bundles({"ok": Bundle("ok", BASE, base=base, projector=projector)})

    assert locate("ok") == (base, projector, None)


def test_health_requires_ok(tmp_path):
    subject, _, _ = runtime(
        tmp_path, routes={"http://127.0.0.1:8080/health": (200, {"status": "ok"})}
    )
    subject.start("plain")
    assert subject.healthy()


@pytest.mark.parametrize(
    "answer",
    [(200, {"status": "loading model"}), (503, {"error": "loading"}), (0, {})],
)
def test_health_is_false_while_loading_or_unreachable(tmp_path, answer):
    subject, _, _ = runtime(tmp_path, routes={"http://127.0.0.1:8080/health": answer})
    subject.start("plain")
    assert not subject.healthy()


def test_identity_prefers_the_alias_then_the_path(tmp_path):
    subject, _, _ = runtime(
        tmp_path, routes={"http://127.0.0.1:8080/props": (200, {"model_alias": "qwen3-vl-4b"})}
    )
    subject.start("plain")
    assert subject.identity() == "qwen3-vl-4b"

    # llama-server defaults `model_alias` to the model path, so a path-shaped alias is a name too.
    subject, _, _ = runtime(
        tmp_path,
        routes={"http://127.0.0.1:8080/props": (200, {"model_alias": r"C:\models\qwen3-vl-4b.gguf"})},
    )
    subject.start("plain")
    assert subject.identity() == "qwen3-vl-4b"

    subject, _, _ = runtime(
        tmp_path, routes={"http://127.0.0.1:8080/props": (200, {"model_path": "/m/qwen3-vl-9b.gguf"})}
    )
    subject.start("plain")
    assert subject.identity() == "qwen3-vl-9b"

    subject, _, _ = runtime(tmp_path, routes={"http://127.0.0.1:8080/props": (404, {})})
    subject.start("plain")
    assert subject.identity() is None


def test_failure_reports_the_exit_code(tmp_path):
    process = FakeProcess()
    subject, _, _ = runtime(tmp_path, process=process)
    subject.start("plain")
    assert subject.failure() is None

    process.exit_code = 3
    assert subject.failure() == "llama-server exited with code 3"


def test_stop_terminates_and_clears_the_slot(tmp_path):
    process = FakeProcess()
    subject, _, _ = runtime(tmp_path, process=process)
    subject.start("plain")
    subject.stop()

    assert process.terminated == 1 and process.killed == 0
    assert subject.process is None and subject.bundle is None
    subject.stop()  # idempotent


def test_stop_kills_a_process_that_ignores_terminate(tmp_path):
    process = FakeProcess(stubborn=True)
    subject, _, _ = runtime(tmp_path, process=process)
    subject.start("plain")
    subject.stop()

    assert process.terminated == 1 and process.killed == 1


def test_stop_does_not_signal_an_exited_process(tmp_path):
    subject, _, _ = runtime(tmp_path, process=FakeProcess(exit_code=1))
    subject.start("plain")
    subject.stop()
    assert subject.process is None


def test_probes_ignore_the_system_proxy(tmp_path, monkeypatch):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - stdlib naming
            payload = {"/health": {"status": "ok"}, "/props": {"model_alias": "qwen3-vl-4b"}}.get(
                self.path
            )
            if payload is None:
                self.send_error(404)
                return
            body = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
    try:
        base = tmp_path / "b.gguf"
        base.touch()
        subject = LlamaCppRuntime(
            LlamaCppConfig(port=server.server_address[1]),  # default opener: the real urllib one
            lambda alias: (base, None, None),
            launcher=lambda args: FakeProcess(),
        )
        subject.start("plain")
        assert subject.healthy()
        assert subject.identity() == "qwen3-vl-4b"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_a_crashed_server_rolls_back_without_waiting_for_the_timeout(tmp_path):
    base = tmp_path / "b.gguf"
    base.touch()
    codes = iter([None, 2, None])
    launched: list[list[str]] = []

    def launcher(args):
        launched.append(args)
        return FakeProcess(exit_code=next(codes))

    opener, _ = routes_opener({"http://127.0.0.1:8080/health": (200, {"status": "ok"})})
    clock = FakeClock()
    process_slot = Slot(
        LlamaCppRuntime(
            LlamaCppConfig(), lambda alias: (base, None, None), launcher=launcher, opener=opener
        ),
        SwapPolicy(health_timeout_s=30.0),
        clock=clock,
        sleeper=clock.sleep,
    )

    assert process_slot.swap("first").status == "swapped"
    result = process_slot.swap("second")

    assert result.status == "rolled_back"
    assert "exited with code 2" in result.reason
    assert process_slot.bundle == "first"
    assert result.elapsed_s < 5.0  # not the 30 s health timeout
    assert len(launched) == 3


def _empty_gguf(path: Path, *, metadata=None, big_endian: bool = False) -> None:
    e = ">" if big_endian else "<"

    def string(text: str) -> bytes:
        data = text.encode("utf-8")
        return struct.pack(e + "Q", len(data)) + data

    metadata = metadata or {}
    out = bytearray(b"GGUF")
    out += struct.pack(e + "I", 3) + struct.pack(e + "Q", 0) + struct.pack(e + "Q", len(metadata))
    for key, value in metadata.items():
        out += string(key) + struct.pack(e + "I", 8) + string(value)
    out += b"\x00" * 64
    path.write_bytes(bytes(out))


def test_command_records_a_log_file_when_asked(tmp_path):
    base = tmp_path / "b.gguf"
    log = tmp_path / "server.log"
    config = LlamaCppConfig(log_file=log)

    command = config.command(base)

    assert command[command.index("--log-file") + 1] == str(log)


def test_runtime_plan_warns_about_a_big_endian_bundle(tmp_path, capsys):
    from testerd.cli import main

    gguf = tmp_path / "Big-Endian-Q4_K_M.gguf"
    _empty_gguf(gguf, metadata={"general.architecture": "granite"}, big_endian=True)

    assert main(["runtime-plan", "--models", str(tmp_path)]) == 0
    assert "big-endian GGUF" in capsys.readouterr().out


def test_runtime_plan_prints_the_command_it_would_run(tmp_path, capsys):
    from testerd.cli import main

    _empty_gguf(tmp_path / "qwen3-vl-4b.gguf")
    _empty_gguf(tmp_path / "mmproj-qwen3-vl-4b.gguf")

    assert main(["runtime-plan", "--models", str(tmp_path), "--port", "9001"]) == 0

    output = capsys.readouterr().out
    assert "llama-server" in output
    assert "--mmproj" in output
    assert "9001" in output
    assert "qwen3-vl-4b" in output


def test_runtime_plan_rejects_an_unknown_alias(tmp_path, capsys):
    from testerd.cli import main

    _empty_gguf(tmp_path / "qwen3-vl-4b.gguf")

    assert main(["runtime-plan", "--models", str(tmp_path), "--alias", "nope"]) == 1
    assert "no servable bundle" in capsys.readouterr().out


def test_runtime_plan_rejects_a_missing_directory(tmp_path):
    from testerd.cli import main

    assert main(["runtime-plan", "--models", str(tmp_path / "missing")]) == 2
