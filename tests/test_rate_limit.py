"""Pure pacing tests: a fake clock guarantees no wall-clock sleeps."""

from __future__ import annotations

import pytest

from twitstractormf.rate_limit import RateLimitConfig, RequestPacer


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
