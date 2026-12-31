"""Fake browser pages for timeline discovery; never navigate or contact X."""

from __future__ import annotations

import json
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest
from test_discovery import _event

from twitstractormf._internal.scrape.discovery import DiscoveryIncomplete
from twitstractormf._internal.scrape.timeline_runner import (
    _MAX_API_REQUESTS,
    _timeline_requests_from_page,
    discover_timeline_requests,
)
from twitstractormf.auth import load_cookies_dict
from twitstractormf.safety import SiteRestriction


class FakeRequest:
    def __init__(self, headers: dict[str, str]):
        self.headers = {key.lower(): value for key, value in headers.items()}
        self.read_keys: list[str] = []

    def header_value(self, name: str) -> str | None:
        self.read_keys.append(name.lower())
        return self.headers.get(name.lower())


class FakeResponse:
    def __init__(
        self,
        source: str | None,
        *,
        status: int = 200,
        mime: str = "application/json",
        host: str = "api.x.com",
        prefix: str = "/graphql",
        path: str | None = None,
    ):
        if path is not None:
            self.url = f"https://x.com{path}"
            self.status = status
            self.headers = {"content-type": mime}
            self.request = FakeRequest({})
            self.body: dict | None = None
        else:
            operation = (
                "UserPhotoTimeline" if source == "photo" else "UserVideoTimeline"
            )
            event = _event(source or "photo", status=status, content_type=mime, host="x.com")
            self.url = (
                f"https://{host}{prefix}/syntheticId/{operation}?"
                + urlencode({
                    "variables": json.dumps({"screenName": "demo", "count": 2}),
                })
            )
            self.status = status
            self.headers = {"content-type": mime}
            self.request = FakeRequest(event.request_headers)
            self.body = event.body
        self.json_calls = 0

    def json(self):
        self.json_calls += 1
        return self.body


class FakeLocator:
    def __init__(self, page: FakePage, name: str):
        self.page = page
        self.name = name
        self.first = self
        self.clicks = 0

    def count(self) -> int:
        return 1

    def click(self, **kwargs):
        self.clicks += 1
        self.page.clicks.append(self.name)
        if self.name == self.page.sensitive_button and self.page.sensitive_notice:
            self.page.sensitive_notice = None
            self.page.emit(self.page.photo_response)
        if self.name == "Videos" and self.page.video_response is not None:
            self.page.emit(self.page.video_response)


class EmptyLocator:
    def count(self) -> int:
        return 0

    @property
    def first(self):
        raise AssertionError("first must not be accessed on an empty locator")


class FakePage:
    def __init__(
        self,
        *,
        emit_video: bool = True,
        restrict: bool = False,
        emit_photo: bool = True,
        redirect_url: str | None = None,
        extra_graphql_routes: int = 0,
        visible_own_photo: bool = False,
        sensitive_notice: str | None = None,
        sensitive_button: str = "Sí, ver perfil",
    ):
        self.url = "https://x.com/demo/media"
        self.callbacks: list = []
        self.routes: list = []
        self.closed = False
        self.clicks: list[str] = []
        self.timeouts: list[int] = []
        self.goto_url: str | None = None
        self.emit_video = emit_video
        self.restrict = restrict
        self.emit_photo = emit_photo
        self.redirect_url = redirect_url
        self.extra_graphql_routes = extra_graphql_routes
        self.visible_own_photo = visible_own_photo
        self.sensitive_notice = sensitive_notice
        self.sensitive_button = sensitive_button
        self.photo_response = FakeResponse("photo")
        self.video_response = FakeResponse("video") if emit_video else None
        self.recorded_routes: list = []

    def on(self, event: str, callback) -> None:
        assert event == "response"
        self.callbacks.append(callback)

    def remove_listener(self, event: str, callback) -> None:
        if callback in self.callbacks:
            self.callbacks.remove(callback)

    def route(self, pattern: str, callback) -> None:
        assert pattern == "**/*"
        self.routes.append(callback)

    def emit(self, response) -> None:
        for callback in list(self.callbacks):
            callback(response)

    def goto(self, url: str, **kwargs):
        self.goto_url = url
        assert kwargs["wait_until"] == "domcontentloaded"
        if self.restrict:
            self.emit(FakeResponse(None, status=429, path="/i/flow/login", mime="text/html"))
            return SimpleNamespace(status=200)
        if self.emit_photo and not self.sensitive_notice:
            self.emit(self.photo_response)
        for _ in range(self.extra_graphql_routes):
            route = FakeRoute(
                "https://api.x.com/graphql/syntheticId/UserPhotoTimeline", "xhr"
            )
            self.routes[0](route)
            self.recorded_routes.append(route)
        if self.redirect_url is not None:
            self.url = self.redirect_url
        return SimpleNamespace(status=200)

    def wait_for_timeout(self, timeout: int) -> None:
        assert timeout <= 5000
        self.timeouts.append(timeout)

    def get_by_role(self, role: str, *, name: str, exact: bool = True):
        if role == "button" and name == self.sensitive_button and self.sensitive_notice:
            return FakeLocator(self, name)
        if role in {"tab", "button"} and name == "Photos":
            return FakeLocator(self, "Photos")
        return EmptyLocator()

    def get_by_text(self, text: str, *, exact: bool = True):
        if self.sensitive_notice and not exact and text in self.sensitive_notice:
            return FakeLocator(self, "sensitive notice")
        if text == "Videos":
            return FakeLocator(self, "Videos")
        return EmptyLocator()

    def evaluate(self, script: str, username: str) -> bool:
        assert username == "demo"
        return self.visible_own_photo

    def close(self) -> None:
        self.closed = True


