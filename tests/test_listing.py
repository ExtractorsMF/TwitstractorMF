"""Live listing orchestration with synthetic payloads and a fake transport."""

from __future__ import annotations

import base64

import pytest
from test_timeline import OWNER, _photo, _photo_page, _post, _video

from twitstractormf._internal.scrape import listing
from twitstractormf._internal.scrape.avatar import avatar_media, banner_media
from twitstractormf._internal.scrape.report import ScrapeReport
from twitstractormf._internal.scrape.walker import WalkResult
from twitstractormf.api import TwitsAPI
from twitstractormf.auth import load_cookies_dict
from twitstractormf.client import Twitscraper
from twitstractormf.models import Profile
from twitstractormf.rate_limit import RateLimitConfig, RequestPacer


def _encoded(user_id: str = OWNER) -> str:
    return base64.b64encode(f"User:{user_id}".encode()).decode()


def _photo_payload(*tweets: dict) -> dict:
    payload = _photo_page(*tweets)
    payload["data"]["user_result_by_screen_name"]["result"]["id"] = _encoded()
    return payload


def _video_payload(*tweets: dict) -> dict:
    return {"data": {"user_result_by_screen_name": {"result": {
        "id": _encoded(),
        "profile_user_video_timeline": {"timeline": {"instructions": [{
            "entries": [
                *[
                    {"content": {"itemContent": {"tweet_results": {"result": post}}}}
                    for post in tweets
                ],
                {"content": {"cursor_type": "Bottom", "value": "next"}},
            ]
        }]}},
    }}}}


def _fake_transport(monkeypatch, payloads: dict, calls: list):
    class FakeTransport:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.closed = False
            calls.append(("init", kwargs))

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.closed = True

        def fetch_page(self, source, cursor):
            calls.append(("fetch", source, cursor))
            return payloads[source]

    monkeypatch.setattr(listing, "XTimelineTransport", FakeTransport)


def test_scrape_posts_reconciles_mixed_carousel_with_one_request_per_source(monkeypatch):
    cookies = load_cookies_dict({"auth_token": "fixture", "ct0": "csrf"})
    discovered: list = []
    specs = {"photo": object(), "video": object()}

    def fake_discover(username, jar, **kwargs):
        discovered.append((username, jar))
        return specs

    monkeypatch.setattr(listing, "discover_timeline_requests", fake_discover)
    payloads = {
        "photo": _photo_payload(
            _post("postA", [_video("v1", with_variants=False), _photo("p1", "a.jpg")])
        ),
        "video": _video_payload(_post("postA", [_video("v1")])),
    }
    calls: list = []
    _fake_transport(monkeypatch, payloads, calls)

    result = listing.scrape_posts("demo", cookies=cookies)

    assert discovered == [("demo", cookies)]
    assert [call[1:] for call in calls if call[0] == "fetch"] == [
        ("photo", None),
        ("video", None),
    ]
    init = next(call[1] for call in calls if call[0] == "init")
    assert init["cookies"] is cookies
    assert init["requests"] is specs
    assert init["max_requests"] == 2
    assert init["timeout"] == 15.0
    assert init["stop_on_restriction"] is False
    assert init["rate_limit"] is None
    post = result.posts[0]
    assert post.id == "postA"
    assert [(media.index, media.type) for media in post.media] == [
        (1, "video"),
        (2, "image"),
    ]
    assert result.unresolved == []
    assert result.report.posts == 1
    assert result.report.media == 2
    assert result.report.pages_fetched == 2
    assert result.report.truncated
    assert result.source_stop_reasons == {"photo": "page_budget", "video": "page_budget"}


