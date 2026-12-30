"""Pure pacing tests: a fake clock guarantees no wall-clock sleeps."""

from __future__ import annotations

import pytest

from twitstractormf.rate_limit import BatchCooldownLimiter, RateLimitConfig, RequestPacer


def test_pacer_respects_rps_cooldown_and_batch_pause():
    now = [0.0]
    waits = []

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        now[0] += seconds

    pacer = RequestPacer(
        RateLimitConfig(rps=1, cooldown_ms=3000, cooldown_after_100_ms=120000),
        clock=lambda: now[0], sleep=sleep,
    )
    for _ in range(101):
        pacer.wait()
    assert waits[:3] == [3.0, 3.0, 3.0]
    assert waits[-1] == 120.0
    assert len(waits) == 100


def test_disabled_pacer_does_not_sleep():
    pacer = RequestPacer(
        RateLimitConfig(enabled=False), clock=lambda: 0,
        sleep=lambda seconds: pytest.fail("no sleep expected"),
    )
    pacer.wait()
    pacer.wait()


@pytest.mark.parametrize(
    "kwargs", [{"rps": 0}, {"cooldown_ms": -1}, {"cooldown_after_100_ms": -1}]
)
def test_invalid_rate_configuration(kwargs):
    with pytest.raises(ValueError):
        RateLimitConfig(**kwargs)


def test_download_limiter_paces_transfers_and_pauses_between_batches():
    now = [0.0]
    waits = []

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        now[0] += seconds

    limiter = BatchCooldownLimiter(
        cooldown_ms=2000, batch_size=2, batch_cooldown_ms=120000,
        clock=lambda: now[0], sleep=sleep,
    )
    for _ in range(3):
        limiter.wait()
        limiter.increment()
    # First transfer is immediate, second waits the base cooldown, third opens
    # a new batch after the completed pair and waits the long batch cooldown.
    assert waits == [2.0, 120.0]
    limiter.wait()
    assert waits == [2.0, 120.0, 2.0]


def test_download_limiter_disabled_does_not_sleep():
    limiter = BatchCooldownLimiter(
        enabled=False, clock=lambda: 0,
        sleep=lambda seconds: pytest.fail("no sleep expected"),
    )
    limiter.wait()
    limiter.increment()
    limiter.wait()


@pytest.mark.parametrize(
    "kwargs",
    [{"cooldown_ms": -1}, {"batch_cooldown_ms": -1}, {"batch_size": 0}],
)
def test_invalid_download_limiter_configuration(kwargs):
    with pytest.raises(ValueError):
        BatchCooldownLimiter(**kwargs)
