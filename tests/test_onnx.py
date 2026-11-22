"""ONNX records: capability inference, resolver wiring and the missing-runtime path (ADR-035)."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from testerd.bench import onnx as onnx_bench
from testerd.bench.onnx import OnnxUnavailable, capabilities_for, dummy_feed
from testerd.runtime.measurements import candidates_from, load_onnx
from testerd.runtime.resolver import SlotResolver

YOLO = (
    [{"name": "images", "shape": [1, 3, 640, 640], "type": "tensor(float)"}],
    [
        {"name": "output0", "shape": [1, 300, 6], "type": "tensor(float)"},
    ],
)
TEXT = (
    [
        {"name": "input_ids", "shape": ["batch_size", "sequence_length"], "type": "tensor(int64)"},
        {"name": "attention_mask", "shape": ["batch_size", "sequence_length"], "type": "tensor(int64)"},
    ],
    [
        {"name": "last_hidden_state", "shape": ["batch_size", "sequence_length", 384],
         "type": "tensor(float)"},
    ],
)
CLASSIFIER = (
    [{"name": "pixel_values", "shape": ["batch_size", 3, 224, 224], "type": "tensor(float)"}],
    [{"name": "logits", "shape": ["batch_size", 1001], "type": "tensor(float)"}],
)


def test_capabilities_come_from_input_and_output_shapes():
    assert capabilities_for(*YOLO) == {"onnx", "image_encoder", "object_detection"}
    assert capabilities_for(*TEXT) == {"onnx", "text_encoder"}
    assert capabilities_for(*CLASSIFIER) == {"onnx", "image_encoder", "frame_classifier"}
    assert capabilities_for([], []) == {"onnx"}


def test_the_onnx_zoo_naming_still_means_an_image_classifier():
    # mobilenetv2-10 names its input "input" and its output "output"; the shape is the evidence.
    inputs = [{"name": "input", "shape": ["batch_size", 3, 224, 224], "type": "tensor(float)"}]
    outputs = [{"name": "output", "shape": ["batch_size", 1000], "type": "tensor(float)"}]

    assert capabilities_for(inputs, outputs) == {"onnx", "image_encoder", "frame_classifier"}


def test_a_symbolic_detector_is_recognised_by_its_name():
    inputs = [{"name": "images", "shape": ["batch", 3, 640, 640], "type": "tensor(float)"}]
    outputs = [{"name": "output", "shape": ["batch", "dim1", "dim2"], "type": "tensor(float)"}]

    # LibreYOLO9t exports no static output dimension; only the name says what it is.
    assert capabilities_for(inputs, outputs, "LibreYOLO9t") == {
        "onnx", "image_encoder", "object_detection",
    }
    assert capabilities_for(inputs, outputs) == {"onnx", "image_encoder"}


def test_dummy_feed_follows_the_declared_types():
    session = SimpleNamespace(
        get_inputs=lambda: [
            SimpleNamespace(name="pixel_values", shape=["batch_size", 3, 224, 224], type="tensor(float)"),
            SimpleNamespace(name="input_ids", shape=["batch_size", "sequence_length"], type="tensor(int64)"),
        ]
    )

    feed = dummy_feed(session)

    assert feed["pixel_values"].shape == (1, 3, 224, 224)
    assert feed["pixel_values"].dtype.name == "float32"
    assert feed["input_ids"].dtype.name == "int64"


def test_dummy_feed_gives_fully_dynamic_image_inputs_a_real_image_shape():
    session = SimpleNamespace(
        get_inputs=lambda: [
            SimpleNamespace(
                name="pixel_values",
                shape=["batch_size", "num_channels", "height", "width"],
                type="tensor(float)",
            )
        ]
    )

    feed = dummy_feed(session)

    # A 1x1x1x1 image is what made a quantised DETR report "Input channels C: 1".
    assert feed["pixel_values"].shape == (1, 3, 224, 224)


def test_detectors_get_a_640_feed_because_topk_needs_the_tokens():
    session = SimpleNamespace(
        get_inputs=lambda: [
            SimpleNamespace(
                name="pixel_values",
                shape=["batch_size", "num_channels", "height", "width"],
                type="tensor(float)",
            )
        ]
    )

    generic = dummy_feed(session, "some-encoder")
    detector = dummy_feed(session, "rfdetr_nano_quantized")

    # RF-DETR's TopK(k=300) over a 14x14 grid is 196 tokens: a 224 feed cannot run the graph.
    assert generic["pixel_values"].shape == (1, 3, 224, 224)
    assert detector["pixel_values"].shape == (1, 3, 640, 640)


def test_dummy_feed_keeps_static_spatial_dims():
    session = SimpleNamespace(
        get_inputs=lambda: [
            SimpleNamespace(
                name="pixel_values",
                shape=["batch_size", 3, 640, 640],
                type="tensor(float)",
            )
        ]
    )

    feed = dummy_feed(session)

    # Yolo26n exports 640x640; replacing the static height/width with a default broke it.
    assert feed["pixel_values"].shape == (1, 3, 640, 640)


def _record(name: str, capabilities, p95: float | None = 21.0, error: str | None = None) -> dict:
    return {
        "kind": "onnx",
        "name": name,
        "capabilities": list(capabilities),
        "metrics": {} if p95 is None else {"p50_ms": p95 - 1.0, "p95_ms": p95},
        "error": error,
    }


def test_load_onnx_reads_only_onnx_records(tmp_path):
    (tmp_path / "Yolo26n.json").write_text(json.dumps(_record("Yolo26n", ["onnx", "object_detection"])), encoding="utf-8")
    (tmp_path / "other.json").write_text(json.dumps({"kind": "text", "name": "x"}), encoding="utf-8")

    records = load_onnx(tmp_path)

    assert list(records) == ["Yolo26n"]


def test_onnx_records_become_candidates_with_latency():
    candidates = candidates_from(
        [],
        onnx={
            "Yolo26n": _record("Yolo26n", ["onnx", "object_detection"], p95=21.04),
            "detr": _record("detr", ["onnx"], p95=None, error="conv channel mismatch"),
        },
    )
    by_alias = {candidate.alias: candidate for candidate in candidates}

    assert by_alias["Yolo26n"].measured
    assert by_alias["Yolo26n"].p95_ms == 21.04
    assert "object_detection" in by_alias["Yolo26n"].capabilities
    # A model that failed to run keeps no capability, and the error is carried in notes.
    assert by_alias["detr"].capabilities == frozenset({"onnx"})
    assert "conv channel mismatch" in by_alias["detr"].notes


def test_the_detector_slot_refuses_on_the_measured_latency():
    candidates = candidates_from(
        [],
        onnx={
            "Yolo26n": _record("Yolo26n", ["onnx", "object_detection"], p95=21.04),
            "Yolo-v10n": _record("Yolo-v10n", ["onnx", "object_detection"], p95=24.96),
        },
    )
    registry = {
        "reflex.detector": {
            "policy": "pinned",
            "requires": ["object_detection", "onnx"],
            "constraints": {"max_latency_ms": 10},
            "candidates": ["Yolo26n", "Yolo-v10n"],
        }
    }

    decision = SlotResolver(candidates).resolve(registry)[0]

    assert not decision.ok
    assert ("Yolo26n", "p95 21 ms > 10 ms") in decision.rejected
    assert ("Yolo-v10n", "p95 25 ms > 10 ms") in decision.rejected


def test_a_faster_detector_would_resolve_with_the_same_record():
    candidates = candidates_from(
        [], onnx={"Yolo26n": _record("Yolo26n", ["onnx", "object_detection"], p95=8.5)}
    )
    registry = {
        "reflex.detector": {
            "policy": "pinned",
            "requires": ["object_detection", "onnx"],
            "constraints": {"max_latency_ms": 10},
            "candidates": ["Yolo26n"],
        }
    }

    decision = SlotResolver(candidates).resolve(registry)[0]

    assert decision.ok and decision.chosen == "Yolo26n"


def test_the_cli_explains_a_missing_runtime(tmp_path, capsys, monkeypatch):
    from testerd.cli import main

    def unavailable():
        raise OnnxUnavailable("onnxruntime is not installed")

    monkeypatch.setattr(onnx_bench, "_load_runtime", unavailable)
    (tmp_path / "Yolo26n.onnx").write_bytes(b"not really onnx")

    assert main(["onnx-bench", "--dir", str(tmp_path)]) == 2
    assert "onnxruntime" in capsys.readouterr().out
