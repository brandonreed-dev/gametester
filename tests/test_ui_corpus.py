"""The labelled UI corpus: rendering, determinism, validation and real-screenshot import (ADR-038)."""
from __future__ import annotations

import json

import numpy as np
from PIL import Image

from testerd.bench.corpus import Corpus
from testerd.bench.ocr import OcrCorpus
from testerd.bench.ui_corpus import (
    DIFFICULTIES,
    STATES,
    generate,
    plan_screens,
)


def test_the_plan_is_balanced_before_it_repeats():
    plan = plan_screens(15)

    assert [entry[0] for entry in plan[:15]] == [state for state in STATES for _ in DIFFICULTIES]
    assert {entry[1] for entry in plan[:15]} == set(DIFFICULTIES)
    assert plan[:15] == plan_screens(15)


def test_generation_writes_both_corpora_and_a_manifest(tmp_path):
    summary = generate(tmp_path, seed=7, screens=3)

    assert summary["screens"] == 3
    assert summary["ocr_crops"] >= 5
    corpus = Corpus.from_dir(tmp_path)
    ocr = OcrCorpus.from_dir(tmp_path / "ocr")
    assert len(corpus) == 3 and len(ocr.items) == summary["ocr_crops"]
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert len(manifest["screens"]) == 3
    assert {entry["state"] for entry in manifest["screens"]} <= set(STATES)


def test_every_target_sits_inside_its_box_and_away_from_distractors(tmp_path):
    generate(tmp_path, seed=11, screens=5)
    corpus = Corpus.from_dir(tmp_path)

    for item in corpus.items:
        assert item.box is not None, item.id
        x0, y0, x1, y1 = item.box
        assert x0 <= item.target[0] <= x1 and y0 <= item.target[1] <= y1, item.id
        assert item.hit_radius_px >= 18.0

    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    for entry in manifest["screens"]:
        target = next(w for w in entry["widgets"] if w["id"] == entry["target"]["widget"])
        assert target["targetable"] is True
        for widget in entry["widgets"]:
            if widget["kind"] in ("ring", "panel"):
                assert widget["targetable"] is False


def test_the_ocr_crops_contain_the_lines_they_promise(tmp_path):
    generate(tmp_path, seed=7, screens=5)
    ocr = OcrCorpus.from_dir(tmp_path / "ocr")
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    rendered = {
        line
        for screen in manifest["screens"]
        for block in screen["text_blocks"]
        for line in block["lines"]
    }

    for item in ocr.items:
        assert item.image.exists() and item.image.stat().st_size > 100, item.id
        with Image.open(item.image) as image:
            assert image.width >= 8 and image.height >= 8
        assert all(line in rendered for line in item.lines)


def test_the_dialog_crop_lists_every_visible_line():
    """The SKIP label sits inside the dialog crop; omitting it penalises a correct reading."""
    from testerd.bench.ui_corpus import build_screen

    _image, screen = build_screen("dialog", "easy")
    _box, lines = screen.text_blocks[0]

    assert lines[0] == "SKIP"
    assert "ELDER" in lines


def test_the_same_seed_renders_the_same_corpus(tmp_path):
    first = generate(tmp_path / "a", seed=7, screens=3)
    second = generate(tmp_path / "b", seed=7, screens=3)

    assert first["screens"] == second["screens"]
    assert (tmp_path / "a" / "corpus.json").read_text(encoding="utf-8") == (
        tmp_path / "b" / "corpus.json"
    ).read_text(encoding="utf-8")
    for name in ("menu-easy",):
        left = np.load(tmp_path / "a" / "frames" / f"{name}.npy")
        right = np.load(tmp_path / "b" / "frames" / f"{name}.npy")
        assert np.array_equal(left, right), name


def test_a_different_seed_changes_the_pixels(tmp_path):
    generate(tmp_path / "a", seed=7, screens=3)
    generate(tmp_path / "b", seed=8, screens=3)

    left = np.load(tmp_path / "a" / "frames" / "menu-easy.npy")
    right = np.load(tmp_path / "b" / "frames" / "menu-easy.npy")
    assert not np.array_equal(left, right)