class FakeRoute:
    def __init__(self, url: str, kind: str = "xhr", method: str = "GET"):
        self.request = SimpleNamespace(url=url, resource_type=kind, method=method)
        self.action = ""

    def abort(self):
        self.action = "aborted"

    def continue_(self):
        self.action = "allowed"


def test_two_sources_are_observed_after_photo_and_video_controls():
    page = FakePage()
    requests = _timeline_requests_from_page(page, "demo")
    assert set(requests) == {"photo", "video"}
    assert page.goto_url == "https://x.com/demo/media"
    assert page.clicks == ["Photos", "Videos"]
    assert page.callbacks == []
    assert not page.closed
    assert requests["photo"].endpoint == (
        "https://api.x.com/graphql/syntheticId/UserPhotoTimeline"
    )
    assert requests["video"].endpoint == (
        "https://api.x.com/graphql/syntheticId/UserVideoTimeline"
    )
    assert page.photo_response.request.read_keys
    assert "cookie" not in page.photo_response.request.read_keys
    assert "x-csrf-token" not in page.photo_response.request.read_keys


def test_photo_only_does_not_click_or_require_video_control():
    page = FakePage(emit_video=False)
    assert set(_timeline_requests_from_page(page, "demo", source="photo")) == {"photo"}
    assert page.clicks == ["Photos"]


@pytest.mark.parametrize(
    ("warning", "button"),
    [
        ("Advertencia: Este perfil puede incluir contenido potencialmente delicado",
         "Sí, ver perfil"),
        ("Caution: This profile may include potentially sensitive content",
         "Yes, view profile"),
    ],
)
def test_sensitive_profile_notice_is_confirmed_before_photo_discovery(warning, button):
    page = FakePage(sensitive_notice=warning, sensitive_button=button)
    assert set(_timeline_requests_from_page(page, "demo", source="photo")) == {"photo"}
    assert page.clicks == [button, "Photos"]


def test_unrecognized_notice_does_not_confirm_profile_or_invent_timeline():
    page = FakePage(sensitive_notice="Sign in to continue")
    with pytest.raises(DiscoveryIncomplete, match="no X timeline"):
        _timeline_requests_from_page(page, "demo", source="photo")
    assert "Sí, ver perfil" not in page.clicks


def test_sensitive_notice_on_another_profile_is_not_confirmed():
    page = FakePage(
        sensitive_notice="Este perfil puede incluir contenido potencialmente delicado",
        redirect_url="https://x.com/another/media",
    )
    with pytest.raises(ValueError, match="redirected"):
        _timeline_requests_from_page(page, "demo", source="photo")
    assert "Sí, ver perfil" not in page.clicks


def test_video_only_uses_verified_video_without_photo_response():
    page = FakePage(emit_photo=False)
    assert set(_timeline_requests_from_page(page, "demo", source="video")) == {"video"}
    assert page.clicks == ["Videos"]


def test_video_only_falls_back_to_photo_timeline_when_video_response_missing():
    page = FakePage(emit_video=False)
    observed = _timeline_requests_from_page(page, "demo", source="video")
    assert set(observed) == {"video"}
    assert observed["video"].source == "video"


def test_spanish_media_tabs_use_explicit_localized_controls():
    class SpanishPage(FakePage):
        def get_by_role(self, role: str, *, name: str, exact: bool = True):
            if role == "tab" and name == "Fotos":
                return FakeLocator(self, "Fotos")
            if role == "menuitem" and name == "Vídeos":
                return FakeLocator(self, "Videos")
            return EmptyLocator()

        def get_by_text(self, text: str, *, exact: bool = True):
            return EmptyLocator()

    page = SpanishPage()
    requests = _timeline_requests_from_page(page, "demo")
    assert set(requests) == {"photo", "video"}
    assert page.clicks == ["Fotos", "Videos"]


