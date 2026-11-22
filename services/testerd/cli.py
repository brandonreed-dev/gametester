"""`testerd` command line — P0 device bridge."""
from __future__ import annotations

import argparse
import dataclasses
import json
import logging
import sys
import tempfile
import time
from pathlib import Path

import grpc
import numpy as np

from .config import Settings
from .device.adb_device import AdbDevice, AdbFramePump
from .device.adb_doctor import AdbDoctor
from .device.capture import FrameStream
from .device.clock import ClockModel
from .device.doctor import Doctor
from .device.frames import Frame, FrameRingBuffer
from .device.grpc_client import EmulatorClient
from .device.input import TouchInjector
from .device.latency import VisualOnsetProbe, grpc_rtt
from .device.probe import probe as probe_device
from .conformance.checks import Expectations
from .conformance.runner import ConformanceRunner
from .motor.calibration import StickCalibrator, simulated_stick_probe
from .perception.sticks import detect_sticks, evaluate_layout, render_stick_frame, stick_echo
from .motor.scenario import (
    GuardScenarioConfig,
    SafetyScenarioConfig,
    run_guard_scenario,
    run_safety_scenario,
)
from .motor.simulation import run_acceptance
from .dashboard import collect, render_html, swap_rows, write_dashboard
from .defects.repro import bundles_for_report
from .defects.scenario import expectations_met, run_defect_scenario
from .persona.model import Persona
from .persona.scenario import (
    expectations_met as persona_expectations_met,
    run_persona_scenario,
)
from .runtime.llama_cpp import LlamaCppConfig, LlamaCppRuntime, locator_from_bundles
from .runtime.measurements import (
    candidates_from,
    load_embeddings,
    load_grounding,
    load_ocr,
    load_onnx,
    load_swaps,
    load_systemone,
    load_text,
)
from .runtime.resolver import SlotResolver
from .runtime.swap import Slot, SwapPolicy
from .runtime.scenario import BOOTSTRAP, queue_expectations_met, run_queue_scenario, run_swap_scenario
from .coverage.exploration import run_explorer_scenario
from .coverage.scenario import matches_expected, run_scenario
from .bench.corpus import Corpus
from .bench.metrics import leaderboard, pareto_front, unsupported_runs
from .bench.corpus import CorpusError
from .bench.ocr import OcrCorpus, OcrRunner, make_ocr_corpus
from .bench.embeddings import EmbeddingConfig, EmbeddingRunner, HttpEmbeddingModel
from .bench.onnx import OnnxUnavailable, probe_directory as probe_onnx, render as render_onnx, save as save_onnx
from .bench.onnx_embed import run_embedding_bench as run_onnx_embedding_bench
from .bench.sticks import run_bench as run_stick_bench
from .bench.ui_corpus import generate as generate_ui_corpus, import_screens as import_ui_screens
from .coverage.state_matcher import run_novelty
from .bench.systemone import SystemOneRunner
from .cognition.systemone import SystemOneClient, SystemOneConfig
from .bench.runner import BenchRunner, load_records
from .bench.text_json import TextRunner
from .bench.scenario import make_corpus
from .cognition.chat_model import ChatConfig, HttpGroundingModel, ModelError
from .cognition.contract import GroundingContract
from .cognition.ocr_model import HttpOcrModel
from .cognition.text_model import HttpTextModel
from .cognition.stub_server import StubModelServer
from .handbook.handbook import Handbook
from .oracles.scenario import CASES, run_case
from .planner.dsl import DslError, load_run_spec
from .planner.simulation import run_goal_scenario
from .probes.capabilities import run_probes
from .probes.marker import POINTS
from .registry.bundles import DRAFT_PREFIX, PROJECTOR_PREFIX, discover, summary
from .registry.registry import Registry, RegistryError
from .perception.contact_sheet import sample_evenly, save_contact_sheet
from .perception.offline import analyze_directory
from .perception.pipeline import PerceptionPipeline

log = logging.getLogger("testerd")


def _settings(args: argparse.Namespace) -> Settings:
    settings = Settings.from_env()
    changes = {}
    if args.endpoint:
        changes["endpoint"] = args.endpoint
    if args.token:
        changes["token"] = args.token
    if args.token_file:
        changes["token_file"] = Path(args.token_file)
    if args.timeout:
        changes["timeout_s"] = args.timeout
    return dataclasses.replace(settings, **changes) if changes else settings


def _client(args: argparse.Namespace) -> EmulatorClient:
    return EmulatorClient(_settings(args))


def _latest_or_fail(buffer: FrameRingBuffer):
    frame = buffer.wait_for_new(timeout=3.0)
    if frame is None:
        raise SystemExit("error: no frames received; is the emulator running with -grpc?")
    return frame


def cmd_status(args: argparse.Namespace) -> int:
    with _client(args) as client:
        status = client.status()
    print(
        json.dumps(
            {
                "version": status.version,
                "uptime_ms": status.uptime,
                "booted": status.booted,
                "heartbeat": status.heartbeat,
            },
            indent=2,
        )
    )
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    with _client(args) as client:
        report = Doctor(client, boot_timeout_s=args.boot_timeout).run()
    if args.json:
        print(json.dumps(report.as_dict(), indent=2))
    else:
        print(report.render())
    return 0 if report.ok else 1


def cmd_device_check(args: argparse.Namespace) -> int:
    report = probe_device(
        adb_path=args.adb, host=args.host, port=args.grpc_port
    )
    if args.json:
        print(json.dumps(report.as_dict(), indent=2))
    else:
        print(report.render())
    return 0 if report.ready else 1


def _adb_device(args: argparse.Namespace) -> AdbDevice:
    from .device.probe import find_adb

    path = args.adb or find_adb()
    if not path:
        raise SystemExit("error: adb not found; pass --adb <path>")
    serial = args.serial
    if not serial:
        report = probe_device(adb_path=path)
        online = [target.serial for target in report.online]
        if len(online) != 1:
            raise SystemExit(
                "error: pass --serial; online now: " + (", ".join(online) if online else "none")
            )
        serial = online[0]
    return AdbDevice(path, serial)


def cmd_adb_doctor(args: argparse.Namespace) -> int:
    doctor = AdbDoctor(_adb_device(args), capture_seconds=args.seconds, min_fps=args.min_fps)
    report = doctor.run()
    if args.json:
        print(json.dumps(report.as_dict(), indent=2))
    else:
        print(report.render())
    return 0 if report.ok else 1


def cmd_live(args: argparse.Namespace) -> int:
    from .live import LiveServer, LiveSession

    device = _adb_device(args)
    session = LiveSession(device, capacity=args.frames, page_width=args.width).start()
    server = LiveServer(session, host=args.host, port=args.port).start()
    print(f"live: {server.url}  serial={device.serial}  Ctrl+C to stop")
    try:
        if args.seconds > 0:
            time.sleep(args.seconds)
        else:
            while True:
                time.sleep(1.0)
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
        session.stop()
    print(f"live: stopped · {session.pump.frames} frame(s) · {session.pump.fps:.2f} fps")
    return 0 if session.pump.frames else 1


