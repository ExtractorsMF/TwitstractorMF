"""Pure pacing tests: a fake clock guarantees no wall-clock sleeps."""

from __future__ import annotations

import httpx
import pytest

from twitstractormf.downloader import DownloadStatus, download_media
from twitstractormf.models import Media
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


def test_shared_pacer_reserves_quiet_time_after_browser_phase():
    now = [0.0]
    waits: list[float] = []

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        now[0] += seconds

    pacer = RequestPacer(
        RateLimitConfig(), clock=lambda: now[0], sleep=sleep,
    )
    pacer.wait()  # first browser phase
    now[0] += 9  # the browser runs its own requests while rendering
    pacer.note_external_activity()
    pacer.wait()  # first authenticated API replay
    pacer.note_external_activity()
    pacer.wait()  # first CDN request
    assert waits == [4.0, 4.0]


def test_shared_pacer_waits_between_failed_and_successful_cdn_requests(tmp_path):
    now = [0.0]
    waits: list[float] = []

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        now[0] += seconds

    pacer = RequestPacer(RateLimitConfig(), clock=lambda: now[0], sleep=sleep)
    limiter = BatchCooldownLimiter(enabled=False)
    responses = iter([403, 200])
    media = Media(
        id="postA", post_id="postA", index=1, type="image",
        url="https://pbs.twimg.com/media/a.jpg", ext="jpg",
    )
    with httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(
            next(responses), headers={"content-type": "image/jpeg"},
            content=b"\xff\xd8sample",
        )
    )) as client:
        first = download_media(
            media, tmp_path, client=client, pacer=pacer, limiter=limiter,
        )
        assert first.status is DownloadStatus.BLOCKED
        second = download_media(
            media, tmp_path, client=client, pacer=pacer, limiter=limiter,
        )
        assert second.status is DownloadStatus.DOWNLOADED
    assert waits == [4.0]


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


def test_download_limiter_applies_rps_as_minimum_transfer_interval():
    now = [0.0]
    waits: list[float] = []

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        now[0] += seconds

    limiter = BatchCooldownLimiter(
        cooldown_ms=1000, rps=0.25, clock=lambda: now[0], sleep=sleep,
    )
    limiter.wait()
    limiter.increment()
    limiter.wait()
    assert waits == [4.0]


@pytest.mark.parametrize(
    "kwargs",
    [{"cooldown_ms": -1}, {"batch_cooldown_ms": -1}, {"batch_size": 0}, {"rps": 0}],
)
def test_invalid_download_limiter_configuration(kwargs):
    with pytest.raises(ValueError):
        BatchCooldownLimiter(**kwargs)
