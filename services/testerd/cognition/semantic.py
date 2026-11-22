"""Propose → ground → verify (FR-5.4, FR-5.5, FR-5.1).

One pass: probe the coordinate convention (once), ask the model, validate strictly, gate on
confidence and forbidden targets, dispatch through an injected callable, then verify the effect.

The tier runs on its own thread with a **latest-wins** slot. `submit` never waits for the model: the
reflex loop drops a sheet and moves on. If the model is 400 ms behind, the next frame replaces the
request instead of queueing behind it.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass

from .grounding import ModelOutputError, NoTarget, ParseError, SemanticAction, parse_output
from .probe import MARKER_NORM, CoordinateProbe, ProbeResult


@dataclass(frozen=True)
class SemanticResult:
    status: str  # dispatched | abstained | no_target
    reason: str
    action: SemanticAction | None = None
    verification: bool | None = None
    attempts: int = 0
    probe: ProbeResult | None = None
    elapsed_ms: float = 0.0
    needs_frame: bool = False

    @property
    def dispatched(self) -> bool:
        return self.status == "dispatched"

    def as_dict(self) -> dict:
        return {
            "status": self.status,
            "reason": self.reason,
            "action": self.action.as_dict() if self.action else None,
            "verification": self.verification,
            "attempts": self.attempts,
            "probe": self.probe.as_dict() if self.probe else None,
            "elapsed_ms": round(self.elapsed_ms, 2),
            "needs_frame": self.needs_frame,
        }


@dataclass
class SemanticStats:
    submitted: int = 0
    processed: int = 0
    replaced: int = 0
    dispatched: int = 0
    abstained: int = 0
    no_target: int = 0
    parse_repairs: int = 0
    probe_failures: int = 0
    errors: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "submitted": self.submitted,
            "processed": self.processed,
            "replaced": self.replaced,
            "dispatched": self.dispatched,
            "abstained": self.abstained,
            "no_target": self.no_target,
            "parse_repairs": self.parse_repairs,
            "probe_failures": self.probe_failures,
            "errors": self.errors,
        }


class SemanticTier:
    def __init__(
        self,
        model,
        contract,
        dispatch=None,
        verify=None,
        *,
        probe_frame=None,
        probe_tolerance_px: float = 10.0,
        marker_norm: tuple[float, float] = MARKER_NORM,
        clock=time.perf_counter,
        history: int = 256,
    ) -> None:
        self.model = model
        self.contract = contract
        self._dispatch = dispatch
        self._verify = verify
        self._probe_frame = probe_frame
        self._probe_tolerance_px = float(probe_tolerance_px)
        self._marker_norm = marker_norm
        self._clock = clock

        self.stats = SemanticStats()
        self.results: deque[SemanticResult] = deque(maxlen=history)
        self.last_result: SemanticResult | None = None

        self._space: str | None = None
        self._probe_result: ProbeResult | None = None
        self._space_failure: str | None = None
        self._space_lock = threading.Lock()

        self._lock = threading.Lock()
        self._pending = None
        self._event = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # -- coordinate convention ---------------------------------------------------------
    def resolve_space(self) -> bool:
        """Probe once; a pinned contract must agree with what the model actually does."""
        if self._space is not None:
            return True
        with self._space_lock:
            if self._space is not None:
                return True
            if self._probe_frame is None:
                pinned = self.contract.pinned_space
                if pinned is None:
                    self._space_failure = "no_probe_frame"
                    return False
                # Nothing to probe with: the contract's claim is all we have.
                self._space = pinned
                return True

            probe = CoordinateProbe(
                self.model,
                self._probe_frame,
                marker_norm=self._marker_norm,
                tolerance_px=self._probe_tolerance_px,
            ).run()
            self._probe_result = probe
            if not probe.ok:
                self._space_failure = probe.reason
                return False
            pinned = self.contract.pinned_space
            if pinned is not None and pinned != probe.observed:
                self._space_failure = f"contract_mismatch:{pinned}!={probe.observed}"
                return False
            self._space = probe.observed
            return True

    @property
    def space(self) -> str | None:
        return self._space

    # -- one pass -----------------------------------------------------------------------
    def _finish(self, result: SemanticResult, started: float) -> SemanticResult:
        finished = SemanticResult(
            status=result.status,
            reason=result.reason,
            action=result.action,
            verification=result.verification,
            attempts=result.attempts,
            probe=self._probe_result,
            elapsed_ms=(self._clock() - started) * 1000.0,
            needs_frame=result.needs_frame,
        )
        with self._lock:
            self.stats.processed += 1
            self.results.append(finished)
            self.last_result = finished
        return finished

    def _abstain(self, reason: str, started: float, **kwargs) -> SemanticResult:
        self.stats.abstained += 1
        return self._finish(SemanticResult("abstained", reason, **kwargs), started)

    def _attempt(self, frame, intent: str, repair: bool):
        """One model call plus parse. Returns (action, error); exactly one is set."""
        try:
            payload = self.model.ground(frame, intent, repair=repair)
        except ModelOutputError as exc:
            # The model answered, but not with JSON: the contract's repair retry applies.
            return None, f"parse_failed:{exc}"
        except Exception as exc:
            return None, f"model_error:{type(exc).__name__}"
        try:
            action = parse_output(
                payload, frame, self._space, require_target=self.contract.require_target
            )
            return action, None
        except NoTarget as exc:
            return None, f"no_target:{exc}"
        except ParseError as exc:
            return None, f"parse_failed:{exc}"

    def run_once(self, frame, intent: str) -> SemanticResult:
        started = self._clock()

        if not self.resolve_space():
            self.stats.probe_failures += 1
            return self._abstain(self._space_failure or "coordinate_probe_failed", started)

        attempts = 1
        action, error = self._attempt(frame, intent, repair=False)
        if error is not None:
            if error.startswith("no_target"):
                self.stats.no_target += 1
                return self._finish(SemanticResult("no_target", error, attempts=attempts), started)
            if error.startswith("model_error") or self.contract.repair_retries < 1:
                return self._abstain(error, started, attempts=attempts)

            attempts = 2
            self.stats.parse_repairs += 1
            action, error = self._attempt(frame, intent, repair=True)
            if error is not None:
                if error.startswith("no_target"):
                    self.stats.no_target += 1
                    return self._finish(
                        SemanticResult("no_target", error, attempts=attempts), started
                    )
                return self._abstain(error, started, attempts=attempts)

        if action.confidence < self.contract.min_confidence:
            return self._abstain(
                "low_confidence", started, action=action, attempts=attempts, needs_frame=True
            )
        if action.label in self.contract.forbid_labels:
            return self._abstain("forbidden_target", started, action=action, attempts=attempts)
        if self._dispatch is None:
            return self._abstain("no_dispatch", started, action=action, attempts=attempts)

        try:
            self._dispatch(action)
        except Exception as exc:
            return self._abstain(
                f"dispatch_error:{type(exc).__name__}", started, action=action, attempts=attempts
            )

        verification = None
        if self._verify is not None:
            try:
                verification = bool(self._verify(action, frame))
            except Exception:
                verification = False

        self.stats.dispatched += 1
        return self._finish(
            SemanticResult(
                "dispatched", "ok", action=action, verification=verification, attempts=attempts
            ),
            started,
        )

    # -- latest-wins queue (FR-5.1) -----------------------------------------------------
    def submit(self, frame, intent: str) -> None:
        """Never blocks: replaces any request the worker has not picked up yet."""
        with self._lock:
            if self._pending is not None:
                self.stats.replaced += 1
            self._pending = (frame, intent)
            self.stats.submitted += 1
        self._event.set()

    def process_pending(self) -> SemanticResult | None:
        """Drain the slot synchronously — the deterministic path used by tests and the CLI."""
        with self._lock:
            request, self._pending = self._pending, None
        if request is None:
            return None
        return self.run_once(*request)

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="semantic-tier", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        """Stop the worker. A request that has not started yet is dropped, not executed."""
        self._stop.set()
        self._event.set()
        thread = self._thread
        self._thread = None
        if thread is not None:
            thread.join(timeout=timeout)

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._event.wait(timeout=0.05)
            if self._stop.is_set():
                break
            with self._lock:
                request, self._pending = self._pending, None
                self._event.clear()
            if request is None:
                continue
            try:
                self.run_once(*request)
            except Exception:
                with self._lock:
                    self.stats.errors += 1

    def __enter__(self) -> "SemanticTier":
        self.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.stop()
