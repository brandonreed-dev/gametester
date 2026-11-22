"""Embeddings bench: retrieval quality, and the client that has to reach a loopback server."""
from __future__ import annotations

import json
import math
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from testerd.bench.embeddings import (
    STATES,
    EmbeddingConfig,
    EmbeddingError,
    EmbeddingRunner,
    HttpEmbeddingModel,
    corpus_items,
)
from testerd.runtime.measurements import candidates_from
from testerd.runtime.resolver import SlotResolver

WORDS = sorted({w.lower().strip(".,:;") for texts in STATES.values() for t in texts for w in t.split()})
INDEX = {word: index for index, word in enumerate(WORDS)}


def bag_of_words(text: str) -> list[float]:
    vector = [0.0] * len(WORDS)
    for word in text.lower().replace(",", " ").replace(":", " ").split():
        if word in INDEX:
            vector[INDEX[word]] += 1.0
    norm = math.sqrt(sum(value * value for value in vector)) or 1.0
    return [value / norm for value in vector]


def constant(_text: str) -> list[float]:
    return [1.0, 0.0, 0.0, 0.0]


def test_the_corpus_has_references_and_paraphrases():
    items = corpus_items()

    assert len(items) == 36
    assert len({item.state for item in items}) == 9
    assert sum(1 for item in items if item.reference) == 9
    assert all(item.reference == (item.id.endswith("/0")) for item in items)


def test_a_bag_of_words_retrieval_baseline_scores_high():
    run = EmbeddingRunner(bag_of_words, name="bow").run()

    assert run.metrics.verdict == "scored"
    assert run.metrics.top1_rate >= 0.9
    assert run.metrics.separation > 0.3
    assert run.metrics.dim == len(WORDS)
    assert run.metrics.errors == 0


def test_a_constant_embedder_cannot_rank_and_the_metrics_say_so():
    run = EmbeddingRunner(constant, name="flat").run()

    assert run.metrics.verdict == "scored"
    assert run.metrics.top1_rate <= 1 / 9 + 1e-9
    assert abs(run.metrics.mean_margin) < 1e-9


def test_errors_are_degraded_not_hidden():
    def flaky(text: str) -> list[float]:
        if "shop" in text:
            raise RuntimeError("boom")
        return bag_of_words(text)

    run = EmbeddingRunner(flaky, name="flaky").run()

    assert run.metrics.verdict == "degraded"
    assert 0 < run.metrics.errors < run.metrics.items


def test_a_model_without_embeddings_is_unsupported():
    def broken(_text: str):
        raise EmbeddingError("HTTP 501: not supported")

    run = EmbeddingRunner(broken, name="text-only").run()

    assert run.metrics.verdict == "unsupported"
    assert run.metrics.top1_rate == 0.0
    assert run.metrics.errors == run.metrics.items
    assert run.metrics.dim is None


def _stub(payload_factory):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802 - stdlib naming
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length) or b"{}")
            status, payload = payload_factory(body)
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def test_http_client_reads_the_llama_cpp_shape():
    server, thread = _stub(lambda body: (200, {"data": [{"embedding": bag_of_words(body["input"])}]}))
    try:
        model = HttpEmbeddingModel(
            EmbeddingConfig(url=f"http://127.0.0.1:{server.server_address[1]}/v1/embeddings")
        )
        assert len(model.embed("Main menu with Play")) == len(WORDS)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_http_client_raises_on_a_refusal():
    server, thread = _stub(lambda body: (501, {"error": "embeddings unsupported"}))
    try:
        model = HttpEmbeddingModel(
            EmbeddingConfig(url=f"http://127.0.0.1:{server.server_address[1]}/v1/embeddings")
        )
        with pytest.raises(EmbeddingError, match="501"):
            model.embed("hello")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_the_client_ignores_the_system_proxy(monkeypatch):
    """The regression that cost an afternoon: HTTP_PROXY routes 127.0.0.1 to the proxy."""
    server, thread = _stub(lambda body: (200, {"data": [{"embedding": [1.0, 2.0, 3.0]}]}))
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
    try:
        model = HttpEmbeddingModel(
            EmbeddingConfig(url=f"http://127.0.0.1:{server.server_address[1]}/v1/embeddings")
        )
        assert model.embed("hello") == [1.0, 2.0, 3.0]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)



def _bundle(alias: str = "embeddinggemma-2-Q8_0"):
    return SimpleNamespace(
        alias=alias,
        usable=True,
        base="b.gguf",
        projector=None,
        size_bytes=300 * 1024 * 1024,
        info=SimpleNamespace(context_length=2048),
    )


