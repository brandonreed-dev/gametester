"""Gesture scheduling: fingers, deadlines, rate limits.

One scheduler owns every synthetic touch. It exists because the interesting failures are not in
sending a tap — they are in *when* it is sent:

* two *simultaneous* actions must never share a pointer id (sequential taps may reuse one);
* a released action must never keep a finger down;
* a tap that arrives too late is worse than no tap, so it is dropped, not queued;
* the APM ceiling is a product constraint, so excess taps are delayed rather than silently sent.

Execution is synchronous on one thread (the caller's ``step`` loop). Holds block for their duration,
which is correct: the next action cannot be pressed until the finger is free anyway.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass

PRIORITY_NORMAL = 0
PRIORITY_URGENT = 10


@dataclass
class ScheduledAction:
    action_id: int
    execute_at_ms: float
    x: float
    y: float
    hold_ms: float = 70.0
    priority: int = PRIORITY_NORMAL
    reason: str = ""
    tag: str = ""
    slip_ms: float = 80.0
    pointer_id: int | None = None
    authorized: bool = False


@dataclass(frozen=True)
class Execution:
    action_id: int
    t_exec_ms: float
    scheduled_ms: float
    x: float
    y: float
    pointer_id: int
    reason: str
    tag: str

    @property
    def slip_ms(self) -> float:
        return self.t_exec_ms - self.scheduled_ms


@dataclass
class SchedulerStats:
    executed: int = 0
    missed: int = 0
    throttled: int = 0
    blocked: int = 0
    dropped: int = 0
    failed: int = 0
    rejected_safety: int = 0
    safety_stops: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "executed": self.executed,
            "missed": self.missed,
            "throttled": self.throttled,
            "blocked": self.blocked,
            "dropped": self.dropped,
            "failed": self.failed,
            "rejected_safety": self.rejected_safety,
            "safety_stops": self.safety_stops,
        }


class GestureScheduler:
    def __init__(
        self,
        injector,
        *,
        max_apm: int = 300,
        pinned: tuple[int, ...] = (),
        max_pending: int = 32,
        retry_delay_ms: float = 40.0,
        max_actions_per_step: int = 4,
        log_capacity: int = 4096,
        safety=None,
    ) -> None:
        self._injector = injector
        self.max_apm = max(1, int(max_apm))
        self.pinned = frozenset(int(p) for p in pinned)
        self.max_pending = max(1, int(max_pending))
        self.retry_delay_ms = float(retry_delay_ms)
        self.max_actions_per_step = max(1, int(max_actions_per_step))
        self.safety = safety
        self._pending: list[ScheduledAction] = []
        self._next_id = 1
        self._recent_taps: deque[float] = deque()
        self.executions: deque[Execution] = deque(maxlen=log_capacity)
        self.stats = SchedulerStats()

    # -- scheduling --------------------------------------------------------------------
    @property
    def pending(self) -> list[ScheduledAction]:
        return list(self._pending)

    @property
    def pending_count(self) -> int:
        return len(self._pending)

    def next_deadline_ms(self) -> float | None:
        if not self._pending:
            return None
        return min(action.execute_at_ms for action in self._pending)

    def schedule_tap(
        self,
        x: float,
        y: float,
        execute_at_ms: float,
        *,
        hold_ms: float = 70.0,
        pointer_id: int | None = None,
        priority: int = PRIORITY_NORMAL,
        reason: str = "",
        tag: str = "",
        slip_ms: float = 80.0,
    ) -> int | None:
        """Queue a tap. Returns the action id, or None if the queue is full."""
        if hold_ms < 0:
            raise ValueError("hold_ms must be >= 0")
        if len(self._pending) >= self.max_pending:
            self.stats.dropped += 1
            return None
        authorized = False
        if self.safety is not None:
            decision = self.safety.check(float(x), float(y), float(execute_at_ms), tag)
            if not decision.allowed:
                self.stats.rejected_safety += 1
                return None
            # An expectation is consumed here; the action carries the authorization to execution.
            authorized = decision.reason in ("ok", "expected")

        action = ScheduledAction(
            action_id=self._next_id,
            execute_at_ms=float(execute_at_ms),
            x=float(x),
            y=float(y),
            hold_ms=float(hold_ms),
            priority=int(priority),
            reason=reason,
            tag=tag,
            slip_ms=float(slip_ms),
            pointer_id=pointer_id,
            authorized=authorized,
        )
        self._next_id += 1
        self._pending.append(action)
        self._pending.sort(key=lambda a: (a.execute_at_ms, -a.priority))
        return action.action_id

    def cancel_all(self) -> None:
        self._pending.clear()
        self._injector.release_all()

    # -- execution ---------------------------------------------------------------------
    def _apm_allows(self, now_ms: float) -> bool:
        cutoff = now_ms - 60_000.0
        while self._recent_taps and self._recent_taps[0] < cutoff:
            self._recent_taps.popleft()
        return len(self._recent_taps) < self.max_apm

    def _allocate_pointer(self) -> int | None:
        busy = set(self._injector.active_pointers)
        for pointer_id in range(10):
            if pointer_id in self.pinned or pointer_id in busy:
                continue
            return pointer_id
        return None

    def _expire(self, now_ms: float) -> None:
        keep: list[ScheduledAction] = []
        for action in self._pending:
            if action.execute_at_ms + action.slip_ms < now_ms:
                self.stats.missed += 1
            else:
                keep.append(action)
        self._pending = keep

    def step(self, now_ms: float) -> int:
        """Execute everything due at ``now_ms``. Returns the number of taps sent."""
        if self.safety is not None and self.safety.is_stopped(now_ms):
            self.cancel_all()
            self.stats.safety_stops += 1
            return 0

        self._expire(now_ms)
        executed = 0

        while executed < self.max_actions_per_step:
            due = [a for a in self._pending if a.execute_at_ms <= now_ms]
            if not due:
                break
            due.sort(key=lambda a: (-a.priority, a.execute_at_ms, a.action_id))
            action = due[0]

            if self.safety is not None:
                decision = self.safety.peek(action.x, action.y, now_ms, action.tag)
                # The region was cleared at schedule time (consuming an expectation). Only a panic
                # that happened since can still revoke an authorized action.
                if not decision.allowed and not (
                    action.authorized and decision.reason == "forbidden_region"
                ):
                    self._pending.remove(action)
                    self.stats.rejected_safety += 1
                    continue

            if not self._apm_allows(now_ms):
                action.execute_at_ms = now_ms + self.retry_delay_ms
                self.stats.throttled += 1
                break

            pointer_id = action.pointer_id
            if pointer_id is not None and (
                pointer_id in self.pinned or pointer_id in self._injector.active_pointers
            ):
                pointer_id = None
            if pointer_id is None:
                pointer_id = self._allocate_pointer()
            if pointer_id is None:
                action.execute_at_ms = now_ms + self.retry_delay_ms
                self.stats.blocked += 1
                break

            self._pending.remove(action)
            try:
                self._injector.tap(action.x, action.y, action.hold_ms, pointer_id=pointer_id)
            except Exception:
                self.stats.failed += 1
                self._injector.release_all()
                continue

            self._recent_taps.append(now_ms)
            self.stats.executed += 1
            self.executions.append(
                Execution(
                    action_id=action.action_id,
                    t_exec_ms=now_ms,
                    scheduled_ms=action.execute_at_ms,
                    x=action.x,
                    y=action.y,
                    pointer_id=pointer_id,
                    reason=action.reason,
                    tag=action.tag,
                )
            )
            executed += 1

        return executed

    def close(self) -> None:
        self.cancel_all()
