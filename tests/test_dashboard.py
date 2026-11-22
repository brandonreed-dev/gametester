"""Dashboard: one offline page from the artefacts (FR-10.1)."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from testerd.dashboard import (
    Dashboard,
    collect,
    defect_rows,
    load_directory,
    render_html,
    swap_rows,
    write_dashboard,
)


def _write(tmp_path, name, payload):
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


FIXED = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)


def test_the_page_has_every_section_and_escapes_names(tmp_path):
    _write(
        tmp_path / "bench",
        "evil.json",
        {"name": "<script>alert(1)</script>", "metrics": {"items": 9, "errors": 0,
                                                          "hit_rate": 0.5, "json_validity": 1.0,
                                                          "p95_ms": 1200.0, "verdict": "scored"}},
    )
    data = collect(dirs={"grounding": tmp_path / "bench"}, now=FIXED)
    page = render_html(data)

    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    for section in ("SLOTS", "GROUNDING", "OCR", "TEXT JSON", "EMBEDDINGS", "SYSTEMONE", "SWAPS", "DEFECTS", "sources"):
        assert section in page
    assert "2026-11-20T12:00:00+00:00" in page


def test_embeddings_section_shows_retrieval_quality(tmp_path):
    _write(
        tmp_path / "emb",
        "embeddinggemma.json",
        {
            "kind": "embeddings",
            "name": "embeddinggemma-2-Q8_0",
            "metrics": {
                "items": 36,
                "states": 9,
                "top1_rate": 0.9444,
                "mean_margin": 0.133,
                "separation": 0.247,
                "dim": 768,
                "p50_ms": 17.0,
                "p95_ms": 29.8,
                "verdict": "scored",
            },
        },
    )
    dirs = {key: tmp_path / "none" for key in ("grounding", "ocr", "text", "swap")}
    dirs["embeddings"] = tmp_path / "emb"
    data = collect(dirs=dirs, now=FIXED)
    page = render_html(data)

    assert data.embeddings[0]["name"] == "embeddinggemma-2-Q8_0"
    assert "EMBEDDINGS" in page
    assert "embeddinggemma-2-Q8_0" in page
    assert "+0.133" in page
    assert "768" in page


def test_systemone_section_shows_calibration(tmp_path):
    _write(
        tmp_path / "so",
        "Julia-1-Q8_0.json",
        {
            "kind": "systemone",
            "name": "Julia-1-Q8_0",
            "metrics": {
                "items": 8,
                "correct_rate": 0.75,
                "brier": 0.0023,
                "mean_confidence": 0.785,
                "p50_ms": 29.1,
                "p95_ms": 43.8,
                "verdict": "scored",
                "errors": 0,
            },
        },
    )
    dirs = {key: tmp_path / "none" for key in ("grounding", "ocr", "text", "swap", "embeddings", "systemone", "novelty")}
    dirs["systemone"] = tmp_path / "so"
    data = collect(dirs=dirs, now=FIXED)
    page = render_html(data)

    assert data.systemone[0]["name"] == "Julia-1-Q8_0"
    assert "SYSTEMONE" in page
    assert "0.0023" in page
    assert "0.785" in page


def test_novelty_section_shows_threshold_and_unseen_screen_scores(tmp_path):
    _write(
        tmp_path / "nov",
        "bge-small-en-v1.5.json",
        {
            "kind": "novelty",
            "name": "bge-small-en-v1.5",
            "threshold": 0.80,
            "margin_floor": 0.02,
            "metrics": {
                "match_rate": 0.944,
                "novelty_precision": 0.90,
                "novelty_recall": 1.0,
                "p50_ms": 2.5,
                "mean_margin": 0.026,
                "verdict": "scored",
            },
        },
    )
    dirs = {key: tmp_path / "none" for key in ("grounding", "ocr", "text", "swap", "embeddings", "systemone", "novelty")}
    dirs["novelty"] = tmp_path / "nov"
    data = collect(dirs=dirs, now=FIXED)
    page = render_html(data)

    assert data.novelty[0]["name"] == "bge-small-en-v1.5"
    assert "NOVELTY" in page
    assert "0.80" in page
    assert "94.4%" in page
    assert "0.026" in page


def test_missing_directories_render_no_data_instead_of_failing(tmp_path):
    data = collect(
        dirs={
            "grounding": tmp_path / "nope",
            "ocr": tmp_path / "nope",
            "text": tmp_path / "nope",
            "swap": tmp_path / "nope",
        },
        now=FIXED,
    )
    page = render_html(data)

    assert page.count("no data") >= 4
    assert data.grounding == [] and data.slots == []


def test_swap_rows_report_median_and_worst(tmp_path):
    record = {
        "kind": "swap",
        "name": "target",
        "target": "target",
        "bootstrap": "boot",
        "cold_load_s": 0.6,
        "worst_swap_s": 4.3,
        "generations": [
            {"elapsed_s": 0.6},
            {"elapsed_s": 4.3},
            {"elapsed_s": 1.0},
            {"elapsed_s": 2.0},
        ],
    }
    rows = swap_rows([record])

    assert rows[0]["swaps"] == 3
    assert rows[0]["median_s"] == 2.0
    assert rows[0]["worst_s"] == 4.3


def test_defect_rows_put_blockers_first_and_include_ux(tmp_path):
    report = {
        "clean": {"defects": []},
        "crash": {"defects": [{"severity": "blocker", "class": "crash", "title": "boom"}]},
        "human": {"defects": [], "ux_findings": [{"severity": "minor", "class": "ux", "title": "stall"}]},
    }
    rows = defect_rows(report)

    assert rows[0]["severity"] == "blocker" and rows[0]["class"] == "crash"
    assert any(row["class"] == "ux" for row in rows)


def test_a_high_severity_but_missing_report_is_empty(tmp_path):
    data = collect(defects_path=tmp_path / "absent.json", dirs={"grounding": tmp_path}, now=FIXED)

    assert data.defects == []


def test_write_dashboard_creates_the_file(tmp_path):
    data = Dashboard(generated_at="2026-11-20T12:00:00+00:00")
    target = write_dashboard(data, tmp_path / "board.html")

    assert target.exists()
    assert "GameTester" in target.read_text(encoding="utf-8")


def test_collect_keeps_sources_traceable(tmp_path):
    _write(
        tmp_path / "ocr",
        "ocrmodel.json",
        {"kind": "ocr", "name": "ocrmodel", "metrics": {"items": 4, "errors": 0, "exact_rate": 1.0,
                                                        "line_recall": 1.0, "mean_cer": 0.0,
                                                        "p50_ms": 7000.0}},
    )
    data = collect(
        dirs={"grounding": tmp_path / "none", "ocr": tmp_path / "ocr", "text": tmp_path / "none",
              "swap": tmp_path / "none"},
        now=FIXED,
    )

    assert any("ocr" in source for source in data.sources)
    assert "ocrmodel" in render_html(data)


def test_cli_writes_the_page(tmp_path, capsys):
    from testerd.cli import main

    target = tmp_path / "board.html"
    assert main(
        [
            "dashboard",
            "--out",
            str(target),
            "--defects",
            str(tmp_path / "none.json"),
            "--sticks",
            str(tmp_path / "none.json"),
        ]
    ) == 0

    assert target.exists()
    assert "saved:" in capsys.readouterr().out


def _stick_report(tmp_path, *, frame: bool = True, name: str = "sticks.json"):
    png = tmp_path / "frame.png"
    if frame:
        from PIL import Image

        Image.new("RGB", (200, 120), (32, 32, 36)).save(png)
    return _write(
        tmp_path,
        name,
        {
            "frame": {"width": 200, "height": 120},
            "frame_png": str(png) if frame else None,
            "proposed": [
                {"x": 50.0, "y": 60.0, "radius": 20.0, "support": 1.0, "echo": 0.45,
                 "confidence": 0.96, "accepted": True},
                {"x": 150.0, "y": 60.0, "radius": 18.0, "support": 1.0, "echo": 0.0,
                 "confidence": 0.6, "accepted": False},
            ],
            "truth": [{"x": 50.0, "y": 60.0, "radius": 20.0}],
            "ok": True,
        },
    )


def test_sticks_section_draws_proposals_and_embeds_a_small_frame(tmp_path):
    report = _stick_report(tmp_path)
    data = collect(
        dirs={key: tmp_path / "none" for key in ("grounding", "ocr", "text", "swap", "embeddings", "systemone", "novelty")},
        sticks_path=report,
        now=FIXED,
    )
    page = render_html(data)

    assert "STICK PROPOSALS" in page
    assert "data:image/jpeg;base64," in page
    assert 'cx="50.0" cy="60.0" r="20.0"' in page
    assert 'cx="150.0" cy="60.0" r="18.0"' in page
    assert 'stroke="#7ec699"' in page and 'stroke="#e08a8a"' in page
    assert 'data-index="0" checked' in page
    assert "confirm((0))" in page
    assert 'stroke-dasharray' in page  # the never-probed region is drawn dashed
    assert str(report) in data.sources
    # The page stays a page, not a photo dump.
    assert len(page) < 200_000


def test_sticks_section_falls_back_to_a_rect_without_a_frame(tmp_path):
    report = _stick_report(tmp_path, frame=False)
    data = collect(
        dirs={key: tmp_path / "none" for key in ("grounding", "ocr", "text", "swap", "embeddings", "systemone", "novelty")},
        sticks_path=report,
        now=FIXED,
    )
    page = render_html(data)

    assert "STICK PROPOSALS" in page
    assert "data:image" not in page
    assert '<rect width="100%" height="100%"' in page
    assert 'cx="50.0" cy="60.0" r="20.0"' in page


def test_sticks_section_is_absent_when_the_report_is_missing(tmp_path):
    data = collect(
        dirs={key: tmp_path / "none" for key in ("grounding", "ocr", "text", "swap", "embeddings", "systemone", "novelty")},
        sticks_path=tmp_path / "nope.json",
        now=FIXED,
    )

    assert data.sticks is None
    assert "STICK PROPOSALS" not in render_html(data)


def test_sim_sticks_writes_the_frame_for_the_dashboard(tmp_path):
    from testerd.cli import main

    frame = tmp_path / "paused.png"
    report = tmp_path / "sticks.json"
    assert main(["sim-sticks", "--frame-out", str(frame), "--out", str(report)]) == 0

    assert frame.stat().st_size > 1000
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["frame_png"] == str(frame)
    assert len(payload["proposed"]) == 3

