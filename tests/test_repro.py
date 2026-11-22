"""Repro bundles: one manifest per defect, missing artifacts named (FR-9.8)."""
from __future__ import annotations

import json

from testerd.defects.detector import BugDetector
from testerd.defects.repro import build_bundle, bundles_for_report
from testerd.defects.scenario import (
    crash_evidence,
    perf_evidence,
    run_defect_scenario,
    softlock_evidence,
    visual_evidence,
)


def crash_bundle(tmp_path, **kwargs):
    evidence = crash_evidence()
    report = BugDetector().detect(evidence)
    defect = report.build_defects[0]
    return build_bundle(defect, evidence, tmp_path, **kwargs), defect, evidence


def _by_name(bundle):
    return {artifact.name: artifact for artifact in bundle.artifacts}


def test_a_crash_bundle_records_what_it_has_and_what_needs_a_device(tmp_path):
    bundle, _, _ = crash_bundle(tmp_path)
    artifacts = _by_name(bundle)

    assert artifacts["actions.json"].status == "present"
    assert artifacts["logcat.txt"].status == "present"
    assert artifacts["telemetry.jsonl"].status == "present"
    assert artifacts["metadata.json"].status == "present"
    for name in ("video.mp4", "perfetto.trace", "snapshot.avd"):
        assert artifacts[name].status == "missing"
        assert "device" in artifacts[name].detail or "emulator" in artifacts[name].detail

    assert not bundle.complete
    assert {artifact.name for artifact in bundle.missing()} >= {"video.mp4"}


def test_write_creates_the_manifest_and_only_the_present_artifacts(tmp_path):
    bundle, defect, _ = crash_bundle(tmp_path)
    directory = bundle.write()

    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    actions = json.loads((directory / "actions.json").read_text(encoding="utf-8"))

    assert manifest["defect_id"] == defect.defect_id
    assert manifest["signature"] == defect.signature
    assert manifest["replay"]["actions"] == defect.repro["actions"]
    assert actions["actions"] == defect.repro["actions"]
    assert not (directory / "video.mp4").exists()
    assert any(row["status"] == "missing" for row in manifest["artifacts"])


def test_the_log_slice_is_the_crash_excerpt(tmp_path):
    bundle, _, _ = crash_bundle(tmp_path)
    logcat = _by_name(bundle)["logcat.txt"].content

    assert "FATAL EXCEPTION" in logcat
    assert "NullPointerException" in logcat


def test_telemetry_is_windowed_and_sorted():
    evidence = softlock_evidence()
    report = BugDetector().detect(evidence)
    bundle = build_bundle(report.build_defects[0], evidence, "unused")

    rows = [
        json.loads(line)
        for line in _by_name(bundle)["telemetry.jsonl"].content.splitlines()
    ]

    assert rows, "the frozen window has states and inputs"
    assert all(row["t_ms"] >= 3_000.0 for row in rows)
    assert [row["t_ms"] for row in rows] == sorted(row["t_ms"] for row in rows)


def test_a_visual_defect_keeps_its_frame_timestamps(tmp_path):
    evidence = visual_evidence()
    report = BugDetector().detect(evidence)
    bundle = build_bundle(report.build_defects[0], evidence, tmp_path)

    frames = json.loads(_by_name(bundle)["frames/manifest.json"].content)

    assert frames["t_ms"] == [12_000.0, 12_200.0, 12_400.0]


def test_provided_artifacts_make_a_bundle_complete(tmp_path):
    video = tmp_path / "screen.mp4"
    video.write_bytes(b"fake video bytes")
    trace = tmp_path / "perfetto.trace"
    trace.write_bytes(b"trace")
    snapshot = tmp_path / "snapshot.avd"
    snapshot.write_bytes(b"snapshot")

    bundle, _, _ = crash_bundle(
        tmp_path,
        provided={"video.mp4": video, "perfetto.trace": trace, "snapshot.avd": snapshot},
    )
    artifacts = _by_name(bundle)

    assert artifacts["video.mp4"].status == "present"
    assert artifacts["video.mp4"].size_bytes == len(b"fake video bytes")
    assert artifacts["video.mp4"].path == str(video)


def test_metadata_carries_build_and_device(tmp_path):
    bundle, _, _ = crash_bundle(
        tmp_path, metadata={"build": "demo-42", "device": "emu-5554"}
    )

    assert bundle.manifest["metadata"]["build"] == "demo-42"
    assert bundle.manifest["metadata"]["device"] == "emu-5554"
    assert bundle.manifest["metadata"]["defect"]["class"] == "crash"


def test_one_bundle_per_build_defect_and_none_for_ux(tmp_path):
    scenario = run_defect_scenario()

    perf_bundles = bundles_for_report(
        scenario.report("perf"), scenario.evidences["perf"], tmp_path / "perf"
    )
    human_bundles = bundles_for_report(
        scenario.report("human"), scenario.evidences["human"], tmp_path / "human"
    )
    clean_bundles = bundles_for_report(
        scenario.report("clean"), scenario.evidences["clean"], tmp_path / "clean"
    )

    assert len(perf_bundles) == len(scenario.report("perf").build_defects) == 2
    assert human_bundles == ()
    assert clean_bundles == ()


def test_the_summary_names_every_missing_artifact(tmp_path):
    bundle, _, _ = crash_bundle(tmp_path)
    summary = bundle.summary()

    assert "artifacts" in summary
    assert "video.mp4" in summary
    assert "snapshot.avd" in summary


def test_bundles_are_deterministic(tmp_path):
    first, _, _ = crash_bundle(tmp_path)
    second, _, _ = crash_bundle(tmp_path)

    assert json.dumps(first.manifest, sort_keys=True) == json.dumps(
        second.manifest, sort_keys=True
    )


def test_cli_writes_bundles_and_can_require_completeness(tmp_path):
    from testerd.cli import main

    root = tmp_path / "repro"
    assert main(["repro-bundle", "--out", str(root)]) == 0
    assert list(root.rglob("manifest.json"))

    assert main(["repro-bundle", "--out", str(root), "--require-complete"]) == 1
