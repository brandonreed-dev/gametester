"""Assemble resolver candidates from discovery plus the results on disk (FR-12.6).

The resolver never guesses a capability: `vision` comes from a projector or a grounding run that
actually answered, `ocr` from an OCR run that actually read something, `text` from being a servable
base, and the numbers come from the record that measured them. An unmeasured bundle is included with
`measured=False`, so it is visibly refused rather than silently trusted.
"""
from __future__ import annotations

import json
from pathlib import Path

from .resolver import Candidate


def _records(directory: str | Path | None) -> dict[str, dict]:
    if directory is None:
        return {}
    root = Path(directory)
    if not root.is_dir():
        return {}
    found: dict[str, dict] = {}
    for path in sorted(root.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(payload, dict) and isinstance(payload.get("name"), str):
            found[payload["name"]] = payload
    return found


def load_grounding(directory: str | Path | None) -> dict[str, dict]:
    return {name: record for name, record in _records(directory).items() if "metrics" in record}


def load_ocr(directory: str | Path | None) -> dict[str, dict]:
    return {
        name: record
        for name, record in _records(directory).items()
        if record.get("kind") == "ocr"
    }


def load_swaps(directory: str | Path | None) -> dict[str, float]:
    """Worst warm swap per alias, across every swap record in the directory."""
    times: dict[str, float] = {}
    for record in _records(directory).values():
        if record.get("kind") != "swap":
            continue
        for alias, seconds in (record.get("by_alias") or {}).items():
            if isinstance(seconds, (int, float)):
                times[alias] = max(times.get(alias, 0.0), float(seconds))
    return times


def load_text(directory: str | Path | None) -> dict[str, dict]:
    return {
        name: record
        for name, record in _records(directory).items()
        if record.get("kind") == "text"
    }


def load_embeddings(directory: str | Path | None) -> dict[str, dict]:
    return {
        name: record
        for name, record in _records(directory).items()
        if record.get("kind") == "embeddings"
    }


def load_onnx(directory: str | Path | None) -> dict[str, dict]:
    """ONNX probe records: one per file, with capabilities and latency, or an error."""
    return {
        name: record
        for name, record in _records(directory).items()
        if record.get("kind") == "onnx"
    }


def load_systemone(directory: str | Path | None) -> dict[str, dict]:
    """Calibrated-decision records (ADR-036): correct rate, Brier score and latency."""
    return {
        name: record
        for name, record in _records(directory).items()
        if record.get("kind") == "systemone"
    }


def candidates_from(
    bundles,
    grounding=None,
    ocr=None,
    swaps=None,
    text=None,
    embeddings=None,
    onnx=None,
    systemone=None,
) -> list[Candidate]:
    grounding = grounding or {}
    ocr = ocr or {}
    swaps = swaps or {}
    text = text or {}
    embeddings = embeddings or {}
    onnx = onnx or {}
    systemone = systemone or {}
    candidates: list[Candidate] = []

    for bundle in bundles:
        alias = bundle.alias
        if not bundle.usable or bundle.base is None:
            continue

        capabilities = {"text"}
        if bundle.projector is not None:
            capabilities.add("vision")
        accuracy = None
        p95 = None
        measured = False

        result = grounding.get(alias)
        if result is not None:
            measured = True
            metrics = result.get("metrics") or {}
            items = int(metrics.get("items") or 0)
            errors = int(metrics.get("errors") or 0)
            # Records written before the verdict field existed must not read as `scored`.
            verdict = metrics.get("verdict")
            if not verdict:
                verdict = (
                    "unsupported"
                    if items and errors >= items
                    else ("partial" if errors else "scored")
                )
            p95 = metrics.get("p95_ms") if p95 is None else p95
            if verdict in ("scored", "partial"):
                capabilities |= {"vision", "json"}
                accuracy = metrics.get("hit_rate")

        result = ocr.get(alias)
        if result is not None:
            measured = True
            metrics = result.get("metrics") or {}
            items = int(metrics.get("items") or 0)
            errors = int(metrics.get("errors") or 0)
            if items and errors < items:
                capabilities |= {"ocr", "vision"}
                p95 = metrics.get("p95_ms") if p95 is None else p95

        size_mb = bundle.size_bytes / (1024 * 1024) if bundle.size_bytes else None
        json_accuracy = None
        result = text.get(alias)
        if result is not None:
            measured = True
            metrics = result.get("metrics") or {}
            json_accuracy = metrics.get("actionable_rate")
            p95 = metrics.get("p95_ms") if p95 is None else p95
            # Half the tasks actionable is the floor for calling it a JSON-capable model.
            if json_accuracy is not None and json_accuracy >= 0.5:
                capabilities.add("json")

        result = embeddings.get(alias)
        if result is not None:
            measured = True
            metrics = result.get("metrics") or {}
            verdict = metrics.get("verdict")
            if verdict in ("scored", "degraded"):
                capabilities.add("embeddings")
                p95 = metrics.get("p95_ms") if p95 is None else p95
        notes = ""
        if "vision" in capabilities and bundle.projector is None:
            notes = "vision measured with an external projector; none is bundled"
        candidates.append(
            Candidate(
                alias=alias,
                capabilities=frozenset(capabilities),
                accuracy=accuracy,
                ocr_accuracy=(ocr.get(alias) or {}).get("metrics", {}).get("exact_rate"),
                json_accuracy=json_accuracy,
                p95_ms=p95,
                swap_s=swaps.get(alias),
                vram_mb=size_mb,
                ctx=bundle.info.context_length if bundle.info else None,
                measured=measured,
                notes=notes,
            )
        )

    for name, record in onnx.items():
        metrics = record.get("metrics") or {}
        candidates.append(
            Candidate(
                alias=name,
                capabilities=frozenset(record.get("capabilities") or ["onnx"]),
                p95_ms=metrics.get("p95_ms"),
                measured=True,
                notes=record.get("error") or "",
            )
        )

    for name, record in systemone.items():
        metrics = record.get("metrics") or {}
        verdict = metrics.get("verdict")
        capabilities = {"systemone"}
        if verdict in ("scored", "degraded"):
            capabilities.add("decision")
        candidates.append(
            Candidate(
                alias=name,
                capabilities=frozenset(capabilities),
                p95_ms=metrics.get("p95_ms"),
                measured=True,
                notes="" if verdict in ("scored", "degraded") else "decision probe failed",
            )
        )

    # An embeddings record can describe a model that is not a GGUF bundle at all (bge-small is an
    # ONNX file). Without this, a measured alias is refused as "not on disk" because it never became
    # a candidate. Bundles keep their own candidate from the loop above.
    known = {candidate.alias for candidate in candidates}
    for name, record in embeddings.items():
        if name in known:
            continue
        metrics = record.get("metrics") or {}
        if metrics.get("verdict") not in ("scored", "degraded"):
            continue
        candidates.append(
            Candidate(
                alias=name,
                capabilities=frozenset({"embeddings"}),
                p95_ms=metrics.get("p95_ms"),
                measured=True,
            )
        )
    return candidates
