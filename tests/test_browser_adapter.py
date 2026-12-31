"""Fake browser events only; tests must never navigate or contact X."""

from __future__ import annotations

import pytest
from test_discovery import _event

from twitstractormf._internal.scrape.browser_adapter import PassivePageObserver
from twitstractormf._internal.scrape.discovery import DiscoveryIncomplete
from twitstractormf.safety import SiteRestriction


class FakePage:
    def __init__(self):
        self.callbacks = []
        self.subscriptions = []

    def on(self, event, callback):
        self.subscriptions.append(event)
        self.callbacks.append(callback)

    def remove_listener(self, event, callback):
        self.callbacks.remove(callback)

    def emit(self, response):
        for callback in list(self.callbacks):
            callback(response)


class FakeRequest:
    def __init__(self, headers):
        self.headers = {key.lower(): value for key, value in headers.items()}
        self.read_keys = []

    def header_value(self, name):
        self.read_keys.append(name.lower())
        return self.headers.get(name.lower())


class FakeResponse:
    def __init__(
        self, source="photo", *, status=200, mime="application/json",
        host="x.com", broken=False, size=None,
    ):
        event = _event(source, status=status, content_type=mime, host=host)
        self.url = event.url
        self.status = status
        self.headers = {"content-type": mime}
        if size is not None:
            self.headers["content-length"] = str(size)
        self.request = FakeRequest(event.request_headers)
        self.body = event.body
        self.broken = broken
        self.json_calls = 0

    def json(self):
        self.json_calls += 1
        if self.broken:
            raise RuntimeError("synthetic-signed-url-must-not-be-reported")
        return self.body


def test_existing_page_exposes_two_valid_sources_without_reading_cookie():
    page = FakePage()
    photo = FakeResponse("photo")
    video = FakeResponse("video")
    with PassivePageObserver(page, "demo") as observer:
        assert page.subscriptions == ["response"]
        page.emit(photo)
        page.emit(video)
        specs = observer.complete()
        assert set(specs) == {"photo", "video"}
        assert page.callbacks == []
    assert "cookie" not in photo.request.read_keys
    assert "cookie" not in video.request.read_keys
    assert "x-csrf-token" not in photo.request.read_keys
    assert photo.json_calls == video.json_calls == 1


def test_missing_source_stays_disabled_and_unsubscribes():
    page = FakePage()
    with PassivePageObserver(page, "demo") as observer:
        page.emit(FakeResponse("photo"))
        with pytest.raises(DiscoveryIncomplete, match="video timeline source missing"):
            observer.complete()
        assert page.callbacks == []


def test_photo_only_mode_accepts_only_verified_observation():
    page = FakePage()
    with PassivePageObserver(page, "demo") as observer:
        page.emit(FakeResponse("photo"))
        assert set(observer.complete(allow_photo_only=True)) == {"photo"}
        assert page.callbacks == []


@pytest.mark.parametrize(("status", "mime"), [(403, "application/json"), (200, "text/html")])
def test_restriction_unsubscribes_without_parsing_body_or_credentials(status, mime):
    page = FakePage()
    response = FakeResponse("photo", status=status, mime=mime)
    with PassivePageObserver(page, "demo") as observer:
        page.emit(response)
        assert page.callbacks == []
        with pytest.raises(SiteRestriction):
            observer.complete()
    assert response.json_calls == 0
    assert response.request.read_keys == []


def test_browser_error_remains_generic_and_stops_listening():
    page = FakePage()
    with PassivePageObserver(page, "demo") as observer:
        page.emit(FakeResponse("photo", broken=True))
        assert page.callbacks == []
        with pytest.raises(DiscoveryIncomplete) as captured:
            observer.complete()
    assert "synthetic-signed-url" not in str(captured.value)


def test_unrelated_responses_are_not_read_or_adopted():
    page = FakePage()
    foreign = FakeResponse("photo", host="x.com.evil.test")
    with PassivePageObserver(page, "demo") as observer:
        page.emit(foreign)
        assert foreign.json_calls == 0
        assert foreign.request.read_keys == []
        with pytest.raises(DiscoveryIncomplete):
            observer.complete()


def test_oversized_response_is_not_decoded():
    page = FakePage()
    oversized = FakeResponse("photo", size=9 * 1024 * 1024)
    with PassivePageObserver(page, "demo") as observer:
        page.emit(oversized)
        with pytest.raises(DiscoveryIncomplete):
            observer.complete()
    assert oversized.json_calls == 0


def test_browser_event_exception_does_not_leak_its_request_url():
    class BrokenResponse:
        @property
        def url(self):
            raise RuntimeError("synthetic-signed-url-must-not-be-reported")

    page = FakePage()
    with PassivePageObserver(page, "demo") as observer:
        page.emit(BrokenResponse())
        assert page.callbacks == []
        with pytest.raises(DiscoveryIncomplete) as captured:
            observer.complete()
    assert "synthetic-signed-url" not in str(captured.value)


def test_closed_page_listener_failure_still_blocks_later_processing():
    class ClosedPage(FakePage):
        def remove_listener(self, event, callback):
            raise RuntimeError("synthetic-request-url-must-not-be-reported")

    page = ClosedPage()
    observer = PassivePageObserver(page, "demo")
    observer.attach()
    observer.close()
    page.emit(FakeResponse("photo"))
    with pytest.raises(DiscoveryIncomplete, match="cannot be attached"):
        observer.attach()


@pytest.mark.parametrize(
    ("path", "status"),
    [
        ("/i/api/graphql/otherOperation", 429),
        ("/i/api/graphql/otherOperation", 403),
        ("/i/flow/login", 200),
        ("/account/access", 200),
    ],
)
def test_account_restriction_outside_media_timeline_aborts_capture(path, status):
    page = FakePage()
    response = FakeResponse("photo", status=status)
    response.url = f"https://x.com{path}"
    with PassivePageObserver(page, "demo") as observer:
        page.emit(FakeResponse("photo"))
        page.emit(FakeResponse("video"))
        page.emit(response)
        assert page.callbacks == []
        with pytest.raises(SiteRestriction):
            observer.complete()
    assert response.request.read_keys == []
    assert response.json_calls == 0


def test_unrelated_host_429_does_not_invalidate_account():
    page = FakePage()
    foreign = FakeResponse("photo", host="x.com.evil.test", status=429)
    with PassivePageObserver(page, "demo") as observer:
        page.emit(foreign)
        page.emit(FakeResponse("photo"))
        page.emit(FakeResponse("video"))
        assert set(observer.complete()) == {"photo", "video"}
