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


class BatchCooldownLimiter:
    """Pace sequential downloads and pause after each completed batch.

    ``wait()`` runs before an actual transfer; ``increment()`` runs only after
    bytes were written, so skipped, adopted and blocked items do not consume
    the batch budget or trigger the long pause.
    """

    def __init__(
        self,
        cooldown_ms: int = 3000,
        *,
        rps: float | None = None,
        batch_size: int = 100,
        batch_cooldown_ms: int = 120000,
        enabled: bool = True,
        clock: Callable[[], float] | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        if (
            cooldown_ms < 0 or batch_cooldown_ms < 0 or batch_size < 1
            or (rps is not None and rps <= 0)
        ):
            raise ValueError(
                "cooldowns must be nonnegative, rps positive, and batch size positive"
            )
        self.cooldown_ms = cooldown_ms
        self.rps = rps
        self.batch_size = batch_size
        self.batch_cooldown_ms = batch_cooldown_ms
        self.enabled = enabled
        # Resolve clock/sleep lazily so tests can stub time.sleep after import.
        self._clock = clock if clock is not None else (lambda: time.monotonic())
        self._sleep = sleep if sleep is not None else (lambda seconds: time.sleep(seconds))
        self._lock = RLock()
        self._last: float | None = None
        self._completed = 0
        self._last_batch = 0

    def wait(self) -> None:
        with self._lock:
            now = self._clock()
            if self.enabled and self._last is not None:
                interval = max(
                    self.cooldown_ms / 1000,
                    1 / self.rps if self.rps is not None else 0,
                )
                milestone = (self._completed // self.batch_size) * self.batch_size
                if (
                    milestone > 0
                    and self._completed == milestone
                    and milestone != self._last_batch
                ):
                    interval = max(interval, self.batch_cooldown_ms / 1000)
                    self._last_batch = milestone
                remaining = self._last + interval - now
                if remaining > 0:
                    self._sleep(remaining)
                    now = self._clock()
            self._last = now

    def increment(self) -> None:
        with self._lock:
            self._completed += 1


class RequestPacer:
    """Reserve sequential request start times, using an injectable clock for tests."""

    def __init__(
        self,
        config: RateLimitConfig,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self.config = config
        self._clock = clock
        self._sleep = sleep if sleep is not None else (lambda seconds: time.sleep(seconds))
        self._lock = RLock()
        self._last: float | None = None
        self._starts = 0

    def wait(self) -> None:
        with self._lock:
            now = self._clock()
            if self.config.enabled and self._last is not None:
                interval = max(self.config.cooldown_ms / 1000, 1 / self.config.rps)
                if self._starts and self._starts % 100 == 0:
                    interval = max(interval, self.config.cooldown_after_100_ms / 1000)
                remaining = self._last + interval - now
                if remaining > 0:
                    self._sleep(remaining)
                    now = self._clock()
            self._last = now
            self._starts += 1

    def note_external_activity(self) -> None:
        """Start a quiet interval after a browser phase or completed request."""
        with self._lock:
            if self.config.enabled:
                self._last = self._clock()