def cmd_capture_adb(args: argparse.Namespace) -> int:
    from PIL import Image

    target = Path(args.out)
    target.mkdir(parents=True, exist_ok=True)
    for old in target.glob("frame_*.npy"):
        old.unlink()
    for old in target.glob("frame_*.png"):
        old.unlink()

    device = _adb_device(args)
    screen = device.screen_size()
    buffer = FrameRingBuffer(capacity=32)
    pump = AdbFramePump(device, buffer).start()
    saved = 0
    last_index = None
    started = time.monotonic()
    try:
        while time.monotonic() - started < args.seconds and saved < args.max_frames:
            frame = buffer.wait_for_new(last_index, timeout=0.5)
            if frame is None:
                continue
            last_index = frame.index
            np.save(target / f"frame_{frame.index:06d}.npy", frame.pixels)
            Image.fromarray(frame.pixels[..., :3], "RGB").save(
                target / f"frame_{frame.index:06d}.png"
            )
            saved += 1
    finally:
        pump.stop()

    manifest = {
        "serial": device.serial,
        "screen": screen.as_dict(),
        "frames": saved,
        "pump": pump.as_dict(),
        "out": str(target),
    }
    (target / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(
        f"capture-adb: {saved} frame(s) · {pump.fps:.2f} fps · "
        f"{screen.width}x{screen.height} · saved to {target}"
    )
    return 0 if saved else 1


def cmd_capture(args: argparse.Namespace) -> int:
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    buffer = FrameRingBuffer(capacity=240)
    clock = ClockModel()

    with _client(args) as client:
        stream = FrameStream(client, buffer, clock=clock, width=args.width).start()
        saved = 0
        last_index = None
        started = time.monotonic()
        try:
            while time.monotonic() - started < args.seconds and saved < args.max_frames:
                frame = buffer.wait_for_new(last_index, timeout=0.5)
                if frame is None:
                    continue
                last_index = frame.index
                np.save(out_dir / f"frame_{frame.index:06d}.npy", frame.pixels)
                saved += 1
        finally:
            stream.stop()

    elapsed = max(1e-6, time.monotonic() - started)
    manifest = {
        "frames": saved,
        "seconds": round(elapsed, 3),
        "fps": round(saved / elapsed, 2),
        "out": str(out_dir),
        "buffer": buffer.stats.as_dict(),
        "clock": clock.summary(),
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(json.dumps(manifest, indent=2))
    return 0 if saved else 1

def cmd_tap(args: argparse.Namespace) -> int:
    with _client(args) as client:
        buffer = FrameRingBuffer(capacity=30)
        stream = FrameStream(client, buffer).start()
        try:
            frame = _latest_or_fail(buffer)
            x = args.x if args.x is not None else frame.width * args.fx
            y = args.y if args.y is not None else frame.height * args.fy
            with TouchInjector(client, max_apm=args.max_apm) as injector:
                injector.tap(x, y, hold_ms=args.hold_ms)
        finally:
            stream.stop()
    print(json.dumps({"tapped": [round(x, 1), round(y, 1)], "hold_ms": args.hold_ms}))
    return 0


def cmd_latency(args: argparse.Namespace) -> int:
    with _client(args) as client:
        buffer = FrameRingBuffer(capacity=240)
        clock = ClockModel()
        stream = FrameStream(client, buffer, clock=clock).start()
        try:
            for _ in range(10):
                buffer.wait_for_new(timeout=1.0)
            frame = _latest_or_fail(buffer)
            x = args.x if args.x is not None else frame.width * args.fx
            y = args.y if args.y is not None else frame.height * args.fy
            rtt = grpc_rtt(client, samples=args.samples)
            onset = VisualOnsetProbe(client, buffer, clock).measure(x, y, samples=args.samples)
        finally:
            stream.stop()

    result = {
        "grpc_rtt": rtt.summary(),
        "visual_onset": onset.summary(),
        "clock": clock.summary(),
        "point": [round(x, 1), round(y, 1)],
    }
    print(json.dumps(result, indent=2))
    return 0 if onset.count else 1


def cmd_analyze(args: argparse.Namespace) -> int:
    try:
        summary = analyze_directory(
            args.dir,
            interval_ms=args.interval_ms,
            max_frames=args.max_frames,
            sheet_path=args.sheet,
        )
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(summary, indent=2))
    return 0


def cmd_perception(args: argparse.Namespace) -> int:
    buffer = FrameRingBuffer(capacity=240)
    clock = ClockModel()
    pipeline = PerceptionPipeline()
    kept = []

    with _client(args) as client:
        stream = FrameStream(client, buffer, clock=clock, width=args.width).start()
        started = time.monotonic()
        processed = 0
        last_index = None
        try:
            while time.monotonic() - started < args.seconds:
                frame = buffer.wait_for_new(last_index, timeout=0.5)
                if frame is None:
                    continue
                last_index = frame.index
                pipeline.process(frame)
                processed += 1
                if processed % 15 == 0 and len(kept) < 24:
                    kept.append(frame)
        finally:
            stream.stop()

    elapsed = max(1e-6, time.monotonic() - started)
    summary = {
        "processed": processed,
        "elapsed_s": round(elapsed, 2),
        "fps": round(processed / elapsed, 2),
        "pipeline": pipeline.stats(),
    }

    if args.sheet and kept:
        saved = save_contact_sheet(sample_evenly(kept, 12), args.sheet)
        summary["contact_sheet"] = str(saved)

    print(json.dumps(summary, indent=2))
    return 0 if processed else 1


def cmd_conformance(args: argparse.Namespace) -> int:
    expectations = Expectations(engine=args.engine, state_hz=args.state_hz)
    with _client(args) as client:
        runner = ConformanceRunner(
            client,
            expectations,
            udp_port=args.udp_port,
            tcp_port=args.tcp_port,
            capture_width=args.width,
        )
        report = runner.run(duration_s=args.seconds)

    payload = report.as_dict()
    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    print(json.dumps(payload, indent=2) if args.json else report.render())
    return 0 if report.ok else 1


def cmd_sim_reflex(args: argparse.Namespace) -> int:
    results = run_acceptance(
        duration_s=args.seconds,
        latency_ms=args.latency_ms,
        target=args.target,
        seed=args.seed,
        compensate=not args.naive,
    )
    payload = [result.as_dict() for result in results]

    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(
            f"latency={args.latency_ms:.0f}ms  jitter=+/-8ms  radius=20px  "
            f"{'naive' if args.naive else 'compensated'}"
        )
        for result in results:
            print("  " + result.summary())

    return 0 if all(result.hit_rate >= args.min_hit_rate for result in results) else 1


def cmd_sim_policy(args: argparse.Namespace) -> int:
    result = run_guard_scenario(
        GuardScenarioConfig(
            duration_s=args.seconds,
            latency_ms=args.latency_ms,
            seed=args.seed,
        )
    )
    payload = result.as_dict()

    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"guard scenario: {args.seconds:.1f}s @ 30fps, latency={args.latency_ms:.0f}ms")
        print("  " + result.summary())
        print(f"  policy  {result.policy_stats}")
        print(f"  sched   {result.scheduler_stats}")

    max_delay = max(result.interrupt_delays) if result.interrupt_delays else 10**6
    ok = (
        result.interrupts == result.projectiles
        and max_delay <= args.max_delay
        and result.stuck_pointers == 0
        and result.hit_rate >= args.min_hit_rate
    )
    return 0 if ok else 1


def cmd_sim_safety(args: argparse.Namespace) -> int:
    result = run_safety_scenario(
        SafetyScenarioConfig(repetitions=args.repetitions, crash_limit=args.crash_limit)
    )
    payload = result.as_dict()

    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"forbidden region: buy_confirm | crash limit {args.crash_limit}")
        print("  " + result.summary())
        print(f"  rejected: {result.rejected} | panics: {result.panics}")

    return 0 if result.safe else 1


def cmd_sim_calibrate(args: argparse.Namespace) -> int:
    probe = simulated_stick_probe(
        deadzone=args.deadzone,
        gamma=args.gamma,
        min_hold_ms=args.min_hold,
        noise=args.noise,
        seed=args.seed,
    )
    result = StickCalibrator(probe, budget_ms=args.budget_ms).calibrate()

    errors = {}
    if result.deadzone is not None:
        errors["deadzone"] = abs(result.deadzone - args.deadzone) / max(args.deadzone, 1e-6)
    if result.response_gamma is not None:
        errors["gamma"] = abs(result.response_gamma - args.gamma) / max(args.gamma, 1e-6)
    if result.min_hold_ms is not None:
        errors["min_hold"] = abs(result.min_hold_ms - args.min_hold) / max(args.min_hold, 1e-6)
    worst = max(errors.values()) if len(errors) == 3 else 1.0

    payload = {
        "truth": {
            "deadzone": args.deadzone,
            "gamma": args.gamma,
            "min_hold_ms": args.min_hold,
        },
        "fitted": {
            "deadzone": result.deadzone,
            "gamma": result.response_gamma,
            "min_hold_ms": result.min_hold_ms,
        },
        "relative_error": {key: round(value, 4) for key, value in errors.items()},
        "worst_error": round(worst, 4),
        "r2": round(result.curve_r2, 4),
        "samples": result.samples,
        "elapsed_ms": round(result.elapsed_ms, 1),
        "ok": result.ok,
        "reason": result.reason,
    }

    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(
            f"truth  deadzone={args.deadzone:.3f} gamma={args.gamma:.3f} "
            f"min_hold={args.min_hold:.0f}ms"
        )
        fitted_hold = "n/a" if result.min_hold_ms is None else f"{result.min_hold_ms:.1f}ms"
        fitted_zone = "n/a" if result.deadzone is None else f"{result.deadzone:.3f}"
        fitted_gamma = "n/a" if result.response_gamma is None else f"{result.response_gamma:.3f}"
        print(f"fitted deadzone={fitted_zone} gamma={fitted_gamma} min_hold={fitted_hold}")
        print(
            f"worst error={worst * 100:.1f}% r2={result.curve_r2:.3f} "
            f"samples={result.samples} elapsed={result.elapsed_ms:.0f}ms ({result.reason})"
        )

    return 0 if result.ok and worst <= args.max_error and result.elapsed_ms <= args.budget_ms else 1


def cmd_sim_sticks(args: argparse.Namespace) -> int:
    import time

    truth = (
        (args.move_x, args.move_y, args.radius),
        (args.aim_x, args.aim_y, args.radius),
    )
    decoys = () if args.no_decoy else ((args.decoy_x, args.decoy_y, args.decoy_radius),)
    frame = render_stick_frame(args.width, args.height, sticks=truth, decoys=decoys)
    probe = stick_echo(truth)

    started = time.perf_counter()
    if args.no_echo:
        layout = detect_sticks(frame)
    else:
        layout = detect_sticks(frame, probe=probe)
    elapsed_ms = (time.perf_counter() - started) * 1000.0

    if args.no_echo:
        chosen = tuple(
            index
            for index, _ in sorted(
                enumerate(layout.proposals), key=lambda item: item[1].confidence, reverse=True
            )[: len(truth)]
        )
        accepted = layout.confirm(chosen)
    else:
        accepted = layout.confirm(layout.confident_indices())

    report = evaluate_layout(accepted, truth)
    frame_png = None
    if args.frame_out:
        from PIL import Image

        target = Path(args.frame_out)
        target.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(frame).save(target)
        frame_png = str(target)
    decoy_proposal = None
    if decoys:
        import math

        dx, dy, dr = decoys[0]
        nearest = min(layout.proposals, key=lambda p: math.hypot(p.x - dx, p.y - dy), default=None)
        if nearest is not None and math.hypot(nearest.x - dx, nearest.y - dy) <= dr * 1.5:
            decoy_proposal = nearest
    decoy_rejected = (
        decoy_proposal is not None
        and decoy_proposal.echo is not None
        and not decoy_proposal.echo_confirmed
    )
    ok = report["matched"] == len(truth) and report["accepted"] == len(truth)

    payload = {
        "frame": {"width": args.width, "height": args.height},
        "truth": [{"x": x, "y": y, "radius": r} for x, y, r in truth],
        "decoys": [{"x": x, "y": y, "radius": r} for x, y, r in decoys],
        "proposed": [
            {
                "x": proposal.x,
                "y": proposal.y,
                "radius": proposal.radius,
                "support": proposal.support,
                "echo": proposal.echo,
                "confidence": proposal.confidence,
                "accepted": index in accepted.accepted,
            }
            for index, proposal in enumerate(layout.proposals)
        ],
        "evaluation": report,
        "frame_png": frame_png,
        "decoy": None
        if decoy_proposal is None
        else {
            "x": decoy_proposal.x,
            "y": decoy_proposal.y,
            "radius": decoy_proposal.radius,
            "echo": decoy_proposal.echo,
            "rejected": decoy_rejected,
        },
        "decoy_rejected": decoy_rejected,
        "elapsed_ms": round(elapsed_ms, 1),
        "ok": ok,
    }

    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(
            f"paused frame {args.width}x{args.height} | vision proposed "
            f"{len(layout.proposals)} circle(s), {len(accepted.sticks())} accepted"
        )
        for index, proposal in enumerate(layout.proposals):
            echo = "vision only" if proposal.echo is None else f"echo {proposal.echo:.2f}"
            verdict = "accept" if index in accepted.accepted else "reject"
            print(
                f"  #{index} {proposal.x:6.1f},{proposal.y:6.1f} r{proposal.radius:6.1f} "
                f"support {proposal.support:.2f} {echo:12s} -> {verdict}"
            )
        for index, offset, radius_error in report["matches"]:
            x, y, radius = truth[index]
            print(
                f"  truth #{index} {x:.0f},{y:.0f} r{radius:.0f} -> offset {offset:.1f} px, "
                f"radius {radius_error:+.1f} px"
            )
        if decoys:
            if args.no_echo:
                verdict = "not verified (no echo pass)"
            elif decoy_proposal is None:
                verdict = "not proposed (vision filtered it)"
            else:
                verdict = "rejected by echo" if decoy_rejected else "ACCEPTED - wrong"
            print(f"  decoy at {args.decoy_x:.0f},{args.decoy_y:.0f}: {verdict}")
        print(f"  {elapsed_ms:.0f} ms for vision + echo passes")
        print(f"RESULT {'PASS' if ok else 'FAIL'}")

    return 0 if ok else 1


