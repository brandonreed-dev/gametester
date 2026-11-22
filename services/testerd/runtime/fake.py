"""A deterministic runtime and clock, so swap timing is a test assertion rather than a sleep."""
from __future__ import annotations

from .swap import Runtime


class FakeClock:
    """`sleep` advances time instead of blocking, so a 30 s timeout runs in microseconds."""

    def __init__(self, start: float = 0.0) -> None:
        self._now = float(start)

    def __call__(self) -> float:
        return self._now

    def sleep(self, seconds: float) -> None:
        self._now += max(0.0, float(seconds))

    advance = sleep


class FakeRuntime(Runtime):
    """A model server with configurable spawn time, warm-up, failures and identity lies."""

    name = "fake"

    def __init__(
        self,
        clock: FakeClock,
        *,
        start_s: float = 0.4,
        warmup_s: float = 0.6,
        broken: tuple[str, ...] = (),
        crashed: tuple[str, ...] = (),
        wrong_identity: dict[str, str] | None = None,
        fail_stop: bool = False,
    ) -> None:
        self.clock = clock
        self.start_s = start_s
        self.warmup_s = warmup_s
        self.broken = set(broken)
        self.crashed = set(crashed)
        self.wrong_identity = dict(wrong_identity or {})
        self.fail_stop = fail_stop
        self.started: list[str] = []
        self.stops = 0
        self.serving: str | None = None
        self._ready_at: float | None = None

    def start(self, bundle: str) -> None:
        self.started.append(bundle)
        self.serving = bundle
        self.clock.advance(self.start_s)  # a blocking process spawn
        self._ready_at = self.clock() + self.warmup_s

    def healthy(self) -> bool:
        if self.serving is None or self._ready_at is None:
            return False
        if self.serving in self.broken or self.serving in self.crashed:
            return False
        return self.clock() >= self._ready_at

    def failure(self) -> str | None:
        if self.serving is not None and self.serving in self.crashed:
            return f"the server exited while loading {self.serving}"
        return None

    def identity(self) -> str | None:
        if self.serving is None:
            return None
        return self.wrong_identity.get(self.serving, self.serving)

    def stop(self) -> None:
        self.stops += 1
        if self.fail_stop:
            raise RuntimeError("stop() failed")
        self.serving = None
        self._ready_at = None
