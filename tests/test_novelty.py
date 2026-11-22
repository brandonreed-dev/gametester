"""State novelty: matcher, threshold behaviour and the sim-novelty CLI (ADR-040)."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from testerd.coverage.state_matcher import StateMatcher, run_novelty

KNOWN = {
    "menu": ("Main menu with Play", "Title screen with Play"),
    "hud": ("HUD showing health", "HUD showing ammo"),
}
NOVEL = {
    "settings": ("Settings with volume", "Options with brightness"),
}


def keyword_embed(text: str) -> list[float]:
    lowered = text.lower()
    if "menu" in lowered or "play" in lowered:
        return [1.0, 0.05, 0.03]
    if "hud" in lowered or "health" in lowered or "ammo" in lowered:
        return [0.05, 1.0, 0.03]
    if "settings" in lowered or "volume" in lowered or "brightness" in lowered:
        return [0.03, 0.05, 1.0]
    return [0.2, 0.2, 0.2]


def test_a_held_out_phrase_matches_its_enrolled_state():
    matcher = StateMatcher(keyword_embed, threshold=0.8)
    matcher.add("menu", ["Main menu with Play"])
    matcher.add("hud", ["HUD showing health"])

    match = matcher.match("Title screen with Play")

    assert match.known and match.state == "menu"
    assert match.score > 0.99 and match.runner_up == "hud"


def test_an_unenrolled_state_is_novel():
    matcher = StateMatcher(keyword_embed, threshold=0.8)
    matcher.add("menu", ["Main menu with Play"])
    matcher.add("hud", ["HUD showing health"])

    match = matcher.match("Settings with volume")

    assert not match.known and match.state is None


def test_a_tiny_margin_is_not_knowledge():
    vectors = {"a": [1.0, 0.0], "b": [0.999, 0.01], "query": [1.0, 0.0]}

    def embed(text: str) -> list[float]:
        return vectors[text]

    matcher = StateMatcher(embed, threshold=0.5, margin_floor=0.02)
    matcher.add("a", ["a"])
    matcher.add("b", ["b"])

    match = matcher.match("query")

    assert match.score >= 0.5 and match.margin < 0.02
    assert not match.known


def test_the_scenario_separates_held_out_from_unseen():
    report = run_novelty(
        keyword_embed, states=KNOWN, novel=NOVEL, enroll=1, threshold=0.8, name="stub"
    )

    assert report.metrics.verdict == "scored"
    assert report.metrics.match_rate == 1.0
    assert report.metrics.novelty_precision == 1.0
    assert report.metrics.novelty_recall == 1.0
    assert report.metrics.known_queries == 2 and report.metrics.novel_queries == 2


def test_a_broken_embedder_is_unsupported():
    def broken(_text: str):
        raise RuntimeError("endpoint down")

    report = run_novelty(broken, states=KNOWN, novel=NOVEL, enroll=1, threshold=0.8)

    assert report.metrics.verdict == "unsupported"
    assert report.metrics.errors == report.metrics.known_queries + report.metrics.novel_queries


def test_enrolment_needs_consistent_dimensions():
    matcher = StateMatcher(lambda text: [1.0] if text == "a" else [1.0, 2.0], threshold=0.5)
    with pytest.raises(ValueError, match="mixed dimensions"):
        matcher.add("state", ["a", "b"])
    with pytest.raises(ValueError, match="no states"):
        StateMatcher(keyword_embed).match("anything")


def test_the_cli_reports_a_novelty_run(tmp_path):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802 - stdlib naming
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length) or b"{}")
            raw = json.dumps({"data": [{"embedding": keyword_embed(body["input"])}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    from testerd.cli import main

    target = tmp_path / "novelty.json"
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/v1/embeddings"
        code = main(
            ["sim-novelty", "--url", url, "--name", "stub", "--threshold", "0.8",
             "--min-recall", "0", "--min-match", "0", "--out", str(target), "--json"]
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    record = json.loads(target.read_text(encoding="utf-8"))
    assert code == 0
    assert record["kind"] == "novelty"
    assert record["metrics"]["known_queries"] == 18
    assert record["metrics"]["novel_queries"] == 9
