"""Goals as data (FR-6.1).

A goal carries what "done" means, how long it may take, how many times to retry, and its children.
Children run first; the parent verifies after them, so a goal tree reads like the game: complete the
tutorials, then the level, then the chapter.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .verification import validate_spec

PENDING = "pending"
RUNNING = "running"
PASSED = "passed"
FAILED = "failed"
TIMED_OUT = "timed_out"
ABORTED = "aborted"


@dataclass
class Goal:
    id: str
    description: str
    verify: dict | None
    timeout_ms: float = 60_000.0
    retries: int = 0
    children: tuple["Goal", ...] = ()
    status: str = PENDING
    attempts: int = 0

    def __post_init__(self) -> None:
        if not self.id:
            raise ValueError("goal id must be non-empty")
        if self.timeout_ms <= 0:
            raise ValueError(f"goal {self.id}: timeout_ms must be > 0")
        if self.retries < 0:
            raise ValueError(f"goal {self.id}: retries must be >= 0")
        if self.verify is None and not self.children:
            raise ValueError(f"goal {self.id}: needs a verify spec or children")
        if self.verify is not None:
            validate_spec(self.verify)

    def walk(self):
        yield self
        for child in self.children:
            yield from child.walk()

    def reset(self) -> None:
        self.status = PENDING
        self.attempts = 0
        for child in self.children:
            child.reset()