def test_photo_only_discovery_returns_partial_posts_with_explicit_error(monkeypatch):
    cookies = load_cookies_dict({"auth_token": "fixture", "ct0": "csrf"})
    monkeypatch.setattr(
        listing, "discover_timeline_requests",
        lambda username, jar, **kwargs: {"photo": object()},
    )
    calls: list = []
    _fake_transport(
        monkeypatch,
        {"photo": _photo_payload(_post("postA", [_photo("p1", "a.jpg")]))},
        calls,
    )
    result = listing.scrape_posts("demo", cookies=cookies)
    assert [post.id for post in result.posts] == ["postA"]
    assert result.report.media == 1
    assert result.report.api_error == "KeyError"
    assert result.report.truncated
    assert result.source_stop_reasons["video"] == "request_or_schema_error"


@pytest.mark.parametrize("source", ["photo", "video"])
def test_single_source_listing_validates_owner_without_requesting_other_source(
    monkeypatch, source,
):
    cookies = load_cookies_dict({"auth_token": "fixture", "ct0": "csrf"})
    observed: list[str] = []

    def fake_discover(username, jar, *, source, **kwargs):
        observed.append(source)
        return {source: object()}

    monkeypatch.setattr(listing, "discover_timeline_requests", fake_discover)
    payloads = {
        "photo": _photo_payload(_post("postA", [_photo("p1", "a.jpg")])),
        "video": _video_payload(_post("postB", [_video("v1")])),
    }
    calls: list = []
    _fake_transport(monkeypatch, {source: payloads[source]}, calls)

    result = listing.scrape_posts("demo", cookies=cookies, source=source)
    assert observed == [source]
    assert [call[1] for call in calls if call[0] == "fetch"] == [source]
    assert result.owner_user_id == OWNER
    assert len(result.posts) == 1
    assert result.posts[0].media[0].type == ("image" if source == "photo" else "video")
    assert result.report.api_error == ""
    assert result.report.truncated
    assert result.source_stop_reasons[
        "video" if source == "photo" else "photo"
    ] == "not_requested"


def test_twits_api_get_posts_records_last_report(monkeypatch):
    cookies = load_cookies_dict({"auth_token": "fixture", "ct0": "csrf"})
    payloads = {
        "photo": _photo_payload(
            _post("postA", [_photo("p1", "a.jpg")]),
            _post("postB", [_photo("p2", "b.jpg")]),
        ),
        "video": _video_payload(),
    }
    calls: list = []
    _fake_transport(monkeypatch, payloads, calls)
    monkeypatch.setattr(
        listing, "discover_timeline_requests",
        lambda username, jar, **kwargs: {"photo": object(), "video": object()},
    )
    config = RateLimitConfig(enabled=False)
    api = TwitsAPI(cookies=cookies, timeout=9.0, rate_limit=config,
                   stop_on_restriction=True)
    posts = api.get_posts("demo", limit=1)
    assert [post.id for post in posts] == ["postA"]
    assert api.last_report.posts == 1
    assert api.last_report.media == 1
    assert api.last_report.truncated
    init = next(call[1] for call in calls if call[0] == "init")
    assert init["timeout"] == 9.0
    assert init["rate_limit"] is config
    assert init["stop_on_restriction"] is True


def test_twits_api_passes_impersonate_to_live_transport(monkeypatch):
    pytest.importorskip("curl_cffi", reason="requires the [antibot] extra")
    cookies = load_cookies_dict({"auth_token": "fixture", "ct0": "csrf"})
    payloads = {"photo": _photo_payload(_post("postA", [_photo("p1", "a.jpg")])),
                "video": _video_payload()}
    calls: list = []
    _fake_transport(monkeypatch, payloads, calls)
    monkeypatch.setattr(
        listing, "discover_timeline_requests",
        lambda username, jar, **kwargs: {"photo": object(), "video": object()},
    )
    api = TwitsAPI(cookies=cookies, impersonate="chrome")
    posts = api.get_posts("demo", limit=1)
    assert [post.id for post in posts] == ["postA"]
    init = next(call[1] for call in calls if call[0] == "init")
    assert init["impersonate"] == "chrome"