def test_a_scored_record_grants_the_embeddings_capability(tmp_path):
    (tmp_path / "embed.json").write_text(
        json.dumps(
            {
                "kind": "embeddings",
                "name": "embeddinggemma-2-Q8_0",
                "metrics": {"verdict": "scored", "p95_ms": 29.8, "top1_rate": 0.9444},
            }
        ),
        encoding="utf-8",
    )
    from testerd.runtime.measurements import load_embeddings

    candidates = candidates_from([_bundle()], embeddings=load_embeddings(tmp_path))

    assert candidates[0].measured
    assert "embeddings" in candidates[0].capabilities
    assert candidates[0].p95_ms == 29.8


def test_an_unsupported_record_does_not_grant_the_capability(tmp_path):
    (tmp_path / "embed.json").write_text(
        json.dumps(
            {
                "kind": "embeddings",
                "name": "embeddinggemma-2-Q8_0",
                "metrics": {"verdict": "unsupported", "p95_ms": 12.0},
            }
        ),
        encoding="utf-8",
    )
    from testerd.runtime.measurements import load_embeddings

    candidates = candidates_from([_bundle()], embeddings=load_embeddings(tmp_path))

    assert candidates[0].measured  # it was tried
    assert "embeddings" not in candidates[0].capabilities


def test_the_embedder_slot_resolves_from_the_measurement():
    candidates = candidates_from(
        [_bundle()],
        embeddings={"embeddinggemma-2-Q8_0": {"metrics": {"verdict": "scored", "p95_ms": 29.8}}},
    )
    registry = {
        "embedder": {
            "policy": "pinned",
            "requires": ["embeddings"],
            "candidates": ["embeddinggemma-2-Q8_0", "nomic-embed-text"],
        }
    }

    decision = SlotResolver(candidates).resolve(registry)[0]

    assert decision.ok
    assert decision.chosen == "embeddinggemma-2-Q8_0"


def test_a_measured_non_bundle_model_is_a_candidate_not_a_missing_file(tmp_path):
    """bge-small is an ONNX file: no GGUF bundle, but a real embeddings record."""
    (tmp_path / "bge.json").write_text(
        json.dumps(
            {
                "kind": "embeddings",
                "name": "bge-small-en-v1.5",
                "metrics": {"verdict": "scored", "p95_ms": 6.4, "top1_rate": 1.0},
            }
        ),
        encoding="utf-8",
    )
    from testerd.runtime.measurements import load_embeddings

    candidates = candidates_from([], embeddings=load_embeddings(tmp_path))
    registry = {
        "embedder": {
            "policy": "pinned",
            "requires": ["embeddings"],
            "candidates": ["nomic-embed-text-v1.5", "bge-small-en-v1.5"],
        }
    }

    decision = SlotResolver(candidates).resolve(registry)[0]

    assert decision.chosen == "bge-small-en-v1.5"
    assert ("nomic-embed-text-v1.5", "not on disk (pinned alias)") in decision.rejected
    assert not any(alias == "bge-small-en-v1.5" for alias, _ in decision.rejected)


def test_the_slot_stays_unresolved_without_a_measurement():
    candidates = candidates_from([_bundle()])
    registry = {
        "embedder": {
            "policy": "pinned",
            "requires": ["embeddings"],
            "candidates": ["embeddinggemma-2-Q8_0"],
        }
    }

    decision = SlotResolver(candidates).resolve(registry)[0]

    assert not decision.ok
    assert ("embeddinggemma-2-Q8_0", "missing ['embeddings']") in decision.rejected



def test_the_prefix_is_part_of_the_measurement():
    seen: list[str] = []

    def recording(text: str) -> list[float]:
        seen.append(text)
        return bag_of_words(text)

    run = EmbeddingRunner(recording, name="prefixed", prefix="search_document: ").run()

    assert run.metrics.verdict == "scored"
    assert len(seen) == 36
    assert all(text.startswith("search_document: ") for text in seen)


def test_cli_scores_a_stub_server_and_saves_the_record(tmp_path):
    server, thread = _stub(lambda body: (200, {"data": [{"embedding": bag_of_words(body["input"])}]}))
    from testerd.cli import main

    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/v1/embeddings"
        assert main(["embeddings-bench", "--url", url, "--name", "stub", "--out", str(tmp_path)]) == 0
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    record = json.loads((tmp_path / "stub.json").read_text(encoding="utf-8"))
    assert record["kind"] == "embeddings"
    assert record["metrics"]["verdict"] == "scored"
    assert record["metrics"]["top1_rate"] >= 0.9


def test_cli_fails_when_embeddings_are_unsupported(tmp_path):
    server, thread = _stub(lambda body: (501, {"error": "unsupported"}))
    from testerd.cli import main

    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/v1/embeddings"
        assert main(["embeddings-bench", "--url", url, "--name", "nope", "--out", str(tmp_path)]) == 1
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