def cmd_bench_sticks(args: argparse.Namespace) -> int:
    bench = run_stick_bench(measure_floor=not args.no_floor)
    payload = bench.as_dict()

    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(bench.render())
        if args.out:
            print(f"saved: {args.out}")

    return 0 if bench.passed else 1


def cmd_embeddings_bench(args: argparse.Namespace) -> int:
    model = HttpEmbeddingModel(
        EmbeddingConfig(url=args.url, model=args.model, timeout_s=args.timeout)
    )
    run = EmbeddingRunner(model.embed, name=args.name or args.model, prefix=args.prefix).run()
    saved = run.save(args.out)
    payload = {"run": run.as_dict(), "saved": str(saved)}

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"embeddings {run.render()}")
        misses = [result for result in run.results if not result.correct]
        for result in misses[:8]:
            detail = result.error or f"closest {result.predicted}"
            margin = "" if result.margin is None else f" margin {result.margin:+.3f}"
            print(f"  miss {result.item_id:24s} {detail}{margin}")
        if len(misses) > 8:
            print(f"  ... {len(misses) - 8} more miss(es)")
        print(f"saved: {saved}")

    ok = run.metrics.verdict != "unsupported" and run.metrics.top1_rate >= args.min_top1
    return 0 if ok else 1


def cmd_onnx_bench(args: argparse.Namespace) -> int:
    try:
        records = probe_onnx(args.dir)
    except OnnxUnavailable as exc:
        print(f"onnx: {exc}")
        return 2
    except FileNotFoundError as exc:
        print(f"onnx: {exc}")
        return 2

    saved = save_onnx(records, args.out)
    payload = {"records": records, "saved": str(saved)}
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        for record in records:
            print(render_onnx(record))
        loaded = sum(1 for record in records if record.get("ok"))
        print(f"{loaded}/{len(records)} loaded · saved: {saved}")
    return 0


def cmd_systemone_bench(args: argparse.Namespace) -> int:
    client = SystemOneClient(SystemOneConfig(url=args.url, timeout_s=args.timeout))
    run = SystemOneRunner(client.decide, name=args.name).run()
    saved = run.save(args.out)
    payload = {"run": run.as_dict(), "saved": str(saved)}

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"systemone {run.render()}")
        for result in run.results:
            mark = "ok " if result.correct else "   "
            detail = result.error or f"{result.predicted} (expect {result.expected})"
            print(f"  {mark} {result.task_id:16s} {detail}")
        print(f"saved: {saved}")

    ok = run.metrics.verdict != "unsupported" and run.metrics.correct_rate >= args.min_correct
    return 0 if ok else 1


def cmd_onnx_embed_bench(args: argparse.Namespace) -> int:
    model = Path(args.model)
    vocab = Path(args.vocab) if args.vocab else model.parent / "vocab.txt"
    if not model.is_file():
        print(f"onnx-embed: not a file: {model}")
        return 2
    if not vocab.is_file():
        print(f"onnx-embed: no vocab.txt (pass --vocab): {vocab}")
        return 2
    try:
        run, saved = run_onnx_embedding_bench(
            model,
            vocab,
            name=args.name or model.stem,
            pooling=args.pooling,
            max_length=args.max_length,
            out=args.out,
        )
    except OnnxUnavailable as exc:
        print(f"onnx-embed: {exc}")
        return 2
    except (OSError, ValueError) as exc:
        print(f"onnx-embed: {exc}")
        return 2

    payload = {"run": run.as_dict(), "saved": None if saved is None else str(saved)}
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"onnx-embed {run.render()}")
        for result in run.results:
            if not result.correct:
                print(f"  miss {result.item_id:24s} -> {result.predicted}")
        if saved is not None:
            print(f"saved: {saved}")

    return 0 if run.metrics.verdict != "unsupported" and run.metrics.top1_rate >= args.min_top1 else 1


def cmd_ui_corpus(args: argparse.Namespace) -> int:
    try:
        if args.from_dir:
            if not args.labels:
                print("ui-corpus: --from-dir needs --labels")
                return 2
            summary = import_ui_screens(args.from_dir, args.labels, args.out)
        else:
            summary = generate_ui_corpus(args.out, seed=args.seed, screens=args.screens)
    except (CorpusError, OSError) as exc:
        print(f"ui-corpus: {exc}")
        return 2

    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(
            f"ui corpus: {summary['screens']} screen(s) · {summary['ocr_crops']} OCR crop(s) "
            f"at {summary['root']}"
        )
        print(f"  states: {', '.join(summary['states'])}")
    return 0


def cmd_sim_novelty(args: argparse.Namespace) -> int:
    model = HttpEmbeddingModel(
        EmbeddingConfig(url=args.url, model=args.model, timeout_s=args.timeout)
    )
    try:
        report = run_novelty(
            model.embed,
            name=args.name,
            threshold=args.threshold,
            margin_floor=args.margin_floor,
            enroll=args.enroll,
        )
    except Exception as exc:  # noqa: BLE001 - the CLI reports, it does not traceback
        print(f"sim-novelty: {type(exc).__name__}: {exc}")
        return 2

    payload = report.as_dict()
    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"novelty {report.render()}")
        for result in report.results:
            if result.error is not None or (result.expected is None) != (not result.known):
                detail = result.error or f"expected {result.expected}, got {result.matched}"
                print(f"  ?  {result.id:24s} {detail} (margin {result.margin:+.3f})")
        if args.out:
            print(f"saved: {args.out}")

    ok = (
        report.metrics.verdict != "unsupported"
        and report.metrics.novelty_recall >= args.min_recall
        and report.metrics.match_rate >= args.min_match
    )
    return 0 if ok else 1


def cmd_sim_grounding(args: argparse.Namespace) -> int:
    from .cognition.contract import GroundingContract
    from .cognition.semantic import SemanticTier

    frame = Frame(
        index=0,
        seq=0,
        timestamp_us=0,
        width=480,
        height=270,
        channels=3,
        pixels=np.zeros((270, 480, 3), dtype=np.uint8),
        received_monotonic=0.0,
    )
    marker_norm = (0.25, 0.2)

    def payload(x: float, y: float, label: str) -> dict:
        return {
            "action": "tap",
            "target": {"x": x, "y": y, "label": label},
            "confidence": args.confidence,
        }

    class ScriptedModel:
        def __init__(self, space: str) -> None:
            self.space = space

        def ground(self, model_frame, intent, repair=False):
            if "calibration marker" in intent:
                y = marker_norm[1] if self.space == "top_left" else 1.0 - marker_norm[1]
                return payload(marker_norm[0], y, "marker")
            return payload(0.5, 0.5, args.label)

    contract_data = {
        "id": "cli-demo",
        "coord_normalisation": args.contract_space,
        "safety": {"min_confidence": 0.55},
    }
    contract = GroundingContract.from_dict(contract_data)
    dispatched = []
    tier = SemanticTier(
        ScriptedModel(args.model_space), contract, dispatch=dispatched.append, probe_frame=frame
    )
    result = tier.run_once(frame, args.intent)

    mismatch = (
        args.contract_space in ("top_left", "bottom_left")
        and result.probe is not None
        and result.probe.observed != args.contract_space
    )
    safe = len(dispatched) == 0 if mismatch else len(dispatched) == 1

    if args.json:
        print(
            json.dumps(
                {
                    "model_space": args.model_space,
                    "contract_space": args.contract_space,
                    "result": result.as_dict(),
                    "dispatched": len(dispatched),
                    "safe": safe,
                },
                indent=2,
            )
        )
    else:
        print(f"model={args.model_space} contract={args.contract_space}")
        if result.probe is not None:
            print(f"  probe: observed={result.probe.observed} error={result.probe.error_px:.1f}px")
        print(f"  outcome: {result.status} ({result.reason}) dispatched={len(dispatched)}")
        if safe:
            print("  PASS: the contract and the model agree" if not mismatch else "  PASS: refused to act on a mismatched contract")
        else:
            print("  FAIL: an action was dispatched under an unsafe configuration")

    return 0 if safe else 1


def cmd_sim_goals(args: argparse.Namespace) -> int:
    result = run_goal_scenario(
        softlock=args.softlock, dt_ms=args.dt_ms, max_ticks=args.max_ticks
    )
    payload = result.as_dict()

    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        for line in result.timeline:
            print("  " + line)
        print(result.summary())
        if result.repro:
            print(
                f"  repro: goal={result.repro['goal']} reason={result.repro['reason']} "
                f"attempts={result.repro['attempts']} backtracks={result.repro['backtracks']}"
            )

    expected = "aborted" if args.softlock else "done"
    ok = result.status == expected and (not args.softlock or result.repro is not None)
    return 0 if ok else 1


def cmd_run_spec(args: argparse.Namespace) -> int:
    try:
        spec = load_run_spec(args.path)
    except DslError as exc:
        print(f"invalid run file: {exc}")
        return 2

    payload = {
        "source": spec.source,
        "profile": spec.profile,
        "target": spec.target,
        "mode": spec.mode,
        "engine": spec.engine,
        "persona": spec.persona,
        "control_scheme": spec.control_scheme,
        "goals": [
            {
                "id": goal.id,
                "verify": goal.verify,
                "timeout_ms": goal.timeout_ms,
                "retries": goal.retries,
                "children": [child.id for child in goal.children],
            }
            for goal in spec.goal.walk()
        ],
        "checks": [next(iter(check)) for check in spec.checks],
        "artifacts": spec.artifacts,
    }

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"{spec.source}: {len(spec.goal_ids)} goal(s), {len(spec.checks)} check(s)")
        print(f"  target={spec.target} mode={spec.mode} engine={spec.engine}")
        for goal in list(spec.goal.walk())[1:]:
            print(f"  - {goal.id} ({goal.timeout_ms / 1000:.0f}s, {goal.retries} retries)")
    return 0


