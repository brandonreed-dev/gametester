"""Goal engine (FR-6.1, FR-6.3, FR-6.5).

Depth-first over the goal tree: children run before their parent, each goal is verified against the
latest observation, and every tick does at most one action. That makes the engine a pure state
machine driven by `tick(now_ms, observation)` — deterministic in tests, and trivially step-able from
the real 1–2 Hz planner loop.

Recovery is a fixed ladder, because "try the same thing again" is not a recovery policy:

1. **Retry with variation** — the strategy receives the new attempt number and is expected to change
   its approach.
2. **Backtrack** — drop the failed goal, restore the last checkpoint, and let the parent try again.
3. **Abort** — stop the run and attach a reproduction record (goal, attempts, actions, elapsed).

The strategy is the seam where the semantic tier plugs in: it sees the goal, the observation and the
attempt number, and returns an action name (or None to wait).
"""
from __future__ import annotations

from dataclasses import dataclass

from .goals import ABORTED, FAILED, PASSED, RUNNING, TIMED_OUT, Goal
from .verification import Observation, verify


@dataclass(frozen=True)
class StepResult:
    goal_id: str | None
    action: str | None
    status: str  # running | passed | retrying | backtracked | done | aborted
    reason: str

    @property
    def finished(self) -> bool:
        return self.status in ("done", "aborted")


@dataclass(frozen=True)
class Episode:
    goal_id: str
    attempt: int
    outcome: str
    started_ms: float
    ended_ms: float
    reason: str

    @property
    def elapsed_ms(self) -> float:
        return self.ended_ms - self.started_ms


@dataclass
class _Frame:
    goal: Goal
    started_ms: float | None = None
    attempts: int = 0
    resumed: bool = False