def _write_labels(tmp_path, payload, image_bytes=True):
    source = tmp_path / "shots"
    source.mkdir(exist_ok=True)
    if image_bytes:
        Image.new("RGB", (240, 160), (30, 34, 44)).save(source / "shot.png")
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps(payload), encoding="utf-8")
    return source, labels


def test_import_turns_real_screenshots_into_both_corpora(tmp_path):
    from testerd.bench.ui_corpus import import_screens

    payload = {
        "items": [
            {
                "id": "shot",
                "image": "shot.png",
                "intent": "tap PLAY",
                "target": [0.5, 0.5],
                "box": [0.4, 0.4, 0.6, 0.6],
                "crops": [{"box": [0.4, 0.4, 0.6, 0.6], "lines": ["PLAY"]}],
            }
        ]
    }
    source, labels = _write_labels(tmp_path, payload)

    summary = import_screens(source, labels, tmp_path / "imported")

    assert summary["screens"] == 1 and summary["ocr_crops"] == 1
    corpus = Corpus.from_dir(tmp_path / "imported")
    assert corpus.items[0].target == (0.5, 0.5)
    assert (tmp_path / "imported" / "frames" / "shot.npy").exists()
    assert OcrCorpus.from_dir(tmp_path / "imported" / "ocr").items[0].lines == ("PLAY",)


def test_import_allows_a_target_without_a_box(tmp_path):
    from testerd.bench.ui_corpus import import_screens

    payload = {"items": [{"id": "s", "image": "shot.png", "intent": "tap", "target": [0.25, 0.75]}]}
    source, labels = _write_labels(tmp_path, payload)

    summary = import_screens(source, labels, tmp_path / "imported")

    assert summary["screens"] == 1
    assert Corpus.from_dir(tmp_path / "imported").items[0].box is None


def test_import_rejects_bad_labels_by_name(tmp_path):
    import pytest

    from testerd.bench.corpus import CorpusError
    from testerd.bench.ui_corpus import import_screens

    cases = [
        ({"items": []}, "non-empty"),
        (
            {"items": [{"id": "a", "image": "shot.png", "intent": "tap", "target": [1.2, 0.5]}]},
            "normalised",
        ),
        (
            {"items": [{"id": "a", "image": "shot.png", "intent": "tap", "target": [0.9, 0.9],
                        "box": [0.1, 0.1, 0.2, 0.2]}]},
            "outside box",
        ),
        (
            {"items": [{"id": "a", "image": "missing.png", "intent": "tap", "target": [0.5, 0.5]}]},
            "not found",
        ),
        (
            {"items": [
                {"id": "a", "image": "shot.png", "intent": "tap", "target": [0.5, 0.5]},
                {"id": "a", "image": "shot.png", "intent": "tap", "target": [0.5, 0.5]},
            ]},
            "duplicate",
        ),
    ]
    for payload, message in cases:
        source, labels = _write_labels(tmp_path, payload)
        with pytest.raises(CorpusError, match=message):
            import_screens(source, labels, tmp_path / f"imported-{message}")


def test_the_cli_generates_and_imports(tmp_path):
    from testerd.cli import main

    out = tmp_path / "ui"
    assert main(["ui-corpus", "--out", str(out), "--screens", "3"]) == 0
    assert (out / "corpus.json").exists() and (out / "ocr" / "corpus.json").exists()

    payload = {"items": [{"id": "s", "image": "shot.png", "intent": "tap", "target": [0.5, 0.5]}]}
    source, labels = _write_labels(tmp_path, payload)
    assert (
        main(
            ["ui-corpus", "--from-dir", str(source), "--labels", str(labels),
             "--out", str(tmp_path / "real")]
        )
        == 0
    )
    assert (tmp_path / "real" / "corpus.json").exists()


def test_the_cli_explains_import_errors(tmp_path, capsys):
    from testerd.cli import main

    source, labels = _write_labels(tmp_path, {"items": []})

    assert (
        main(
            ["ui-corpus", "--from-dir", str(source), "--labels", str(labels),
             "--out", str(tmp_path / "x")]
        )
        == 2
    )
    assert "non-empty" in capsys.readouterr().out