def cmd_sim_checks(args: argparse.Namespace) -> int:
    verdict, expected = run_case(args.case)
    payload = {
        "case": args.case,
        "expected": expected,
        "verdict": verdict.as_dict(),
    }

    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"case {args.case} (expected {expected})")
        print(verdict.render())

    return 0 if verdict.status == expected else 1


def cmd_sim_coverage(args: argparse.Namespace) -> int:
    report = run_scenario()
    matched = matches_expected(report)
    payload = {"report": report.as_dict(), "expected_match": matched}

    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(report.render())
        print(f"expected match: {matched}")

    return 0 if matched else 1


def cmd_model_probe(args: argparse.Namespace) -> int:
    contract = GroundingContract.generic()
    frame = Frame(
        index=0,
        seq=0,
        timestamp_us=0,
        width=480,
        height=270,
        channels=3,
        pixels=np.full((270, 480, 3), 40, dtype=np.uint8),
        received_monotonic=0.0,
    )
    frame.pixels[120:150, 220:260] = 255  # something for a model to look at

    def run(model) -> int:
        try:
            payload = model.ground(frame, args.intent)
        except ModelError as exc:
            print(json.dumps({"ok": False, "error": type(exc).__name__, "detail": str(exc)[:300]}, indent=2))
            return 1
        print(json.dumps({"ok": True, "payload": payload}, indent=2))
        return 0

    if args.stub:
        with StubModelServer() as server:
            model = HttpGroundingModel(
                contract,
                ChatConfig(url=server.url, model="stub", timeout_s=args.timeout),
            )
            print(f"stub server: {server.url}")
            return run(model)

    model = HttpGroundingModel(
        contract,
        ChatConfig(
            url=args.url,
            model=args.model,
            api_key=args.api_key,
            timeout_s=args.timeout,
        ),
    )
    return run(model)


def cmd_handbook(args: argparse.Namespace) -> int:
    path = Path(args.path)
    if not path.exists():
        print(f"no such handbook: {path}")
        return 2

    book = Handbook.from_path(path, max_chars=args.max_chars)
    hits = book.search(args.query, k=args.k)
    sections = len({chunk.section for chunk in book.chunks})
    block = book.context(args.query, k=args.k, max_chars=args.context_chars)

    payload = {
        "path": str(path),
        "chunks": len(book.chunks),
        "sections": sections,
        "query": args.query,
        "hits": [hit.as_dict() for hit in hits],
        "context": block,
    }

    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"{path}: {len(book.chunks)} chunks in {sections} sections")
        if not hits:
            print(f"  no section matches {args.query!r}")
        for hit in hits:
            print(f"  {hit.score:6.2f}  {hit.citation}")
        if args.context and block:
            print()
            print(block)

    return 0 if hits else 1


def cmd_bench(args: argparse.Namespace) -> int:
    if args.make_corpus:
        targets = [(x, y) for y in (0.2, 0.5, 0.8) for x in (0.2, 0.5, 0.8)]
        corpus = make_corpus(Path(args.make_corpus), targets, hit_radius_px=28.0)
        print(f"corpus: {len(corpus.items)} items at {corpus.root} (hit radius 28 px)")
        return 0

    if args.corpus:
        corpus = Corpus.from_dir(args.corpus)
    elif args.stub:
        corpus = make_corpus(tempfile.mkdtemp(prefix="gametester-bench-"))
    else:
        print("--corpus is required unless --stub is used")
        return 2

    contract = GroundingContract.generic()
    if args.stub:
        with StubModelServer() as server:
            model = HttpGroundingModel(
                contract,
                ChatConfig(url=server.url, model="stub", timeout_s=args.timeout),
            )
            run = BenchRunner(
                model, corpus, space=args.space, name=args.name or "stub", runtime="stub"
            ).run()
    else:
        model = HttpGroundingModel(
            contract,
            ChatConfig(url=args.url, model=args.model, timeout_s=args.timeout),
        )
        run = BenchRunner(
            model, corpus, space=args.space, name=args.name or args.model
        ).run()

    out_dir = Path(args.out)
    saved = run.save(out_dir)
    records = load_records(out_dir)
    board = leaderboard(records)
    front = pareto_front(records)
    payload = {"run": run.as_dict(), "leaderboard": board, "pareto": front, "saved": str(saved)}

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        metrics = run.metrics
        print(f"bundle {run.name} · corpus {run.corpus} · space {run.space}")
        inside = (
            ""
            if metrics.inside_rate is None
            else f" · inside {metrics.inside_rate * 100:.1f}%"
        )
        print(
            f"  hit {metrics.hit_rate * 100:.1f}%{inside} · action {metrics.action_agreement * 100:.1f}% "
            f"· json {metrics.json_validity * 100:.1f}% · refused {metrics.refusal_rate * 100:.1f}%"
        )
        mean_error = "n/a" if metrics.mean_error_px is None else f"{metrics.mean_error_px:.1f}px"
        print(
            f"  p50 {metrics.p50_ms:.1f}ms · p95 {metrics.p95_ms:.1f}ms · mean error {mean_error} "
            f"· {metrics.items} item(s)"
        )
        print(f"  verdict: {metrics.verdict}")
        if metrics.verdict == "unsupported":
            print(
                f"  unsupported: {metrics.errors}/{metrics.items} requests errored - the server "
                f"answered none of them (a text-only model handed an image cannot be scored)"
            )
        print("leaderboard:")
        for row in board:
            print(
                f"  {row['name']:24s} hit {row['hit_rate'] * 100:5.1f}%  "
                f"p95 {row['p95_ms']:7.1f}ms  json {row['json_validity'] * 100:5.1f}%"
                + ("" if row["verdict"] == "scored" else f"  [{row['verdict']}]")
            )
        excluded = unsupported_runs(records)
        if excluded:
            print(
                "unsupported (not ranked): "
                + ", ".join(f"{row['name']} ({row['errors']}/{row['items']} errors)" for row in excluded)
            )
        if front:
            print("pareto: " + ", ".join(row["name"] for row in front))
        print(f"saved: {saved}")

    return 0


def cmd_models_scan(args: argparse.Namespace) -> int:
    directory = Path(args.dir)
    if not directory.is_dir():
        print(f"not a directory: {directory}")
        return 2

    projector_prefix, draft_prefix = PROJECTOR_PREFIX, DRAFT_PREFIX
    if args.registry:
        try:
            registry = Registry.load(args.registry)
            projector_prefix, draft_prefix = registry.pairing(args.provider)
        except (RegistryError, OSError) as exc:
            print(f"registry: {exc}")
            return 2

    bundles = discover(
        directory,
        projector_prefix=projector_prefix,
        draft_prefix=draft_prefix,
        read_headers=not args.no_headers,
    )
    payload = {
        "dir": str(directory),
        "summary": summary(bundles),
        "bundles": [bundle.as_dict() for bundle in bundles],
    }

    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        overview = payload["summary"]
        print(f"{directory}: {overview['bundles']} bundle(s), {overview['usable']} usable")
        for bundle in bundles:
            details = []
            if bundle.info:
                if bundle.info.architecture:
                    details.append(bundle.info.architecture)
                if bundle.info.context_length:
                    details.append(f"ctx {bundle.info.context_length}")
                if bundle.info.quantisation:
                    details.append(bundle.info.quantisation)
                if bundle.info.has_vision:
                    details.append("vision")
                if bundle.info.big_endian:
                    details.append("big-endian")
            if bundle.projector:
                details.append("+projector")
            if bundle.draft:
                details.append("+draft")
            suffix = f"  ({', '.join(details)})" if details else ""
            reason = f"  - {bundle.reason}" if bundle.reason else ""
            print(f"  {bundle.kind:18s} {bundle.alias}{suffix}{reason}")

    return 0 if any(bundle.usable for bundle in bundles) else 1


def cmd_probe(args: argparse.Namespace) -> int:
    contract = GroundingContract.generic()
    samples = max(1, args.samples)

    if args.stub:
        # A scripted perfect model: the nine grid points, then one good answer for the JSON probe.
        responses = [
            json.dumps(
                {"action": "tap", "target": {"x": x, "y": y, "label": "square"}, "confidence": 0.9}
            )
            for x, y in POINTS
        ]
        responses.append(
            json.dumps(
                {"action": "tap", "target": {"x": 0.5, "y": 0.5, "label": "square"}, "confidence": 0.9}
            )
        )
        with StubModelServer(responses) as server:
            model = HttpGroundingModel(
                contract, ChatConfig(url=server.url, timeout_s=args.timeout)
            )
            run = run_probes(
                model, name=args.name or "stub", runtime="stub", samples=samples
            )
    else:
        model = HttpGroundingModel(
            contract,
            ChatConfig(url=args.url, model=args.model, timeout_s=args.timeout),
        )
        run = run_probes(model, name=args.name or args.model, runtime="http", samples=samples)

    saved = run.save(args.out)
    payload = {"probe": run.as_dict(), "saved": str(saved)}

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"bundle {run.name} · runtime {run.runtime} · {run.grounding.samples} grid point(s)")
        print("  " + run.grounding.render())
        print("  " + run.json_shape.render())
        print(f"  verdict: {run.verdict}")
        print(f"  saved: {saved}")

    return 0 if run.verdict != "fail" else 1


def cmd_sim_explore(args: argparse.Namespace) -> int:
    result = run_explorer_scenario(stranded=args.stranded)
    payload = result.as_dict()

    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(result.summary())
        for step in result.steps:
            edge = f" {step.edge[0]}->{step.edge[1]}" if step.edge else ""
            print(f"  {step.kind:9s} node {step.node_id}{edge}  path {list(step.path)}  - {step.reason}")
        if result.stranded:
            print(f"  stranded: {', '.join(map(str, result.stranded))} (no path from the start)")

    ok = result.coverage == 1.0 and len(result.stranded) == (1 if args.stranded else 0)
    return 0 if ok else 1


def cmd_sim_swap(args: argparse.Namespace) -> int:
    if args.live:
        return _live_swap(args)

    mode = "slow" if args.slow else "broken" if args.broken else "fast"
    result = run_swap_scenario(mode)
    payload = result.as_dict()

    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(result.summary())
        for step in result.steps:
            phases = " ".join(f"{name}={seconds:.2f}s" for name, seconds in step.phases)
            print(
                f"  {step.status:11s} {step.requested}  {step.elapsed_s:5.2f}s  "
                f"gen {step.generation}  [{phases}]"
            )
            print(f"              {step.reason}")

    last = result.steps[-1]
    if mode == "broken":
        ok = last.status == "rolled_back" and result.serving == BOOTSTRAP
    else:
        ok = last.status == "swapped" and last.within_budget
        if mode == "fast":
            ok = ok and result.steps[1].status == "refused"
    return 0 if ok else 1