def test_twitscraper_passes_rate_and_session_config_to_live_posts(monkeypatch):
    cookies = load_cookies_dict({"auth_token": "fixture", "ct0": "csrf"})
    payloads = {"photo": _photo_payload(_post("postA", [_photo("p1", "a.jpg")])),
                "video": _video_payload()}
    calls: list = []
    _fake_transport(monkeypatch, payloads, calls)
    monkeypatch.setattr(
        listing, "discover_timeline_requests",
        lambda username, jar, **kwargs: {"photo": object(), "video": object()},
    )
    scraper = Twitscraper(
        cookies={"auth_token": "fixture", "ct0": "csrf"},
        timeout=8.0,
        rate_limit=True,
        cooldown_ms=10,
        cooldown_after_100_ms=20,
        rps=2.0,
        stop_on_restriction=True,
    )
    posts = scraper.get_posts("demo")
    assert [post.id for post in posts] == ["postA"]
    assert scraper.last_report.posts == 1
    init = next(call[1] for call in calls if call[0] == "init")
    config = init["rate_limit"]
    assert config.enabled is True
    assert config.cooldown_ms == 10
    assert config.cooldown_after_100_ms == 20
    assert config.rps == 2.0
    assert init["stop_on_restriction"] is True
    assert init["timeout"] == 8.0
    assert isinstance(init["cookies"], type(cookies))
    assert init["pacer"] is scraper.request_pacer


def test_pacer_marks_browser_completion_before_first_timeline_replay(monkeypatch):
    cookies = load_cookies_dict({"auth_token": "fixture", "ct0": "csrf"})
    now = [0.0]
    waits: list[float] = []

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        now[0] += seconds

    pacer = RequestPacer(
        RateLimitConfig(), clock=lambda: now[0], sleep=sleep,
    )
    monkeypatch.setattr(
        listing, "discover_timeline_requests",
        lambda username, jar, **kwargs: {"photo": object(), "video": object()},
    )
    payloads = {
        "photo": _photo_payload(_post("postA", [_photo("p1", "a.jpg")])),
        "video": _video_payload(),
    }

    class PacedTransport:
        def __init__(self, **kwargs):
            assert kwargs["pacer"] is pacer

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def fetch_page(self, source, cursor):
            pacer.wait()
            return payloads[source]

    monkeypatch.setattr(listing, "XTimelineTransport", PacedTransport)
    result = listing.scrape_posts("demo", cookies=cookies, pacer=pacer)
    assert result.report.pages_fetched == 2
    assert waits == [4.0, 4.0]


def test_posts_validation_fails_before_browser_or_network(monkeypatch):
    cookies = load_cookies_dict({"auth_token": "fixture", "ct0": "csrf"})
    monkeypatch.setattr(
        listing, "discover_timeline_requests",
        lambda *args: pytest.fail("browser must not be opened"),
    )
    with pytest.raises(ValueError, match="session"):
        listing.scrape_posts("demo", cookies=None)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="session"):
        listing.list_posts("demo")
    with pytest.raises(ValueError, match="handle"):
        listing.scrape_posts("bad handle", cookies=cookies)
    for limit in (0, -1, True, 1.5):
        with pytest.raises(ValueError, match="budget"):
            listing.scrape_posts("demo", cookies=cookies, limit=limit)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="budget"):
        listing.scrape_posts("demo", cookies=cookies, max_pages_per_source=6)
    with pytest.raises(ValueError, match="session"):
        TwitsAPI().get_posts("demo")
    with pytest.raises(ValueError, match="session"):
        Twitscraper().get_posts("demo")


