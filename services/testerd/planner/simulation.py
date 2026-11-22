"""Deterministic goal-scenario harness: a tiny game for the planner to play.

The game is a state machine: title → tutorial (3 taps) → level 1 (5 taps) → results. With
`softlock=True` the level stops advancing after two taps, which exercises the recovery ladder
(retry → backtrack → abort with a repro) without a device.

The strategy is the seam the semantic tier will occupy: it receives the goal, the observation and the
attempt number, and returns an action name.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .engine import GoalEngine
from .goals import Goal
from .verification import Event, Observation


@dataclass
class TinyGame:
    tutorial_taps: int = 3
    level_taps: int = 5
    softlock_at: int | None = None
    scene: str = "title"
    taps: int = 0
    level_taps_done: int = 0
    events: list[Event] = field(default_factory=list)

    def observe(self) -> Observation:
        events = tuple(self.events)
        self.events.clear()
        return Observation(state=self.scene, events=events)

    def act(self, action: str) -> None:
        if action == "start":
            if self.scene == "title":
                self.scene = "tutorial"
                self.taps = 0
            return

        if action == "advance":
            if self.scene == "tutorial":
                self.taps += 1
                if self.taps >= self.tutorial_taps:
                    self.scene = "level_1_hud"
                    self.events.append(Event("tutorial_complete"))
            elif self.scene == "level_1_hud":
                if self.softlock_at is not None and self.level_taps_done >= self.softlock_at:
                    return  # the game stops responding: no event, no transition
                self.level_taps_done += 1
                if self.level_taps_done >= self.level_taps:
                    self.scene = "results"
                    self.events.append(Event("level_complete", {"level": "level_01"}))
            return

        if action == "restart_level":
            if self.scene == "level_1_hud" and self.softlock_at is None:
                self.level_taps_done = 0


class SimpleStrategy:
    """Plays forward; on a retry it tries a restart first, which is the variation the ladder needs."""

    def __init__(self) -> None:
        self.retries: list[tuple[str, int]] = []

    def step(self, goal: Goal, observation: Observation, attempt: int):
        if observation.state == "results":
            return None
        if attempt > 1 and observation.state == "level_1_hud":
            return "restart_level"
        if observation.state == "title":
            return "start"
        if observation.state in ("tutorial", "level_1_hud"):
            return "advance"
        return None

    def on_retry(self, goal: Goal, attempt: int) -> None:
        self.retries.append((goal.id, attempt))


def build_goal_tree(tutorial_timeout_ms: float = 15_000.0, level_timeout_ms: float = 12_000.0) -> Goal:
    reach = Goal(
        id="reach_level",
        description="Spawn into level 1",
        verify={"vision": "level_1_hud"},
        timeout_ms=4_000.0,
        retries=1,
    )
    complete = Goal(
        id="complete_level",
        description="Finish level 1",
        verify={"event": "level_complete", "level": "level_01"},
        timeout_ms=level_timeout_ms,
        retries=1,
    )
    return Goal(
        id="play",
        description="Tutorial + level 1",
        verify=None,
        timeout_ms=60_000.0,
        children=(
            Goal(
                id="finish_tutorial",
                description="Complete the tutorial",
                verify={"event": "tutorial_complete"},
                timeout_ms=tutorial_timeout_ms,
                retries=1,
            ),
            Goal(
                id="clear_level_1",
                description="Reach the level 1 results screen",
                verify=None,
                timeout_ms=level_timeout_ms * 2,
                children=(reach, complete),
            ),
        ),
    )


@dataclass
class ScenarioResult:
    status: str
    actions: int
    backtracks: int
    episodes: int
    repro: dict | None
    timeline: list[str]
    goal_summary: list[dict]
    retries: list[tuple[str, int]]
    elapsed_ms: float

    def as_dict(self) -> dict:
        return {
            "status": self.status,
            "actions": self.actions,
            "backtracks": self.backtracks,
            "episodes": self.episodes,
            "repro": self.repro,
            "goals": self.goal_summary,
            "retries": [{"goal": goal, "attempt": attempt} for goal, attempt in self.retries],
            "elapsed_ms": round(self.elapsed_ms, 1),
            "timeline": self.timeline,
        }

    def summary(self) -> str:
        return (
            f"{self.status} actions={self.actions} backtracks={self.backtracks} "
            f"episodes={self.episodes} elapsed={self.elapsed_ms / 1000:.1f}s"
        )


def run_goal_scenario(
    *,
    softlock: bool = False,
    dt_ms: float = 1_000.0,
    max_ticks: int = 240,
) -> ScenarioResult:
    game = TinyGame(softlock_at=2 if softlock else None)
    strategy = SimpleStrategy()
    root = build_goal_tree()
    checkpoints: list[str] = []
    restores: list[str] = []
    timeline: list[str] = []
    engine = GoalEngine(
        root,
        strategy,
        act=game.act,
        checkpoint=checkpoints.append,
        restore=restores.append,
        max_backtracks=1,
    )

    now_ms = 0.0
    for _ in range(max_ticks):
        observation = game.observe()
        result = engine.tick(now_ms, observation)
        if result.action:
            timeline.append(f"{now_ms / 1000:5.1f}s {result.goal_id}: {result.action}")
        elif result.status in ("passed", "retrying", "backtracked", "done", "aborted"):
            timeline.append(
                f"{now_ms / 1000:5.1f}s {result.goal_id}: {result.status} ({result.reason})"
            )
        if result.finished:
            break
        now_ms += dt_ms

    return ScenarioResult(
        status=engine.status,
        actions=len(engine.actions),
        backtracks=engine.backtracks,
        episodes=len(engine.episodes),
        repro=engine.repro,
        timeline=timeline[-40:],
        goal_summary=engine.summary()["goals"],
        retries=list(strategy.retries),
        elapsed_ms=now_ms,
    )
