"""Repro bundles: the manifest that makes a defect replayable (FR-9.8).

A defect record says *what* went wrong; a bundle says *how to see it again*. The format is the point:
action trace, log slice, telemetry slice, frames, video, Perfetto trace, AVD snapshot, and the
device/build/model metadata they came from.

This environment has no device, so three artifacts cannot exist. They are listed as `missing` with the
reason, never omitted — a bundle that silently lacks video looks complete to a reader who does not
know better, and "replays to the same failure" would quietly become "contains some files". When a real
run supplies them through `provided=`, the same manifest marks them present with a size, and
`complete` becomes the honest answer to "can this be replayed?".
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .detector import RunEvidence
from .models import Defect

DEVICE_ONLY = {
    "video.mp4": "screen recording requires a device",
    "perfetto.trace": "a Perfetto trace requires a device",
    "snapshot.avd": "an AVD snapshot requires a running emulator",
}


@dataclass(frozen=True)
class Artifact:
    name: str
    required: bool
    status: str  # present | missing
    detail: str
    path: str | None = None
    size_bytes: int | None = None
    content: str | None = None

    def as_dict(self) -> dict:
        return {
            "name": self.name,
            "required": self.required,
            "status": self.status,
            "detail": self.detail,
            "path": self.path,
            "size_bytes": self.size_bytes,
        }


def _window(evidence: RunEvidence, low: float | None, high: float | None) -> tuple[float, float]:
    if low is None:
        return 0.0, evidence.duration_ms
    return float(low), float(high if high is not None else evidence.duration_ms)


def _telemetry(evidence: RunEvidence, low: float, high: float) -> str:
    rows: list[dict] = []
    rows += [
        {"t_ms": t, "kind": "state", "value": label}
        for t, label in evidence.states
        if low <= t <= high
    ]
    rows += [
        {"t_ms": t, "kind": "input", "value": kind}
        for t, kind in evidence.inputs
        if low <= t <= high
    ]
    rows += [
        {"t_ms": t, "kind": "progress", "value": value}
        for t, value in evidence.progress
        if low <= t <= high
    ]
    rows.sort(key=lambda row: (row["t_ms"], row["kind"]))
    return "\n".join(json.dumps(row, sort_keys=True) for row in rows)


def _metadata(defect: Defect, evidence: RunEvidence, extra: dict | None) -> dict:
    metadata = {
        "run_id": evidence.run_id,
        "mode": evidence.mode,
        "duration_ms": evidence.duration_ms,
        "defect": {
            "id": defect.defect_id,
            "signature": defect.signature,
            "class": defect.cls,
            "severity": defect.severity,
            "confidence": defect.confidence,
            "occurrences": defect.occurrences,
            "first_seen_ms": defect.first_seen_ms,
            "last_seen_ms": defect.last_seen_ms,
            "owner": defect.owner,
        },
    }
    metadata.update(extra or {})
    return metadata


def build_bundle(
    defect: Defect,
    evidence: RunEvidence,
    root: str | Path,
    *,
    metadata: dict | None = None,
    provided: dict | None = None,
) -> "ReproBundle":
    """Assemble the bundle for one defect. Pure: nothing is written until `write()`."""
    provided = {name: Path(path) for name, path in (provided or {}).items()}
    low, high = _window(evidence, defect.repro.get("from_ms"), defect.repro.get("to_ms"))
    directory = Path(root) / f"{evidence.run_id}-{defect.defect_id}"

    actions = defect.repro.get("actions") or []
    actions_text = json.dumps({"defect": defect.defect_id, "actions": actions}, indent=2)
    log_slice = _log_slice(evidence, low, high, defect)
    telemetry = _telemetry(evidence, low, high)
    frame_times = [
        float(flag["t_ms"])
        for flag in evidence.visual_flags
        if flag.get("t_ms") is not None
        and _frame_low(defect, low) <= float(flag["t_ms"]) <= _frame_high(defect, high)
    ]
    frames_text = json.dumps({"t_ms": frame_times}, indent=2)

    artifacts: list[Artifact] = [
        _text("actions.json", actions_text, bool(actions), "the action trace that led to the failure"),
        _text("logcat.txt", log_slice, bool(log_slice), "log lines in the replay window"),
        _text(
            "telemetry.jsonl",
            telemetry,
            bool(telemetry),
            "state, input and progress events in the window",
        ),
        _text(
            "frames/manifest.json",
            frames_text,
            bool(frame_times),
            "timestamps of keyframes in the window",
        ),
    ]

    for name, reason in DEVICE_ONLY.items():
        path = provided.get(name)
        if path is not None:
            size = path.stat().st_size if path.exists() else None
            artifacts.append(
                Artifact(name, True, "present", f"provided by the run ({size} bytes)", str(path), size)
            )
        else:
            artifacts.append(Artifact(name, True, "missing", reason))

    manifest_metadata = _metadata(defect, evidence, metadata)
    artifacts.append(
        _text(
            "metadata.json",
            json.dumps(manifest_metadata, indent=2, sort_keys=True),
            True,
            "run, build, device and model metadata",
        )
    )

    manifest = {
        "version": 1,
        "run_id": evidence.run_id,
        "defect_id": defect.defect_id,
        "signature": defect.signature,
        "title": defect.title,
        "replay": dict(defect.repro),
        "metadata": manifest_metadata,
        "artifacts": [artifact.as_dict() for artifact in artifacts],
    }
    return ReproBundle(
        defect_id=defect.defect_id,
        run_id=evidence.run_id,
        directory=directory,
        artifacts=tuple(artifacts),
        manifest=manifest,
    )


def _text(name: str, content: str, present: bool, detail: str) -> Artifact:
    if not present:
        return Artifact(name, True, "missing", f"{detail}: nothing recorded")
    return Artifact(name, True, "present", detail, content=content)


def _log_slice(evidence: RunEvidence, low: float, high: float, defect: Defect) -> str:
    """The crash's own lines when it has them; otherwise the window."""
    excerpt = defect.evidence.get("log_excerpt")
    if excerpt:
        return "\n".join(str(line) for line in excerpt)
    if not evidence.log_lines:
        return ""
    if not evidence.log_times_ms:
        return "\n".join(evidence.log_lines)
    lines = [
        line
        for line, when in zip(evidence.log_lines, evidence.log_times_ms)
        if when is not None and low <= when <= high
    ]
    return "\n".join(lines)