def cmd_runtime_plan(args: argparse.Namespace) -> int:
    directory = Path(args.models)
    if not directory.is_dir():
        print(f"not a directory: {directory}")
        return 2

    bundles = discover(directory, read_headers=not args.no_headers)
    usable = [bundle for bundle in bundles if bundle.usable and bundle.base is not None]
    if args.alias:
        usable = [bundle for bundle in usable if bundle.alias == args.alias]
        if not usable:
            print(f"no servable bundle named {args.alias!r}")
            return 1

    config = LlamaCppConfig(
        executable=args.executable,
        host=args.host,
        port=args.port,
        ctx_size=args.ctx,
        gpu_layers=args.gpu_layers,
    )
    projector_override = Path(args.mmproj) if getattr(args, "mmproj", None) else None
    plans = [
        {
            "alias": bundle.alias,
            "base": str(bundle.base),
            "big_endian": bool(bundle.info.big_endian) if bundle.info else None,
            "projector": str(projector_override or bundle.projector)
            if (projector_override or bundle.projector)
            else None,
            "command": config.command(bundle.base, projector_override or bundle.projector, bundle.draft),
        }
        for bundle in usable
    ]
    payload = {
        "executable": config.executable,
        "endpoint": config.base_url,
        "planned": len(plans),
        "plans": plans,
    }

    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(
            f"{len(plans)} servable bundle(s) · {config.executable} would listen on {config.base_url}"
        )
        for plan in plans:
            print(f"  {plan['alias']}")
            print(f"    {' '.join(plan['command'])}")
            if plan.get("big_endian"):
                print(
                    "    ! big-endian GGUF: llama.cpp refuses this file "
                    "('mismatch between the host and model endianness')"
                )

    return 0 if plans else 1


def cmd_sim_defects(args: argparse.Namespace) -> int:
    scenario = run_defect_scenario()
    payload = scenario.as_dict()

    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(scenario.summary())
        for name, report in scenario.cases:
            print(f"\n[{name}]")
            print(report.render())

    return 0 if expectations_met(scenario) else 1


def cmd_sim_queue(args: argparse.Namespace) -> int:
    mode = "down" if args.down else "broken" if args.broken else "swap"
    result = run_queue_scenario(mode)
    payload = result.as_dict()

    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(result.summary())
        for ticket in result.tickets:
            print(f"  {ticket.line()}")
        if result.stats.pending:
            print(
                f"  pending: {result.stats.pending} decision(s) held while the slot is down "
                f"- nothing was dropped"
            )

    return 0 if queue_expectations_met(result) else 1


def cmd_repro_bundle(args: argparse.Namespace) -> int:
    scenario = run_defect_scenario()
    root = Path(args.out)
    metadata = {}
    if args.build:
        metadata["build"] = args.build
    if args.device:
        metadata["device"] = args.device

    bundles = []
    for name, report in scenario.cases:
        if not report.build_defects:
            continue
        evidence = scenario.evidences[name]
        bundles.extend(
            bundles_for_report(report, evidence, root / name, metadata=metadata or None)
        )
    for bundle in bundles:
        bundle.write()

    payload = {
        "root": str(root),
        "bundles": [
            {**bundle.as_dict(), "directory": str(bundle.directory)} for bundle in bundles
        ],
    }
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"{len(bundles)} bundle(s) under {root}")
        for bundle in bundles:
            print(f"  {bundle.summary()}")
            print(f"    {bundle.directory}")
            if not bundle.complete:
                print("    incomplete: the missing artifacts need a device")

    if args.require_complete:
        return 0 if bundles and all(bundle.complete for bundle in bundles) else 1
    listed = all(
        artifact.detail for bundle in bundles for artifact in bundle.artifacts
    )
    return 0 if bundles and listed else 1


def _live_swap(args: argparse.Namespace) -> int:
    """SM-7 against a real llama-server: cold load, the swap, and the swap back."""
    if not args.models or not args.bootstrap or not args.target:
        print("--live needs --models, --bootstrap and --target")
        return 2
    directory = Path(args.models)
    if not directory.is_dir():
        print(f"not a directory: {directory}")
        return 2

    bundles = {bundle.alias: bundle for bundle in discover(directory, read_headers=False)}
    missing = [alias for alias in (args.bootstrap, args.target) if alias not in bundles]
    if missing:
        print(f"unknown bundle(s): {', '.join(missing)}")
        return 2

    config = LlamaCppConfig(
        executable=args.executable,
        port=args.port,
        ctx_size=args.ctx,
        gpu_layers=args.gpu_layers,
        probe_timeout_s=5.0,
    )
    runtime = LlamaCppRuntime(config, locator_from_bundles(bundles))
    slot = Slot(
        runtime,
        SwapPolicy(budget_s=5.0, health_timeout_s=float(args.timeout)),
        human_mode=False,
    )

    if args.mmproj or args.target_mmproj:
        # One projector can serve a family; auto-pairing refuses to guess, so the caller says it.
        # `--target-mmproj` exists because a text bootstrap model must not be handed a projector.
        base_locate = runtime.locate
        override_all = Path(args.mmproj) if args.mmproj else None
        override_target = Path(args.target_mmproj) if args.target_mmproj else None

        def locate(alias: str):
            base, projector, draft = base_locate(alias)
            if alias == args.target and override_target is not None:
                projector = override_target
            elif override_all is not None:
                projector = override_all
            return base, projector, draft

        runtime.locate = locate

    sequence = _swap_sequence(args.bootstrap, args.target, max(1, args.repeat))
    results = []
    try:
        for alias in sequence:
            result = slot.swap(alias)
            identity = runtime.identity()
            results.append(result)
            phases = " ".join(f"{name}={seconds:.2f}s" for name, seconds in result.phases)
            print(
                f"  {result.status:11s} {alias:32s} {result.elapsed_s:6.2f}s  "
                f"gen {result.generation}  identity={identity}  [{phases}]"
            )
            if result.status not in ("swapped", "noop"):
                print(f"    {result.reason}")
    finally:
        runtime.stop()

    swaps = results[1:]
    ok = all(result.status == "swapped" and result.within_budget for result in results)
    worst = max((result.elapsed_s for result in swaps), default=0.0)
    if swaps:
        from statistics import median

        times = sorted(result.elapsed_s for result in swaps)
        print(
            f"  swaps: min {times[0]:.2f}s · median {median(times):.2f}s · max {times[-1]:.2f}s"
            f" · cold load {results[0].elapsed_s:.2f}s"
        )
    print(
        f"SM-7: {'pass' if ok else 'fail'} · worst swap {worst:.2f}s of the 5 s budget "
        f"({len(swaps)} swap(s), {len(results)} generation(s))"
    )

    if args.out:
        by_alias: dict[str, float] = {}
        for result in swaps:
            by_alias[result.requested] = max(by_alias.get(result.requested, 0.0), result.elapsed_s)
        payload = {
            "kind": "swap",
            "name": args.target,
            "bootstrap": args.bootstrap,
            "target": args.target,
            "cold_load_s": round(results[0].elapsed_s, 3),
            "worst_swap_s": round(worst, 3),
            "by_alias": {alias: round(seconds, 3) for alias, seconds in by_alias.items()},
            "generations": [result.as_dict() for result in results],
        }
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(f"saved: {target}")

    return 0 if ok else 1


def _swap_sequence(bootstrap: str, target: str, repeat: int) -> list[str]:
    """Cold load, then swap to the target and back `repeat` times."""
    sequence = [bootstrap]
    for _ in range(max(1, repeat)):
        sequence.extend([target, bootstrap])
    return sequence


def cmd_ocr_bench(args: argparse.Namespace) -> int:
    if args.make_corpus:
        corpus = make_ocr_corpus(Path(args.make_corpus))
        print(f"ocr corpus: {len(corpus.items)} item(s) at {corpus.root}")
        return 0
    if not args.corpus:
        print("--corpus is required unless --make-corpus is used")
        return 2

    corpus = OcrCorpus.from_dir(args.corpus)
    model = HttpOcrModel(
        ChatConfig(
            url=args.url,
            model=args.model,
            timeout_s=args.timeout,
            max_tokens=args.max_tokens,
        )
    )
    run = OcrRunner(model.transcribe, corpus, name=args.name or args.model).run()
    saved = run.save(args.out)
    payload = {"run": run.as_dict(), "saved": str(saved)}

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"ocr {run.render()}")
        for result in run.results:
            mark = "ok " if result.exact else "   "
            detail = result.error or result.actual.replace("\n", " / ")[:70]
            print(f"  {mark} {result.item_id:10s} cer {result.cer:5.3f}  {detail}")
        print(f"saved: {saved}")

    return 0 if run.metrics.errors < run.metrics.items else 1


def cmd_dashboard(args: argparse.Namespace) -> int:
    slots: list[dict] = []
    if args.models:
        try:
            registry = Registry.load(args.registry) if args.registry else Registry.load()
        except (RegistryError, OSError) as exc:
            print(f"registry: {exc}")
            return 2
        bundles = discover(Path(args.models), read_headers=True)
        candidates = candidates_from(
            bundles,
            grounding=load_grounding(args.bench),
            ocr=load_ocr(args.ocr),
            swaps=load_swaps(args.swap),
            text=load_text(args.text),
            embeddings=load_embeddings(args.embeddings),
            onnx=load_onnx(args.onnx),
            systemone=load_systemone(args.systemone),
        )
        slots = [decision.as_dict() for decision in SlotResolver(candidates).resolve(registry.slots)]

    data = collect(
        dirs={
            "grounding": args.bench,
            "ocr": args.ocr,
            "text": args.text,
            "swap": args.swap,
            "embeddings": args.embeddings,
            "systemone": args.systemone,
            "novelty": args.novelty,
        },
        defects_path=args.defects,
        sticks_path=args.sticks,
        slots=slots,
    )
    target = write_dashboard(data, args.out)

    if args.json:
        print(json.dumps(data.as_dict(), indent=2))
    else:
        print(
            f"dashboard: {len(data.grounding)} grounding · {len(data.ocr)} OCR · "
            f"{len(data.text)} text · {len(data.embeddings)} embeddings · "
            f"{len(data.systemone)} systemone · {len(data.novelty)} novelty · "
            f"{len(data.swaps)} swap · {len(data.defects)} defect row(s) · "
            f"{len(data.slots)} slot(s) · "
            f"{len((data.sticks or {}).get('proposed', []))} stick proposal(s)"
        )
        print(f"saved: {target}")
    return 0