def test_twits_api_get_profile_uses_browser_discovery_and_updates_report(monkeypatch):
    cookies = load_cookies_dict({"auth_token": "fixture", "ct0": "csrf"})
    avatar_fixture = avatar_media(
        "https://pbs.twimg.com/profile_images/123/avatar_200x200.jpg", "demo"
    )
    banner_fixture = banner_media(
        "https://pbs.twimg.com/profile_banners/42/987/600x200", "demo", "image/jpeg"
    )
    requested: list[tuple[bool, bool]] = []

    def fake_discover(username, jar, *, avatar: bool, banner: bool, **kwargs):
        requested.append((avatar, banner))
        return (
            avatar_fixture if avatar else None,
            banner_fixture if banner else None,
        )

    monkeypatch.setattr(listing, "discover_profile", fake_discover)
    api = TwitsAPI(cookies=cookies)
    profile = api.get_profile("demo")
    assert profile.profile_pic_media == avatar_fixture
    assert profile.banner_media == banner_fixture
    assert profile.profile_pic_url == avatar_fixture.url
    assert profile.banner_url == banner_fixture.url
    assert api.last_report.profile_pic is True
    assert api.last_report.banner is True
    assert requested == [(True, True)]

    only_banner = api.get_profile("demo", include_avatar=False)
    assert only_banner.profile_pic_media is None
    assert only_banner.banner_media == banner_fixture
    assert api.last_report.profile_pic is False
    assert api.last_report.banner is True
    assert requested[-1] == (False, True)

    with pytest.raises(ValueError, match="session"):
        TwitsAPI().get_profile("demo")
    with pytest.raises(ValueError, match="handle"):
        api.get_profile("bad handle")
    with pytest.raises(ValueError, match="at least one"):
        api.get_profile("demo", include_avatar=False, include_banner=False)


def test_scrape_posts_paginates_bounded_pages_and_passes_budget(monkeypatch):
    cookies = load_cookies_dict({"auth_token": "fixture", "ct0": "csrf"})
    monkeypatch.setattr(
        listing, "discover_timeline_requests",
        lambda username, jar, **kwargs: {"photo": object(), "video": object()},
    )

    photo_first = _photo_payload(_post("postA", [_photo("p1", "a.jpg")]))
    photo_second = _photo_payload(_post("postB", [_photo("p2", "b.jpg")]))
    # Remove bottom cursor from second page so walker stops naturally.
    photo_root = photo_second["data"]["user_result_by_screen_name"]["result"]
    photo_root["profile_user_photo_timeline"]["timeline"]["instructions"][1]["entries"] = []
    video_first = {
        "data": {"user_result_by_screen_name": {"result": {
            "id": _encoded(),
            "profile_user_video_timeline": {"timeline": {"instructions": [{
                "entries": [
                    {"content": {"itemContent": {"tweet_results": {"result": _post(
                        "postV1", [_video("v1")]
                    )}}}},
                    {"content": {"cursor_type": "Bottom", "value": "next-video"}},
                ]
            }]}},
        }}}
    }
    video_second = {
        "data": {"user_result_by_screen_name": {"result": {
            "id": _encoded(),
            "profile_user_video_timeline": {"timeline": {"instructions": [{
                "entries": [{"content": {"itemContent": {"tweet_results": {"result": _post(
                    "postV2", [_video("v2")]
                )}}}}],
            }]}},
        }}}
    }

    calls = []

    class FakeTransport:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            calls.append(("init", kwargs))

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def fetch_page(self, source, cursor):
            calls.append(("fetch", source, cursor))
            if source == "photo" and cursor is None:
                return photo_first
            if source == "photo" and cursor == "next":
                return photo_second
            if source == "video" and cursor is None:
                return video_first
            if source == "video" and cursor == "next-video":
                return video_second
            raise AssertionError((source, cursor))

    monkeypatch.setattr(listing, "XTimelineTransport", FakeTransport)
    result = listing.scrape_posts("demo", cookies=cookies, max_pages_per_source=2)
    assert [p.id for p in result.posts] == ["postA", "postB", "postV1", "postV2"]
    assert result.report.pages_fetched == 4
    assert result.report.truncated
    assert result.source_stop_reasons == {
        "photo": "cursor_missing", "video": "cursor_missing",
    }
    init = next(call[1] for call in calls if call[0] == "init")
    assert init["max_requests"] == 4