class GoalEngine:
    def __init__(
        self,
        root: Goal,
        strategy,
        *,
        act=None,
        checkpoint=None,
        restore=None,
        max_backtracks: int = 1,
        action_log: int = 512,
    ) -> None:
        if max_backtracks < 0:
            raise ValueError("max_backtracks must be >= 0")
        self.root = root
        self.strategy = strategy
        self._act = act
        self._checkpoint = checkpoint
        self._restore = restore
        self.max_backtracks = int(max_backtracks)

        self.status = "running"
        self.episodes: list[Episode] = []
        self.actions: list[str] = []
        self._action_log_limit = action_log
        self.backtracks = 0
        self.repro: dict | None = None
        self._stack: list[_Frame] = []
        self._now = 0.0

    # -- lifecycle ----------------------------------------------------------------------
    def _activate(self, goal: Goal) -> None:
        goal.status = RUNNING
        self._stack.append(_Frame(goal=goal))
        for child in reversed(goal.children):
            self._activate(child)

    def _record(self, frame: _Frame, outcome: str, now_ms: float, reason: str) -> None:
        started = frame.started_ms if frame.started_ms is not None else now_ms
        self.episodes.append(
            Episode(
                goal_id=frame.goal.id,
                attempt=frame.attempts,
                outcome=outcome,
                started_ms=started,
                ended_ms=now_ms,
                reason=reason,
            )
        )

    @property
    def active_goal(self) -> Goal | None:
        return self._stack[-1].goal if self._stack else None

    # -- one tick -----------------------------------------------------------------------
    def tick(self, now_ms: float, observation: Observation) -> StepResult:
        self._now = float(now_ms)
        if self.status != "running":
            return StepResult(None, None, self.status, "finished")

        if not self._stack:
            self._activate(self.root)

        frame = self._stack[-1]
        if frame.started_ms is None:
            # The clock starts when the goal becomes active, not when it was pushed: a child that
            # waits behind three siblings must not inherit their elapsed time.
            frame.started_ms = now_ms

        # A goal with children passes when all of them have; its own spec is optional.
        children_done = bool(frame.goal.children) and all(
            child.status == PASSED for child in frame.goal.children
        )
        verified = frame.goal.verify is not None and verify(frame.goal.verify, observation)
        if children_done or verified:
            return self._pass(frame, now_ms)

        if now_ms - frame.started_ms > frame.goal.timeout_ms:
            return self._recover(frame, now_ms, "timeout")

        action = self.strategy.step(frame.goal, observation, frame.attempts + 1)
        if action is None:
            return StepResult(frame.goal.id, None, "running", "waiting")

        self.actions.append(action)
        if len(self.actions) > self._action_log_limit:
            self.actions.pop(0)
        if self._act is not None:
            self._act(action)
        return StepResult(frame.goal.id, action, "running", "acting")

    def _pop_passed(self, frame: _Frame, now_ms: float) -> Goal:
        frame.goal.status = PASSED
        frame.goal.attempts = frame.attempts
        self._record(frame, PASSED, now_ms, "verified")
        self._stack.pop()
        if self._checkpoint is not None:
            self._checkpoint(frame.goal.id)
        return frame.goal

    def _pass(self, frame: _Frame, now_ms: float) -> StepResult:
        goal = self._pop_passed(frame, now_ms)

        # Close out any parent that is now satisfied, in the same tick: a level boundary should not
        # cost an extra planner cycle per level of nesting.
        while self._stack:
            parent = self._stack[-1]
            if parent.goal.children and all(
                child.status == PASSED for child in parent.goal.children
            ):
                goal = self._pop_passed(parent, now_ms)
            else:
                break

        if not self._stack:
            self.status = "done"
            return StepResult(goal.id, None, "done", "all_goals_passed")
        return StepResult(goal.id, None, "passed", "verified")

    def _recover(self, frame: _Frame, now_ms: float, reason: str) -> StepResult:
        frame.goal.attempts = frame.attempts
        timed_out = reason == "timeout"

        if frame.attempts < frame.goal.retries:
            frame.attempts += 1
            self._record(frame, TIMED_OUT if timed_out else FAILED, now_ms, reason)
            frame.started_ms = now_ms
            frame.goal.status = RUNNING
            hook = getattr(self.strategy, "on_retry", None)
            if callable(hook):
                hook(frame.goal, frame.attempts + 1)
            return StepResult(frame.goal.id, None, "retrying", reason)

        if self.backtracks < self.max_backtracks and len(self._stack) > 1:
            self._record(frame, TIMED_OUT if timed_out else FAILED, now_ms, reason)
            self._stack.pop()
            self.backtracks += 1
            if self._restore is not None:
                self._restore(frame.goal.id)

            # Backtracking re-runs the parent's subtree from its checkpoint: reset the children and
            # push them again. Dropping the failed goal instead would make the parent unpassable.
            parent = self._stack[-1]
            for child in parent.goal.children:
                child.reset()
            for child in reversed(parent.goal.children):
                self._activate(child)
            parent.started_ms = now_ms
            parent.resumed = True
            return StepResult(frame.goal.id, None, "backtracked", reason)

        self._record(frame, ABORTED, now_ms, reason)
        frame.goal.status = ABORTED
        self.status = "aborted"
        self.repro = {
            "goal": frame.goal.id,
            "reason": reason,
            "attempts": frame.attempts,
            "elapsed_ms": round(now_ms - frame.started_ms, 1),
            "backtracks": self.backtracks,
            "actions": list(self.actions[-40:]),
            "episodes": [
                {
                    "goal": episode.goal_id,
                    "attempt": episode.attempt,
                    "outcome": episode.outcome,
                    "reason": episode.reason,
                }
                for episode in self.episodes
            ],
        }
        return StepResult(frame.goal.id, None, "aborted", reason)

    def summary(self) -> dict:
        return {
            "status": self.status,
            "goals": [
                {"id": goal.id, "status": goal.status, "attempts": goal.attempts}
                for goal in self.root.walk()
            ],
            "actions": len(self.actions),
            "backtracks": self.backtracks,
            "episodes": len(self.episodes),
            "repro": self.repro,
        }