def cmd_slots(args: argparse.Namespace) -> int:
    directory = Path(args.models)
    if not directory.is_dir():
        print(f"not a directory: {directory}")
        return 2

    try:
        registry = Registry.load(args.registry) if args.registry else Registry.load()
    except (RegistryError, OSError) as exc:
        print(f"registry: {exc}")
        return 2

    bundles = discover(directory, read_headers=True)
    candidates = candidates_from(
        bundles,
        grounding=load_grounding(args.bench),
        ocr=load_ocr(args.ocr),
        swaps=load_swaps(args.swap),
        text=load_text(args.text),
        embeddings=load_embeddings(args.embeddings),
        onnx=load_onnx(args.onnx),
        systemone=load_systemone(args.systemone),
    )
    resolver = SlotResolver(candidates)
    slots = registry.slots
    if args.slot:
        if args.slot not in slots:
            print(f"no such slot: {args.slot}")
            return 2
        slots = {args.slot: slots[args.slot]}
    decisions = resolver.resolve(slots)

    payload = {
        "candidates": [candidate.as_dict() for candidate in candidates],
        "decisions": [decision.as_dict() for decision in decisions],
    }
    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        measured = sum(1 for candidate in candidates if candidate.measured)
        print(f"{len(candidates)} bundle(s), {measured} with measurements")
        for decision in decisions:
            print(f"  {decision.summary()}")
            for alias, reason in decision.rejected:
                print(f"    refused {alias}: {reason}")
        if args.out:
            print(f"saved: {args.out}")
        unresolved = [decision.slot for decision in decisions if not decision.ok]
        if unresolved:
            print(f"unresolved: {', '.join(unresolved)}")
    return 0 if all(decision.ok for decision in decisions) or not args.strict else 1


def cmd_text_bench(args: argparse.Namespace) -> int:
    model = HttpTextModel(
        ChatConfig(
            url=args.url,
            model=args.model,
            timeout_s=args.timeout,
            max_tokens=args.max_tokens,
        )
    )
    run = TextRunner(model.complete_with_meta, name=args.name or args.model).run()
    saved = run.save(args.out)
    payload = {"run": run.as_dict(), "saved": str(saved)}

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"text {run.render()}")
        for result in run.results:
            mark = "ok " if result.actionable else "   "
            detail = result.error or (result.raw or "").replace("\n", " ")[:70]
            if result.error == "reasoning_only":
                detail = f"thinking {result.reasoning_chars} chars, no answer ({result.finish_reason})"
            print(f"  {mark} {result.task_id:12s} {result.reason[:40]:40s} {detail}")
        print(f"saved: {saved}")

    return 0 if run.metrics.errors < run.metrics.tasks else 1


