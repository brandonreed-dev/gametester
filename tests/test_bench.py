"""Bench corpus, scoring, leaderboard and the runner (FR-9.5)."""
from __future__ import annotations

import json
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from testerd.bench.corpus import Corpus, CorpusError, load_frame
from testerd.bench.metrics import (
    ERROR,
    HIT,
    MISS,
    REFUSED,
    BenchMetrics,
    aggregate,
    error_item,
    leaderboard,
    pareto_front,
    score_item,
    unsupported_runs,
)
from testerd.bench.runner import BenchRunner, load_records
from testerd.bench.scenario import make_corpus
from testerd.cognition.chat_model import ChatConfig, HttpGroundingModel
from testerd.cognition.contract import GroundingContract
from testerd.cognition.stub_server import StubModelServer

FRAME = SimpleNamespace(width=480, height=270)


def item(target=(0.5, 0.5), hit_radius_px=24.0, action="tap", item_id="i", box=None):
    return SimpleNamespace(
        id=item_id, target=target, action=action, hit_radius_px=hit_radius_px, box=box
    )


def payload(x, y, action="tap", confidence=0.9):
    return {
        "action": action,
        "target": {"x": x, "y": y, "label": "target"},
        "confidence": confidence,
    }


class FakeModel:
    def __init__(self, payloads):
        self.payloads = list(payloads)
        self.calls: list[str] = []

    def ground(self, frame, intent, repair=False):
        self.calls.append(intent)
        value = self.payloads.pop(0)
        if isinstance(value, Exception):
            raise value
        return value


# -- corpus -------------------------------------------------------------------------------------

def test_generated_corpus_loads_with_frames(tmp_path):
    corpus = make_corpus(tmp_path, [(0.5, 0.5), (0.25, 0.75)])

    assert len(corpus) == 2
    assert [entry.id for entry in corpus.items] == ["item_0", "item_1"]
    assert corpus.items[1].target == (0.25, 0.75)
    assert load_frame(corpus.items[0].frame_path).shape == (270, 480, 3)


@pytest.mark.parametrize(
    "mutate,message",
    [
        (lambda data: data.pop("items"), "items"),
        (lambda data: data.__setitem__("items", []), "no items"),
        (lambda data: data["items"][0].pop("id"), "id"),
        (lambda data: data["items"][0].pop("frame"), "frame"),
        (lambda data: data["items"][0].pop("intent"), "intent"),
        (lambda data: data["items"][0].pop("target"), "target"),
        (lambda data: data["items"][0].__setitem__("target", [1.4, 0.5]), "normalised"),
        (lambda data: data["items"][0].__setitem__("action", "jump"), "action"),
        (lambda data: data["items"][0].__setitem__("box", [0.5, 0.5, 0.4, 0.6]), "box"),
        (lambda data: data["items"].append(dict(data["items"][0])), "duplicate"),
    ],
)
def test_corpus_rejects_invalid_manifests(tmp_path, mutate, message):
    root = tmp_path / "corpus"
    root.mkdir()
    np.save(root / "frame.npy", np.zeros((270, 480, 3), dtype=np.uint8))
    data = {"items": [{"id": "a", "frame": "frame.npy", "intent": "tap", "target": [0.5, 0.5]}]}
    mutate(data)
    (root / "corpus.json").write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(CorpusError, match=message):
        Corpus.from_dir(root)