def test_restriction_closes_page_and_discards_partial_observation():
    page = FakePage(restrict=True)
    with pytest.raises(SiteRestriction):
        _timeline_requests_from_page(page, "demo")
    assert page.closed
    assert page.callbacks == []


def test_missing_video_response_returns_verified_photo_only():
    page = FakePage(emit_video=False)
    requests = _timeline_requests_from_page(page, "demo")
    assert set(requests) == {"photo"}
    assert page.callbacks == []


def test_missing_video_control_preserves_only_observed_photo_without_scrolling():
    page = FakePage()
    page.get_by_text = lambda text, exact=True: EmptyLocator()  # type: ignore[method-assign]
    requests = _timeline_requests_from_page(page, "demo")
    assert set(requests) == {"photo"}
    assert page.clicks == ["Photos"]
    assert page.callbacks == []


def test_missing_both_sources_fails_closed_even_without_video_control():
    page = FakePage(emit_photo=False, emit_video=False)
    page.get_by_text = lambda text, exact=True: EmptyLocator()  # type: ignore[method-assign]
    with pytest.raises(DiscoveryIncomplete):
        _timeline_requests_from_page(page, "demo")
    assert page.callbacks == []


def test_visible_own_photo_with_empty_observed_timeline_fails_explicitly():
    page = FakePage(visible_own_photo=True)
    with pytest.raises(DiscoveryIncomplete, match="empty while own profile photos"):
        _timeline_requests_from_page(page, "demo")
    assert page.clicks == ["Photos"]
    assert page.callbacks == []


def test_visible_photo_with_observed_tweet_does_not_trigger_empty_mismatch():
    page = FakePage(visible_own_photo=True)
    assert page.photo_response.body is not None
    result = page.photo_response.body["data"]["user_result_by_screen_name"]["result"]
    result["profile_user_photo_timeline"]["timeline"]["instructions"] = [
        {"module_items": [{
            "item": {"itemContent": {"tweet_results": {"result": {"rest_id": "1"}}}}
        }]}
    ]
    assert set(_timeline_requests_from_page(page, "demo")) == {"photo", "video"}


def test_redirect_away_from_media_tab_fails_closed():
    page = FakePage(redirect_url="https://x.com/demo/media?filter=other")
    with pytest.raises(ValueError, match="redirected"):
        _timeline_requests_from_page(page, "demo")
    assert page.callbacks == []
    for url in (
        "https://x.com/demo/media?filter=video",
        "https://x.com/demo/media?filter=videos",
    ):
        assert set(_timeline_requests_from_page(FakePage(redirect_url=url), "demo")) == {
            "photo",
            "video",
        }


def test_route_guard_allows_x_graphql_counts_api_and_blocks_unsafe_requests():
    page = FakePage()
    _timeline_requests_from_page(page, "demo")
    route = page.routes[0]

    media = FakeRoute("https://pbs.twimg.com/media/other.jpg", "image")
    route(media)
    assert media.action == "aborted"
    post = FakeRoute("https://api.x.com/graphql/syntheticId/CreateTweet", "xhr", "POST")
    route(post)
    assert post.action == "aborted"
    foreign = FakeRoute("https://x.com.evil.test/graphql/syntheticId/UserPhotoTimeline")
    route(foreign)
    assert foreign.action == "aborted"
    allowed = FakeRoute("https://api.x.com/graphql/syntheticId/UserPhotoTimeline")
    route(allowed)
    assert allowed.action == "allowed"


def test_graphql_api_budget_exhaustion_fails_closed():
    page = FakePage(extra_graphql_routes=_MAX_API_REQUESTS + 1)
    with pytest.raises(ValueError, match="budget"):
        _timeline_requests_from_page(page, "demo")
    assert page.recorded_routes[-1].action == "aborted"
    assert page.callbacks == []


def test_discover_validates_handle_and_session_before_opening_browser():
    jar = load_cookies_dict({"auth_token": "fixture", "ct0": "fixture-csrf"})
    with pytest.raises(ValueError, match="handle"):
        discover_timeline_requests("bad handle", jar)
    with pytest.raises(ValueError, match="authorized X session"):
        discover_timeline_requests(
            "demo", load_cookies_dict({"ct0": "fixture-csrf"})
        )