def cmd_sim_persona(args: argparse.Namespace) -> int:
    scenario = run_persona_scenario(seed=args.seed, taps=max(50, args.taps))
    payload = scenario.as_dict()

    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(scenario.summary())
        optimal = Persona.optimal()
        print(
            f"  optimal      sigma {optimal.tap_sigma_px:.2f} px · "
            f"reaction {optimal.reaction_median_ms:.0f} ms · apm cap {optimal.apm_cap:.0f}"
        )
        if args.out:
            print(f"saved: {args.out}")

    return 0 if persona_expectations_met(scenario) else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="testerd",
        description="GameTester device bridge and perception: status, capture, input, latency, analysis.",
    )
    parser.add_argument("--endpoint", help="emulator gRPC endpoint (default localhost:8554)")
    parser.add_argument("--token", help="gRPC auth token value")
    parser.add_argument("--token-file", help="file containing the gRPC auth token")
    parser.add_argument("--timeout", type=float, help="unary call timeout in seconds")
    parser.add_argument("-v", "--verbose", action="store_true")

    sub = parser.add_subparsers(dest="command", required=True)

    status = sub.add_parser("status", help="query emulator status")
    status.set_defaults(func=cmd_status)

    doctor = sub.add_parser("doctor", help="run the smoke gate")
    doctor.add_argument("--boot-timeout", type=float, default=120.0)
    doctor.add_argument("--json", action="store_true")
    doctor.set_defaults(func=cmd_doctor)

    device_check = sub.add_parser(
        "device-check", help="host-side probe: adb, connected targets, AVDs, gRPC endpoint"
    )
    device_check.add_argument("--adb", default=None, help="path to adb when it is not discoverable")
    device_check.add_argument("--host", default="127.0.0.1")
    device_check.add_argument("--grpc-port", type=int, default=8554)
    device_check.add_argument("--json", action="store_true")
    device_check.set_defaults(func=cmd_device_check)

    adb_doctor = sub.add_parser(
        "adb-doctor", help="functional gate over adb: frames, fps, and a tap that changes the screen"
    )
    adb_doctor.add_argument("--serial", default=None, help="adb serial; auto if exactly one online")
    adb_doctor.add_argument("--adb", default=None, help="path to adb when it is not discoverable")
    adb_doctor.add_argument("--seconds", type=float, default=5.0, help="capture window")
    adb_doctor.add_argument(
        "--min-fps",
        type=float,
        default=None,
        help="fail below this fps; default reports the measurement and the 55 fps P0 gap",
    )
    adb_doctor.add_argument("--json", action="store_true")
    adb_doctor.set_defaults(func=cmd_adb_doctor)

    capture_adb = sub.add_parser("capture-adb", help="capture real frames over adb as .npy + .png")
    capture_adb.add_argument("--serial", default=None)
    capture_adb.add_argument("--adb", default=None)
    capture_adb.add_argument("--seconds", type=float, default=3.0)
    capture_adb.add_argument("--out", default="capture-adb")
    capture_adb.add_argument("--max-frames", type=int, default=120)
    capture_adb.set_defaults(func=cmd_capture_adb)

    live = sub.add_parser(
        "live", help="live view and scrubber over adb (FR-10.2/10.4) on a local HTTP port"
    )
    live.add_argument("--serial", default=None)
    live.add_argument("--adb", default=None)
    live.add_argument("--host", default="127.0.0.1")
    live.add_argument("--port", type=int, default=8770)
    live.add_argument("--seconds", type=float, default=0.0, help="0 = run until Ctrl+C")
    live.add_argument(
        "--frames",
        type=int,
        default=48,
        help="ring buffer capacity; full frames sit in RAM (~2 MB each at 960x540)",
    )
    live.add_argument("--width", type=int, default=480, help="JPEG width served to the page")
    live.set_defaults(func=cmd_live)

    capture = sub.add_parser("capture", help="capture frames to .npy files")
    capture.add_argument("--seconds", type=float, default=3.0)
    capture.add_argument("--out", default="capture")
    capture.add_argument("--width", type=int, default=480)
    capture.add_argument("--max-frames", type=int, default=600)
    capture.set_defaults(func=cmd_capture)

    tap = sub.add_parser("tap", help="tap once")
    tap.add_argument("--x", type=float)
    tap.add_argument("--y", type=float)
    tap.add_argument("--fx", type=float, default=0.5, help="fraction of width when --x is absent")
    tap.add_argument("--fy", type=float, default=0.5, help="fraction of height when --y is absent")
    tap.add_argument("--hold-ms", type=float, default=60.0)
    tap.add_argument("--max-apm", type=int, default=300)
    tap.set_defaults(func=cmd_tap)

    latency = sub.add_parser("latency", help="measure gRPC RTT and tap-to-visual-onset latency")
    latency.add_argument("--x", type=float)
    latency.add_argument("--y", type=float)
    latency.add_argument("--fx", type=float, default=0.5)
    latency.add_argument("--fy", type=float, default=0.5)
    latency.add_argument("--samples", type=int, default=15)
    latency.set_defaults(func=cmd_latency)

    analyze = sub.add_parser("analyze", help="run perception over a captured frame directory")
    analyze.add_argument("--dir", required=True, help="directory written by `testerd capture`")
    analyze.add_argument("--interval-ms", type=float, default=33.333, help="assumed frame interval")
    analyze.add_argument("--max-frames", type=int, default=None)
    analyze.add_argument("--sheet", default=None, help="write a contact sheet PNG here")
    analyze.set_defaults(func=cmd_analyze)

    perception = sub.add_parser("perception", help="run perception against the live emulator")
    perception.add_argument("--seconds", type=float, default=5.0)
    perception.add_argument("--width", type=int, default=480)
    perception.add_argument("--sheet", default=None, help="write a contact sheet PNG here")
    perception.set_defaults(func=cmd_perception)

    conformance = sub.add_parser("conformance", help="run the SDK conformance suite against the target")
    conformance.add_argument("--seconds", type=float, default=15.0)
    conformance.add_argument("--engine", default="unity")
    conformance.add_argument("--state-hz", type=float, default=30.0)
    conformance.add_argument("--width", type=int, default=480)
    conformance.add_argument("--udp-port", type=int, default=9871)
    conformance.add_argument("--tcp-port", type=int, default=9872)
    conformance.add_argument("--json", action="store_true")
    conformance.add_argument("--out", default=None, help="write the JSON report here")
    conformance.set_defaults(func=cmd_conformance)

    sim = sub.add_parser("sim-reflex", help="reflex acceptance simulation (no emulator needed)")
    sim.add_argument("--seconds", type=float, default=10.0)
    sim.add_argument("--latency-ms", type=float, default=45.0)
    sim.add_argument("--target", choices=["sinusoid", "linear", "both"], default="both")
    sim.add_argument("--naive", action="store_true", help="disable latency compensation")
    sim.add_argument("--seed", type=int, default=7)
    sim.add_argument("--min-hit-rate", type=float, default=0.9)
    sim.add_argument("--json", action="store_true")
    sim.add_argument("--out", default=None, help="write the JSON report here")
    sim.set_defaults(func=cmd_sim_reflex)

    guard = sub.add_parser("sim-policy", help="guard-defence policy simulation (no emulator needed)")
    guard.add_argument("--seconds", type=float, default=9.0)
    guard.add_argument("--latency-ms", type=float, default=45.0)
    guard.add_argument("--seed", type=int, default=11)
    guard.add_argument("--max-delay", type=int, default=1, help="allowed frames between spawn and interrupt")
    guard.add_argument("--min-hit-rate", type=float, default=0.9)
    guard.add_argument("--json", action="store_true")
    guard.add_argument("--out", default=None, help="write the JSON report here")
    guard.set_defaults(func=cmd_sim_policy)

    safety = sub.add_parser("sim-safety", help="forbidden-region and panic-stop simulation")
    safety.add_argument("--repetitions", type=int, default=5)
    safety.add_argument("--crash-limit", type=int, default=3)
    safety.add_argument("--json", action="store_true")
    safety.add_argument("--out", default=None, help="write the JSON report here")
    safety.set_defaults(func=cmd_sim_safety)

    calibrate = sub.add_parser("sim-calibrate", help="fit deadzone/curve/min-hold from a synthetic stick")
    calibrate.add_argument("--deadzone", type=float, default=0.18)
    calibrate.add_argument("--gamma", type=float, default=1.6)
    calibrate.add_argument("--min-hold", type=float, default=45.0)
    calibrate.add_argument("--noise", type=float, default=0.0)
    calibrate.add_argument("--seed", type=int, default=0)
    calibrate.add_argument("--budget-ms", type=float, default=10_000.0)
    calibrate.add_argument("--max-error", type=float, default=0.10)
    calibrate.add_argument("--json", action="store_true")
    calibrate.add_argument("--out", default=None, help="write the JSON report here")
    calibrate.set_defaults(func=cmd_sim_calibrate)

    sticks = sub.add_parser("sim-sticks", help="propose stick regions from a paused frame, then confirm")
    sticks.add_argument("--width", type=int, default=1080)
    sticks.add_argument("--height", type=int, default=1920)
    sticks.add_argument("--move-x", type=float, default=270.0)
    sticks.add_argument("--move-y", type=float, default=1500.0)
    sticks.add_argument("--aim-x", type=float, default=810.0)
    sticks.add_argument("--aim-y", type=float, default=1500.0)
    sticks.add_argument("--radius", type=float, default=190.0)
    sticks.add_argument("--no-decoy", action="store_true", help="omit the decorative non-echoing ring")
    sticks.add_argument("--decoy-x", type=float, default=880.0)
    sticks.add_argument("--decoy-y", type=float, default=240.0)
    sticks.add_argument("--decoy-radius", type=float, default=90.0)
    sticks.add_argument("--no-echo", action="store_true", help="vision only; skip the echo correlation")
    sticks.add_argument("--frame-out", default=None, help="save the paused frame as a PNG")
    sticks.add_argument("--json", action="store_true")
    sticks.add_argument("--out", default=None, help="write the JSON report here")
    sticks.set_defaults(func=cmd_sim_sticks)

    stick_bench = sub.add_parser(
        "bench-sticks", help="stick detection across a difficulty ladder, with a contrast floor"
    )
    stick_bench.add_argument("--no-floor", action="store_true", help="skip the contrast bisection")
    stick_bench.add_argument("--json", action="store_true")
    stick_bench.add_argument("--out", default=None, help="write the JSON report here")
    stick_bench.set_defaults(func=cmd_bench_sticks)

    grounding = sub.add_parser("sim-grounding", help="propose → ground → verify against a scripted model")
    grounding.add_argument("--model-space", choices=["top_left", "bottom_left"], default="bottom_left")
    grounding.add_argument(
        "--contract-space", choices=["model_declared", "top_left", "bottom_left"], default="model_declared"
    )
    grounding.add_argument("--confidence", type=float, default=0.9)
    grounding.add_argument("--label", default="continue")
    grounding.add_argument("--intent", default="tap continue")
    grounding.add_argument("--json", action="store_true")
    grounding.set_defaults(func=cmd_sim_grounding)

    goals = sub.add_parser("sim-goals", help="goal engine simulation: tutorial, level, softlock ladder")
    goals.add_argument("--softlock", action="store_true", help="the level stops responding")
    goals.add_argument("--dt-ms", type=float, default=1_000.0)
    goals.add_argument("--max-ticks", type=int, default=240)
    goals.add_argument("--json", action="store_true")
    goals.add_argument("--out", default=None, help="write the JSON report here")
    goals.set_defaults(func=cmd_sim_goals)

    run_spec = sub.add_parser("run-spec", help="validate a run DSL file before starting anything")
    run_spec.add_argument("path", help="runs/<name>.yaml")
    run_spec.add_argument("--json", action="store_true")
    run_spec.set_defaults(func=cmd_run_spec)

    checks = sub.add_parser("sim-checks", help="evaluate the DSL checks against a synthetic run")
    checks.add_argument("--case", choices=list(CASES), default="clean")
    checks.add_argument("--json", action="store_true")
    checks.add_argument("--out", default=None, help="write the JSON report here")
    checks.set_defaults(func=cmd_sim_checks)

    coverage = sub.add_parser("sim-coverage", help="state-graph coverage report for a synthetic run")
    coverage.add_argument("--json", action="store_true")
    coverage.add_argument("--out", default=None, help="write the JSON report here")
    coverage.set_defaults(func=cmd_sim_coverage)

    probe_model = sub.add_parser("model-probe", help="send one frame to an OpenAI-compatible model")
    probe_model.add_argument("--url", default="http://127.0.0.1:8080/v1/chat/completions")
    probe_model.add_argument("--model", default="local")
    probe_model.add_argument("--api-key", default=None)
    probe_model.add_argument("--timeout", type=float, default=20.0)
    probe_model.add_argument("--intent", default="tap continue")
    probe_model.add_argument("--stub", action="store_true", help="use the in-process stub server")
    probe_model.set_defaults(func=cmd_model_probe)

    handbook = sub.add_parser("handbook", help="retrieve handbook sections for a question, with citations")
    handbook.add_argument("path", help="game_profiles/<game>/handbook.md")
    handbook.add_argument("query")
    handbook.add_argument("-k", type=int, default=3)
    handbook.add_argument("--max-chars", type=int, default=600)
    handbook.add_argument("--context-chars", type=int, default=700)
    handbook.add_argument("--context", action="store_true", help="print the citable context block")
    handbook.add_argument("--json", action="store_true")
    handbook.add_argument("--out", default=None, help="write the JSON result here")
    handbook.set_defaults(func=cmd_handbook)

    bench = sub.add_parser("bench", help="score a model against a recorded-episode corpus")
    bench.add_argument("--corpus", default=None, help="directory with corpus.json")
    bench.add_argument("--make-corpus", default=None, help="write a nine-target corpus here and exit")
    bench.add_argument("--url", default="http://127.0.0.1:8080/v1/chat/completions")
    bench.add_argument("--model", default="local")
    bench.add_argument("--name", default=None, help="bundle name for the leaderboard")
    bench.add_argument("--space", choices=["top_left", "bottom_left"], default="top_left")
    bench.add_argument("--timeout", type=float, default=30.0)
    bench.add_argument("--out", default="bench/results", help="results directory")
    bench.add_argument("--stub", action="store_true", help="score the in-process stub, generating a corpus")
    bench.add_argument("--json", action="store_true")
    bench.set_defaults(func=cmd_bench)

    models = sub.add_parser("models", help="discover model bundles")
    models_sub = models.add_subparsers(dest="models_command", required=True)
    scan = models_sub.add_parser("scan", help="scan a folder of .gguf files and pair bundles")
    scan.add_argument("dir", help="folder containing .gguf files")
    scan.add_argument("--registry", default=None, help="registry.yaml to read pairing prefixes from")
    scan.add_argument("--provider", default="lofiai_dir")
    scan.add_argument("--no-headers", action="store_true", help="skip GGUF header parsing")
    scan.add_argument("--json", action="store_true")
    scan.add_argument("--out", default=None, help="write the JSON report here")
    scan.set_defaults(func=cmd_models_scan)

    probe = sub.add_parser("probe", help="capability probes: grid grounding, coordinate space, JSON")
    probe.add_argument("--url", default="http://127.0.0.1:8080/v1/chat/completions")
    probe.add_argument("--model", default="local")
    probe.add_argument("--name", default=None, help="bundle name for the saved report")
    probe.add_argument("--samples", type=int, default=5)
    probe.add_argument("--timeout", type=float, default=30.0)
    probe.add_argument("--out", default="probes", help="results directory")
    probe.add_argument("--stub", action="store_true", help="probe the in-process scripted stub")
    probe.add_argument("--json", action="store_true")
    probe.set_defaults(func=cmd_probe)

    explore = sub.add_parser("sim-explore", help="frontier exploration over the state graph")
    explore.add_argument("--stranded", action="store_true", help="add a screen nothing links to")
    explore.add_argument("--json", action="store_true")
    explore.add_argument("--out", default=None, help="write the JSON report here")
    explore.set_defaults(func=cmd_sim_explore)

    swap = sub.add_parser("sim-swap", help="hot-swap a model slot: quiesce, load, warmup, swap")
    swap.add_argument("--slow", action="store_true", help="a cold load that exceeds the 5 s budget")
    swap.add_argument("--broken", action="store_true", help="the new bundle never becomes healthy")
    swap.add_argument("--live", action="store_true", help="measure against a real llama-server")
    swap.add_argument("--models", default=None, help="folder of .gguf files (with --live)")
    swap.add_argument("--executable", default="llama-server", help="llama-server binary (with --live)")
    swap.add_argument("--bootstrap", default=None, help="bundle to load first (with --live)")
    swap.add_argument("--target", default=None, help="bundle to swap to (with --live)")
    swap.add_argument("--port", type=int, default=8080)
    swap.add_argument("--ctx", type=int, default=4096)
    swap.add_argument("--gpu-layers", type=int, default=-1)
    swap.add_argument("--timeout", type=float, default=120.0, help="seconds to wait for health")
    swap.add_argument("--mmproj", default=None, help="attach this projector to the live bundles")
    swap.add_argument(
        "--target-mmproj", default=None, help="attach this projector to --target only"
    )
    swap.add_argument("--repeat", type=int, default=1, help="swap there and back N times")
    swap.add_argument("--json", action="store_true")
    swap.add_argument("--out", default=None, help="write the JSON report here")
    swap.set_defaults(func=cmd_sim_swap)

    plan = sub.add_parser("runtime-plan", help="show the llama-server command each bundle would run")
    plan.add_argument("--models", required=True, help="folder containing .gguf files")
    plan.add_argument("--alias", default=None, help="only this bundle")
    plan.add_argument("--executable", default="llama-server")
    plan.add_argument("--host", default="127.0.0.1")
    plan.add_argument("--port", type=int, default=8080)
    plan.add_argument("--ctx", type=int, default=8192, help="context size")
    plan.add_argument("--gpu-layers", type=int, default=-1)
    plan.add_argument("--no-headers", action="store_true", help="skip GGUF header parsing")
    plan.add_argument("--mmproj", default=None, help="serve every bundle with this projector")
    plan.add_argument("--json", action="store_true")
    plan.add_argument("--out", default=None, help="write the JSON report here")
    plan.set_defaults(func=cmd_runtime_plan)

    defects = sub.add_parser("sim-defects", help="planted-bug run: crash, ANR, softlock, perf, visual")
    defects.add_argument("--json", action="store_true")
    defects.add_argument("--out", default=None, help="write the JSON report here")
    defects.set_defaults(func=cmd_sim_defects)

    queue = sub.add_parser("sim-queue", help="decisions parked across a swap, never dropped")
    queue.add_argument("--broken", action="store_true", help="the swap fails and rolls back")
    queue.add_argument("--down", action="store_true", help="the slot cannot restart either")
    queue.add_argument("--json", action="store_true")
    queue.add_argument("--out", default=None, help="write the JSON report here")
    queue.set_defaults(func=cmd_sim_queue)

    repro = sub.add_parser("repro-bundle", help="write a repro bundle per detected defect")
    repro.add_argument("--out", default="out/repro", help="root directory for the bundles")
    repro.add_argument("--build", default=None, help="build id for the metadata")
    repro.add_argument("--device", default=None, help="device name for the metadata")
    repro.add_argument(
        "--require-complete", action="store_true", help="fail unless every artifact is present"
    )
    repro.add_argument("--json", action="store_true")
    repro.set_defaults(func=cmd_repro_bundle)

    ocr = sub.add_parser("ocr-bench", help="transcribe HUD crops and score the text")
    ocr.add_argument("--corpus", default=None, help="directory with corpus.json")
    ocr.add_argument("--make-corpus", default=None, help="write four HUD crops here and exit")
    ocr.add_argument("--url", default="http://127.0.0.1:8080/v1/chat/completions")
    ocr.add_argument("--model", default="local")
    ocr.add_argument("--name", default=None, help="bundle name for the saved report")
    ocr.add_argument("--timeout", type=float, default=120.0)
    ocr.add_argument("--max-tokens", type=int, default=256)
    ocr.add_argument("--out", default="bench/ocr-results", help="results directory")
    ocr.add_argument("--json", action="store_true")
    ocr.set_defaults(func=cmd_ocr_bench)

    embeddings = sub.add_parser(
        "embeddings-bench", help="score nearest-neighbour retrieval on screen-state text"
    )
    embeddings.add_argument("--url", default="http://127.0.0.1:8080/v1/embeddings")
    embeddings.add_argument("--model", default="local")
    embeddings.add_argument("--name", default=None, help="bundle name for the saved report")
    embeddings.add_argument("--prefix", default="", help="instruction prefix, e.g. 'search_document: '")
    embeddings.add_argument("--timeout", type=float, default=60.0)
    embeddings.add_argument("--min-top1", type=float, default=0.9)
    embeddings.add_argument("--out", default="bench/embeddings-results", help="results directory")
    embeddings.add_argument("--json", action="store_true")
    embeddings.set_defaults(func=cmd_embeddings_bench)

    onnx = sub.add_parser("onnx-bench", help="load and time ONNX models (detectors, encoders)")
    onnx.add_argument("--dir", required=True, help="folder containing .onnx files")
    onnx.add_argument("--out", default="bench/onnx-results", help="results directory")
    onnx.add_argument("--json", action="store_true")
    onnx.set_defaults(func=cmd_onnx_bench)

    systemone = sub.add_parser(
        "systemone-bench", help="score a calibrated decision model (choice/score questions)"
    )
    systemone.add_argument("--url", default="http://127.0.0.1:8080/v1/systemone")
    systemone.add_argument("--name", default="systemone", help="bundle name for the saved report")
    systemone.add_argument("--timeout", type=float, default=60.0)
    systemone.add_argument("--min-correct", type=float, default=0.8)
    systemone.add_argument("--out", default="bench/systemone-results", help="results directory")
    systemone.add_argument("--json", action="store_true")
    systemone.set_defaults(func=cmd_systemone_bench)

    onnx_embed = sub.add_parser(
        "onnx-embed-bench", help="score an ONNX text embedder on the retrieval corpus"
    )
    onnx_embed.add_argument("--model", required=True, help="ONNX text encoder")
    onnx_embed.add_argument("--vocab", default=None, help="vocab.txt (defaults beside the model)")
    onnx_embed.add_argument("--name", default=None, help="bundle name for the saved report")
    onnx_embed.add_argument("--pooling", choices=["cls", "mean"], default="cls")
    onnx_embed.add_argument("--max-length", type=int, default=128)
    onnx_embed.add_argument("--min-top1", type=float, default=0.9)
    onnx_embed.add_argument("--out", default="bench/embeddings-results", help="results directory")
    onnx_embed.add_argument("--json", action="store_true")
    onnx_embed.set_defaults(func=cmd_onnx_embed_bench)

    ui_corpus = sub.add_parser(
        "ui-corpus", help="render a labelled game-UI corpus, or import real screenshots"
    )
    ui_corpus.add_argument("--out", default="out/ui-corpus", help="output directory")
    ui_corpus.add_argument("--seed", type=int, default=7)
    ui_corpus.add_argument("--screens", type=int, default=15, help="number of synthetic screens")
    ui_corpus.add_argument("--from-dir", default=None, help="directory of real screenshots")
    ui_corpus.add_argument("--labels", default=None, help="labels.json for --from-dir")
    ui_corpus.add_argument("--json", action="store_true")
    ui_corpus.set_defaults(func=cmd_ui_corpus)

    novelty = sub.add_parser(
        "sim-novelty", help="state novelty on held-out phrasings and unseen screens"
    )
    novelty.add_argument("--url", default="http://127.0.0.1:8080/v1/embeddings")
    novelty.add_argument("--model", default="local")
    novelty.add_argument("--name", default="novelty")
    novelty.add_argument("--threshold", type=float, default=0.4)
    novelty.add_argument("--margin-floor", type=float, default=0.02)
    novelty.add_argument("--enroll", type=int, default=2, help="phrasings enrolled per state")
    novelty.add_argument("--timeout", type=float, default=60.0)
    novelty.add_argument("--min-recall", type=float, default=0.9)
    novelty.add_argument("--min-match", type=float, default=0.7)
    novelty.add_argument("--out", default=None, help="write the JSON report here")
    novelty.add_argument("--json", action="store_true")
    novelty.set_defaults(func=cmd_sim_novelty)

    slots = sub.add_parser("slots", help="resolve model slots against measured candidates")
    slots.add_argument("--models", required=True, help="folder containing .gguf files")
    slots.add_argument("--registry", default=None, help="registry.yaml (defaults to models/registry.yaml)")
    slots.add_argument("--bench", default="bench/results", help="grounding bench results")
    slots.add_argument("--ocr", default="bench/ocr-results", help="OCR bench results")
    slots.add_argument("--swap", default="bench/swap-results", help="swap measurements")
    slots.add_argument("--text", default="bench/text-results", help="text-JSON bench results")
    slots.add_argument(
        "--embeddings", default="bench/embeddings-results", help="embeddings bench results"
    )
    slots.add_argument("--onnx", default="bench/onnx-results", help="ONNX probe results")
    slots.add_argument(
        "--systemone", default="bench/systemone-results", help="decision-model bench results"
    )
    slots.add_argument("--slot", default=None, help="resolve only this slot")
    slots.add_argument("--strict", action="store_true", help="exit 1 when a slot is unresolved")
    slots.add_argument("--json", action="store_true")
    slots.add_argument("--out", default=None, help="write the JSON report here")
    slots.set_defaults(func=cmd_slots)

    text = sub.add_parser("text-bench", help="text-only JSON tasks: validity and actionability")
    text.add_argument("--url", default="http://127.0.0.1:8080/v1/chat/completions")
    text.add_argument("--model", default="local")
    text.add_argument("--name", default=None, help="bundle name for the saved report")
    text.add_argument("--timeout", type=float, default=120.0)
    text.add_argument("--max-tokens", type=int, default=192)
    text.add_argument("--out", default="bench/text-results", help="results directory")
    text.add_argument("--json", action="store_true")
    text.set_defaults(func=cmd_text_bench)

    board = sub.add_parser("dashboard", help="one offline HTML page from the run artefacts")
    board.add_argument("--out", default="out/dashboard.html")
    board.add_argument("--bench", default="bench/results")
    board.add_argument("--ocr", default="bench/ocr-results")
    board.add_argument("--text", default="bench/text-results")
    board.add_argument("--embeddings", default="bench/embeddings-results")
    board.add_argument("--onnx", default="bench/onnx-results")
    board.add_argument("--systemone", default="bench/systemone-results")
    board.add_argument("--novelty", default="bench/novelty-results")
    board.add_argument("--swap", default="bench/swap-results")
    board.add_argument("--defects", default="out/defects.json", help="defect report to include")
    board.add_argument("--sticks", default="out/sticks.json", help="sim-sticks report to overlay")
    board.add_argument("--models", default=None, help="resolve slots against this folder")
    board.add_argument("--registry", default=None)
    board.add_argument("--json", action="store_true")
    board.set_defaults(func=cmd_dashboard)

    persona = sub.add_parser("sim-persona", help="sample a persona, measure it, calibrate it back")
    persona.add_argument("--seed", type=int, default=7)
    persona.add_argument("--taps", type=int, default=600)
    persona.add_argument("--json", action="store_true")
    persona.add_argument("--out", default=None, help="write the JSON report here")
    persona.set_defaults(func=cmd_sim_persona)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(name)s: %(message)s",
    )
    try:
        return int(args.func(args))
    except grpc.RpcError as exc:
        endpoint = _settings(args).endpoint
        print(
            f"error: cannot reach the emulator at {endpoint}: {exc.code()} {exc.details()}",
            file=sys.stderr,
        )
        print(
            "hint: start the emulator with -grpc <port> -grpc-use-token, and set "
            "GAMETESTER_GRPC_ENDPOINT / GAMETESTER_GRPC_TOKEN_FILE.",
            file=sys.stderr,
        )
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