def test_missing_manifest_and_bad_json(tmp_path):
    with pytest.raises(CorpusError, match="corpus.json"):
        Corpus.from_dir(tmp_path)
    (tmp_path / "corpus.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(CorpusError, match="invalid JSON"):
        Corpus.from_dir(tmp_path)


def test_load_frame_reads_png_and_rejects_unknown_suffixes(tmp_path):
    path = tmp_path / "frame.png"
    Image.fromarray(np.full((90, 160, 3), 77, dtype=np.uint8)).save(path)
    assert load_frame(path).shape == (90, 160, 3)

    odd = tmp_path / "frame.gif"
    odd.write_bytes(b"GIF89a")
    with pytest.raises(CorpusError, match="unsupported"):
        load_frame(odd)


# -- scoring ------------------------------------------------------------------------------------

def test_score_item_hit_miss_refusal_and_error():
    hit = score_item(item(), FRAME, payload(0.5, 0.5), "top_left", 10.0)
    assert hit.status == HIT
    assert hit.error_px == pytest.approx(0.0)
    assert hit.action_match

    miss = score_item(item(), FRAME, payload(0.6, 0.5), "top_left", 10.0)
    assert miss.status == MISS
    assert miss.error_px == pytest.approx(48.0)

    refused = score_item(item(), FRAME, {"action": "none", "confidence": 0.9}, "top_left", 10.0)
    assert refused.status == REFUSED
    assert not refused.action_match

    invalid = score_item(item(), FRAME, {"action": "jump"}, "top_left", 10.0)
    assert invalid.status == ERROR
    assert invalid.error == "unknown_action"


def test_aggregate_uses_all_items_as_the_denominator():
    results = [
        score_item(item(), FRAME, payload(0.5, 0.5), "top_left", 10.0),
        score_item(item(), FRAME, payload(0.6, 0.5), "top_left", 20.0),
        score_item(item(), FRAME, {"action": "none", "confidence": 0.9}, "top_left", 30.0),
        score_item(item(), FRAME, {"action": "jump"}, "top_left", 40.0),
    ]
    metrics = aggregate(results)

    assert metrics.items == 4
    assert (metrics.hits, metrics.misses, metrics.refusals, metrics.errors) == (1, 1, 1, 1)
    assert metrics.hit_rate == pytest.approx(0.25)
    assert metrics.json_validity == pytest.approx(0.75)
    assert metrics.action_agreement == pytest.approx(0.5)
    assert metrics.refusal_rate == pytest.approx(0.25)
    assert metrics.mean_error_px == pytest.approx(24.0)
    assert metrics.p50_ms == pytest.approx(25.0)


def test_inside_box_is_scored_alongside_the_radius():
    boxed = item(box=(0.4, 0.4, 0.6, 0.6))

    centred = score_item(boxed, FRAME, payload(0.5, 0.5), "top_left", 10.0)
    inside_but_far = score_item(boxed, FRAME, payload(0.59, 0.5), "top_left", 10.0)
    outside = score_item(boxed, FRAME, payload(0.8, 0.8), "top_left", 10.0)
    unlabelled = score_item(item(), FRAME, payload(0.5, 0.5), "top_left", 10.0)

    assert centred.inside_box is True
    # 43 px from centre: outside the 24 px radius, still on the control.
    assert inside_but_far.status == MISS and inside_but_far.inside_box is True
    assert outside.inside_box is False
    assert unlabelled.inside_box is None
    assert aggregate([centred, inside_but_far]).inside_rate == 1.0
    assert aggregate([centred, outside]).inside_rate == 0.5
    assert aggregate([unlabelled]).inside_rate is None
    # An unparsed answer is not a tap on the control, so it belongs in the denominator.
    assert aggregate([centred, error_item("e", "boom: no point", 1.0)]).inside_rate == 0.5


def test_aggregate_handles_an_empty_run():
    metrics = aggregate([])
    assert metrics.items == 0
    assert metrics.hit_rate == 0.0
    assert metrics.mean_error_px is None


def test_error_item_is_counted_as_an_error():
    result = error_item("i", "ModelTransportError", 5.0)
    assert result.status == ERROR
    assert aggregate([result]).json_validity == 0.0


# -- leaderboard and pareto ---------------------------------------------------------------------

def record(name, hit_rate, p95):
    return {"name": name, "metrics": {"hit_rate": hit_rate, "p95_ms": p95}}


def test_leaderboard_orders_by_hit_rate_then_latency():
    board = leaderboard(
        [record("slow", 0.9, 300.0), record("fast", 0.9, 100.0), record("weak", 0.5, 50.0)]
    )
    assert [row["name"] for row in board] == ["fast", "slow", "weak"]


def test_pareto_removes_dominated_runs():
    front = pareto_front(
        [
            record("accurate-slow", 0.95, 500.0),
            record("fast-weak", 0.70, 50.0),
            record("dominated", 0.70, 80.0),
        ]
    )
    assert {row["name"] for row in front} == {"accurate-slow", "fast-weak"}


# -- runner -------------------------------------------------------------------------------------

def test_runner_scores_in_corpus_order_and_saves(tmp_path):
    corpus = make_corpus(tmp_path / "corpus", [(0.5, 0.5), (0.25, 0.5)])
    model = FakeModel([payload(0.5, 0.5), payload(0.25, 0.5)])
    run = BenchRunner(model, corpus, name="fake").run()

    assert model.calls == ["tap target 0", "tap target 1"]
    assert run.metrics.hit_rate == pytest.approx(1.0)
    assert run.metrics.p95_ms >= 0.0
    assert len(run.items) == 2

    saved = run.save(tmp_path / "results")
    records = load_records(tmp_path / "results")
    assert len(records) == 1
    assert records[0]["name"] == "fake"
    assert json.loads(saved.read_text(encoding="utf-8"))["metrics"]["hit_rate"] == 1.0


def test_runner_counts_model_failures(tmp_path):
    corpus = make_corpus(tmp_path / "corpus", [(0.5, 0.5)])
    run = BenchRunner(FakeModel([RuntimeError("boom")]), corpus).run()

    assert run.items[0].status == ERROR
    assert run.items[0].error is not None and run.items[0].error.startswith("RuntimeError: boom")
    assert run.metrics.json_validity == 0.0
    assert run.metrics.hit_rate == 0.0


def test_runner_honours_bottom_left_coordinates(tmp_path):
    corpus = make_corpus(tmp_path / "corpus", [(0.5, 0.25)])
    run = BenchRunner(FakeModel([payload(0.5, 0.75)]), corpus, space="bottom_left").run()

    assert run.items[0].status == HIT


def test_bench_end_to_end_over_http_with_the_stub(tmp_path):
    corpus = make_corpus(tmp_path / "corpus", [(0.5, 0.5), (0.5, 0.5)])
    with StubModelServer() as server:
        model = HttpGroundingModel(
            GroundingContract.generic(), ChatConfig(url=server.url, timeout_s=5.0)
        )
        run = BenchRunner(model, corpus, name="stub").run()

    assert run.metrics.hit_rate == pytest.approx(1.0)
    assert run.metrics.json_validity == pytest.approx(1.0)
    assert run.metrics.action_agreement == pytest.approx(1.0)
    assert len(server.requests) == 2



def _record(name: str, errors: int, *, hit: float = 0.0, p95: float = 10.0, items: int = 9) -> dict:
    return {
        "name": name,
        "metrics": {
            "items": items,
            "errors": errors,
            "hit_rate": hit,
            "p95_ms": p95,
            "json_validity": 0.0,
            "action_agreement": 0.0,
            "refusal_rate": 0.0,
        },
    }


def test_a_run_where_every_request_errors_is_unsupported():
    metrics = BenchMetrics(
        items=9,
        hits=0,
        misses=0,
        refusals=0,
        errors=9,
        json_validity=0.0,
        hit_rate=0.0,
        action_agreement=0.0,
        refusal_rate=0.0,
        mean_error_px=None,
        p50_ms=2.0,
        p95_ms=26.0,
    )

    assert metrics.verdict == "unsupported"
    assert metrics.as_dict()["verdict"] == "unsupported"


def test_partial_runs_are_scored_but_flagged():
    metrics = BenchMetrics(
        items=9,
        hits=4,
        misses=2,
        refusals=0,
        errors=3,
        json_validity=0.66,
        hit_rate=4 / 9,
        action_agreement=4 / 9,
        refusal_rate=0.0,
        mean_error_px=20.0,
        p50_ms=100.0,
        p95_ms=200.0,
    )

    assert metrics.verdict == "partial"


def test_unsupported_runs_are_not_ranked_on_the_leaderboard_or_pareto():
    records = [
        _record("vlm", 0, hit=0.22, p95=2600.0),
        _record("text-only", 9, hit=0.0, p95=2.0),  # fast because it answers nothing
    ]

    board = leaderboard(records)

    assert [row["name"] for row in board] == ["vlm"]
    assert [row["name"] for row in pareto_front(records)] == ["vlm"]
    assert unsupported_runs(records) == [{"name": "text-only", "errors": 9, "items": 9}]


def test_bench_can_write_a_corpus(tmp_path, capsys):
    from testerd.cli import main

    root = tmp_path / "corpus"

    assert main(["bench", "--make-corpus", str(root)]) == 0
    assert (root / "corpus.json").exists()
    assert "9 items" in capsys.readouterr().out

