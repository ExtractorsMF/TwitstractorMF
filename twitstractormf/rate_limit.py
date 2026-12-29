"""Sequential request pacing; a hard request cap is enforced by the transport."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from threading import RLock


@dataclass(frozen=True)
class RateLimitConfig:
    cooldown_ms: int = 3000
    cooldown_after_100_ms: int = 120000
    rps: float = 0.25
    enabled: bool = True

    def __post_init__(self) -> None:
        if self.cooldown_ms < 0 or self.cooldown_after_100_ms < 0 or self.rps <= 0:
            raise ValueError("cooldowns must be nonnegative and rps must be positive")


class RequestPacer:
    """Reserve sequential request start times, using an injectable clock for tests."""

    def __init__(
        self,
        config: RateLimitConfig,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.config = config
        self._clock = clock
        self._sleep = sleep
        self._lock = RLock()
        self._last: float | None = None
        self._starts = 0

    def wait(self) -> None:
        with self._lock:
            now = self._clock()
            if self.config.enabled and self._last is not None:
                interval = max(self.config.cooldown_ms / 1000, 1 / self.config.rps)
                if self._starts % 100 == 0:
                    interval = max(interval, self.config.cooldown_after_100_ms / 1000)
                remaining = self._last + interval - now
                if remaining > 0:
                    self._sleep(remaining)
                    now = self._clock()
            self._last = now
            self._starts += 1
