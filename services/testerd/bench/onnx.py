"""ONNX model measurement: the reflex slot needs numbers, not filenames (ADR-035).

A model is useful here only if (a) it loads, (b) its declared inputs can be fed, and (c) it answers
inside the slot's latency budget. All three are measured, and the measurement is a JSON record —
`onnxruntime` is an optional dependency, and the resolver reads records a machine that has it produced.
The split is the same as `llama-server`: the runtime is a tool, the record is the truth.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np

DETECTION_TAIL = (4, 6)
IMAGE_INPUT_NAMES = {"pixel_values", "images", "image", "input", "data"}
DETECTOR_NAME_HINTS = ("yolo", "detr", "dfine", "scrfd", "retinaface", "rtmdet")


class OnnxUnavailable(RuntimeError):
    """onnxruntime is not installed in this interpreter."""


def _load_runtime():
    try:
        import onnxruntime  # noqa: PLC0415 - optional dependency
    except ImportError as exc:  # pragma: no cover - exercised where ort is absent
        raise OnnxUnavailable(
            "onnxruntime is not installed; run `pip install onnxruntime` or measure on a machine "
            "that has it and copy the records"
        ) from exc
    return onnxruntime


def dummy_feed(session, name: str = "") -> dict:
    """Plausible tensors at the declared shapes.

    A symbolic dimension cannot just become 1: an image input declared
    `[batch_size, num_channels, height, width]` is not a 1×1×1×1 image, and feeding one is how DETR
    ended up reporting "Input channels C is not equal to kernel channels". Image-rank inputs get
    1×3×S×S, where detectors get S=640: RF-DETR's TopK(k=300) needs a 20×20 patch grid, and 224 is
    only 196 tokens. Text-rank inputs get 1×32.
    """
    detector = any(hint in name.lower() for hint in DETECTOR_NAME_HINTS)
    image_side = 640 if detector else 224
    feed = {}
    for item in session.get_inputs():
        dims = list(item.shape)
        shape = []
        for index, dim in enumerate(dims):
            if isinstance(dim, int):
                shape.append(dim)
            elif index == 0:
                shape.append(1)
            elif len(dims) == 4:
                shape.append(3 if index == 1 else image_side)
            elif len(dims) == 2:
                shape.append(32)
            else:
                shape.append(1)
        if "float" in item.type:
            feed[item.name] = np.zeros(shape, dtype=np.float32)
        elif "int64" in item.type:
            feed[item.name] = np.ones(shape, dtype=np.int64)
        else:
            feed[item.name] = np.zeros(shape, dtype=np.float32)
    return feed


def capabilities_for(inputs, outputs, name: str = "") -> set[str]:
    """What the declared graph can plausibly do, from shapes alone.

    Shapes are evidence of *form*, not of skill: `object_detection` here means "this has the output
    signature of a detector", and accuracy still needs labelled frames. Two escape hatches are needed
    for real exports: some image models name their input `input`/`data` (the ONNX zoo) rather than
    `pixel_values`, and some detectors export fully symbolic shapes (`[batch, dim1, dim2]`), where the
    file name is the only signal left.
    """
    capabilities = {"onnx"}
    names = {str(item.get("name", "")) for item in inputs}
    types = [str(item.get("type", "")) for item in inputs]
    input_shapes = [list(item.get("shape") or []) for item in inputs]
    shapes = [list(item.get("shape") or []) for item in outputs]
    has_image = (
        bool(IMAGE_INPUT_NAMES & names)
        or any(len(shape) == 4 for shape in input_shapes)
        or any(len(shape) == 4 for shape in shapes)
    )
    text_only = bool(types) and all("int64" in kind for kind in types)
    detection = any(
        len(shape) == 3 and isinstance(shape[-1], int) and shape[-1] in DETECTION_TAIL
        for shape in shapes
    )
    if has_image and any(hint in name.lower() for hint in DETECTOR_NAME_HINTS):
        detection = True
    if text_only:
        capabilities.add("text_encoder")
    if has_image:
        capabilities.add("image_encoder")
        if detection:
            capabilities.add("object_detection")
        if any(
            len(shape) == 2 and isinstance(shape[-1], int) and shape[-1] > 100 for shape in shapes
        ):
            capabilities.add("frame_classifier")
    return capabilities


def probe_file(path: Path, *, runs: int = 12) -> dict:
    record = {
        "kind": "onnx",
        "name": path.stem,
        "file": str(path),
        "size_mb": round(path.stat().st_size / 1048576, 1),
        "ok": False,
        "capabilities": ["onnx"],
        "declared_capabilities": [],
        "inputs": [],
        "outputs": [],
        "metrics": {},
        "error": None,
    }
    onnxruntime = _load_runtime()
    try:
        session = onnxruntime.InferenceSession(str(path), providers=["CPUExecutionProvider"])
    except Exception as exc:  # noqa: BLE001 - a broken file is a result
        record["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
        return record

    inputs = [{"name": i.name, "shape": list(i.shape), "type": i.type} for i in session.get_inputs()]
    outputs = [{"name": o.name, "shape": list(o.shape), "type": o.type} for o in session.get_outputs()]
    record["inputs"] = inputs
    record["outputs"] = outputs
    record["declared_capabilities"] = sorted(capabilities_for(inputs, outputs, path.stem))

    try:
        feed = dummy_feed(session, path.stem)
        for _ in range(3):
            session.run(None, feed)
        times = []
        last = None
        for _ in range(max(3, int(runs))):
            started = time.perf_counter()
            last = session.run(None, feed)
            times.append((time.perf_counter() - started) * 1000.0)
        times.sort()
        record["metrics"] = {
            "p50_ms": round(times[len(times) // 2], 2),
            "p95_ms": round(times[min(len(times) - 1, int(round(0.95 * (len(times) - 1))))], 2),
            "runs": len(times),
        }
        record["output_shapes"] = [list(np.asarray(value).shape) for value in last]
        record["finite"] = bool(all(np.isfinite(np.asarray(value)).all() for value in last))
        record["ok"] = True
        # Only a model that actually ran gets to claim a capability; a broken graph keeps none.
        record["capabilities"] = sorted(capabilities_for(inputs, outputs, path.stem))
    except Exception as exc:  # noqa: BLE001 - the failure is the finding
        record["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
    return record


def probe_directory(root: str | Path, *, runs: int = 12) -> list[dict]:
    directory = Path(root)
    if not directory.is_dir():
        raise FileNotFoundError(f"not a directory: {directory}")
    return [probe_file(path, runs=runs) for path in sorted(directory.glob("*.onnx"))]


def save(records: list[dict], out: str | Path) -> Path:
    root = Path(out)
    root.mkdir(parents=True, exist_ok=True)
    for record in records:
        target = root / f"{record['name']}.json"
        target.write_text(json.dumps(record, indent=2), encoding="utf-8")
    return root


def render(record: dict) -> str:
    status = "ok  " if record.get("ok") else "FAIL"
    metrics = record.get("metrics") or {}
    latency = (
        "-"
        if not metrics
        else f"{metrics.get('p50_ms', 0):6.2f} / {metrics.get('p95_ms', 0):6.2f} ms"
    )
    caps = ",".join(record.get("capabilities") or []) or "-"
    detail = record.get("error") or ""
    return (
        f"{record['name']:28s} {status} {record.get('size_mb', 0):6.1f} MB  p50/p95 {latency:19s} "
        f"{caps:40s} {detail[:80]}"
    )