def test_get_posts_exposes_verified_owner_user_id(monkeypatch):
    payloads = {"photo": _photo_payload(_post("postA", [_photo("p1", "a.jpg")])),
                "video": _video_payload()}
    calls: list = []
    _fake_transport(monkeypatch, payloads, calls)
    monkeypatch.setattr(
        listing, "discover_timeline_requests",
        lambda username, jar, **kwargs: {"photo": object(), "video": object()},
    )
    scraper = Twitscraper(cookies={"auth_token": "fixture", "ct0": "csrf"})
    scraper.get_posts("demo")
    assert scraper.last_owner_user_id == OWNER


def test_verified_owner_id_never_leaks_to_another_profile_or_failed_lookup(monkeypatch):
    api = TwitsAPI(cookies=load_cookies_dict({"auth_token": "fixture", "ct0": "csrf"}))
    monkeypatch.setattr(
        "twitstractormf.api.scrape_posts",
        lambda username, **kwargs: WalkResult([], [], ScrapeReport(), {}, owner_user_id=OWNER),
    )
    monkeypatch.setattr(
        "twitstractormf.api.fetch_profile",
        lambda username, **kwargs: Profile(username=username),
    )
    api.get_posts("demo")
    assert api.get_profile("demo").user_id == OWNER
    assert api.get_profile("other").user_id is None

    def fail_new_profile(username, **kwargs):
        raise ValueError("synthetic discovery failed")

    monkeypatch.setattr("twitstractormf.api.scrape_posts", fail_new_profile)
    with pytest.raises(ValueError, match="synthetic discovery"):
        api.get_posts("other")
    assert api.last_owner_user_id is None
    assert api.get_profile("demo").user_id is None


def test_twitscraper_passes_max_pages_to_live_posts(monkeypatch):
    payloads = {"photo": _photo_payload(_post("postA", [_photo("p1", "a.jpg")])),
                "video": _video_payload()}
    calls: list = []
    _fake_transport(monkeypatch, payloads, calls)
    monkeypatch.setattr(
        listing, "discover_timeline_requests",
        lambda username, jar, **kwargs: {"photo": object(), "video": object()},
    )
    scraper = Twitscraper(
        cookies={"auth_token": "fixture", "ct0": "csrf"},
        max_pages_per_source=3,
    )
    scraper.get_posts("demo")
    init = next(call[1] for call in calls if call[0] == "init")
    assert init["max_requests"] == 6


def test_default_max_pages_uses_max_safe_budget(monkeypatch):
    payloads = {"photo": _photo_payload(_post("postA", [_photo("p1", "a.jpg")])),
                "video": _video_payload()}
    calls: list = []
    _fake_transport(monkeypatch, payloads, calls)
    monkeypatch.setattr(
        listing, "discover_timeline_requests",
        lambda username, jar, **kwargs: {"photo": object(), "video": object()},
    )
    scraper = Twitscraper(cookies={"auth_token": "fixture", "ct0": "csrf"})
    scraper.get_posts("demo")
    init = next(call[1] for call in calls if call[0] == "init")
    # Omitted max_pages defaults to the max safe budget (5 pages/source => 10 requests).
    assert init["max_requests"] == 10


def test_list_posts_returns_posts_without_report(monkeypatch):
    cookies = load_cookies_dict({"auth_token": "fixture", "ct0": "csrf"})
    payloads = {"photo": _photo_payload(_post("postA", [_photo("p1", "a.jpg")])),
                "video": _video_payload()}
    calls: list = []
    _fake_transport(monkeypatch, payloads, calls)
    monkeypatch.setattr(
        listing, "discover_timeline_requests",
        lambda username, jar, **kwargs: {"photo": object(), "video": object()},
    )
    posts = listing.list_posts("demo", cookies=cookies)
    assert [post.id for post in posts] == ["postA"]