def _frame_low(defect: Defect, fallback: float) -> float:
    return defect.first_seen_ms if defect.first_seen_ms is not None else fallback


def _frame_high(defect: Defect, fallback: float) -> float:
    """Keyframes after the first occurrence still belong to the same defect."""
    return defect.last_seen_ms if defect.last_seen_ms is not None else fallback


@dataclass(frozen=True)
class ReproBundle:
    defect_id: str
    run_id: str
    directory: Path
    artifacts: tuple[Artifact, ...]
    manifest: dict = field(default_factory=dict)

    @property
    def complete(self) -> bool:
        """True only when every required artifact is present — i.e. it can be replayed."""
        return all(artifact.status == "present" for artifact in self.artifacts if artifact.required)

    def missing(self) -> tuple[Artifact, ...]:
        return tuple(artifact for artifact in self.artifacts if artifact.status != "present")

    def summary(self) -> str:
        present = sum(1 for artifact in self.artifacts if artifact.status == "present")
        missing = ", ".join(artifact.name for artifact in self.missing()) or "none"
        return f"{self.defect_id}: {present}/{len(self.artifacts)} artifacts · missing: {missing}"

    def as_dict(self) -> dict:
        return dict(self.manifest)

    def write(self) -> Path:
        self.directory.mkdir(parents=True, exist_ok=True)
        for artifact in self.artifacts:
            if artifact.status != "present" or artifact.content is None:
                continue
            target = self.directory / artifact.name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(artifact.content, encoding="utf-8")
        (self.directory / "manifest.json").write_text(
            json.dumps(self.manifest, indent=2, sort_keys=True), encoding="utf-8"
        )
        return self.directory


def bundles_for_report(
    report,
    evidence: RunEvidence,
    root: str | Path,
    *,
    metadata: dict | None = None,
    provided: dict | None = None,
) -> tuple[ReproBundle, ...]:
    """One bundle per build defect. UX findings are not defects and do not get one."""
    return tuple(
        build_bundle(defect, evidence, root, metadata=metadata, provided=provided)
        for defect in report.build_defects
    )
