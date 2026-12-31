"""Mocked X HTTP: no browser secrets, real endpoints or network requests."""

from __future__ import annotations

import json
from urllib.parse import urlencode

import httpx
import pytest

from twitstractormf._internal.scrape.transport import (
    TimelineRequest,
    XRequestError,
    XTimelineTransport,
)
from twitstractormf.api import TwitsAPI
from twitstractormf.auth import load_cookies_dict
from twitstractormf.rate_limit import RateLimitConfig
from twitstractormf.safety import SiteRestriction


def _observed(*, source: str = "photo", host: str = "x.com", name: str = "demo"):
    operation = "UserPhotoTimeline" if source == "photo" else "UserVideoTimeline"
    url = (
        f"https://{host}/i/api/graphql/syntheticId/{operation}?"
        + urlencode({
            "variables": json.dumps({"screen_name": name, "cursor": "previous"}),
            "features": json.dumps({"synthetic_feature": True}),
        })
    )
    return TimelineRequest.from_observed(
        source=source,  # type: ignore[arg-type]
        username="demo", url=url,
        headers={
            "Authorization": "Bearer synthetic-only",
            "X-CSRF-TOKEN": "untrusted-browser-value",
            "Cookie": "auth_token=do-not-copy-header",
            "X-Twitter-Active-User": "yes",
        },
    )


def _client(handler, jar):
    return httpx.Client(
        cookies=jar, transport=httpx.MockTransport(handler), follow_redirects=True
    )


def test_current_screen_name_camel_case_and_variables_only():
    url = "https://x.com/i/api/graphql/syntheticId/UserPhotoTimeline?" + urlencode({
        "variables": json.dumps({"screenName": "demo", "count": 2}),
    })
    request = TimelineRequest.from_observed(
        source="photo", username="demo", url=url,
        headers={"Authorization": "Bearer synthetic-only"},
    )
    assert set(request.params) == {"variables"}
    assert json.loads(request.query("next")["variables"]) == {
        "screenName": "demo", "count": 2, "cursor": "next",
    }
    assert json.loads(request.query(None)["variables"]) == {
        "screenName": "demo", "count": 2,
    }
    initial_url = (
        "https://x.com/i/api/graphql/syntheticId/UserPhotoTimeline?"
        + urlencode({
            "variables": json.dumps(
                {"screenName": "demo", "count": 2, "cursor": "initial"}
            ),
        })
    )
    with_initial = TimelineRequest.from_observed(
        source="photo", username="demo", url=initial_url,
        headers={"Authorization": "Bearer synthetic-only"},
    )
    assert json.loads(with_initial.query(None)["variables"]) == {
        "screenName": "demo", "count": 2, "cursor": "initial",
    }
    assert json.loads(with_initial.query("next")["variables"]) == {
        "screenName": "demo", "count": 2, "cursor": "next",
    }
    bad = url.replace("%22demo%22", "%22another%22")
    with pytest.raises(XRequestError, match="different profile"):
        TimelineRequest.from_observed(
            source="photo", username="demo", url=bad,
            headers={"Authorization": "Bearer synthetic-only"},
        )


@pytest.mark.parametrize(
    ("host", "prefix"),
    [("x.com", "/i/api/graphql"), ("api.x.com", "/graphql")],
)
@pytest.mark.parametrize("source", ["photo", "video"])
def test_current_and_legacy_endpoint_shapes_are_accepted(
    host: str, prefix: str, source: str
):
    operation = "UserPhotoTimeline" if source == "photo" else "UserVideoTimeline"
    url = f"https://{host}{prefix}/syntheticId/{operation}?" + urlencode({
        "variables": json.dumps({"screenName": "demo", "count": 20}),
    })
    request = TimelineRequest.from_observed(
        source=source,  # type: ignore[arg-type]
        username="demo", url=url,
        headers={"Authorization": "Bearer synthetic-only"},
    )
    assert request.endpoint == f"https://{host}{prefix}/syntheticId/{operation}"


@pytest.mark.parametrize(
    "url",
    [
        "https://api.x.com/i/api/graphql/syntheticId/UserPhotoTimeline",
        "https://x.com/graphql/syntheticId/UserPhotoTimeline",
        "https://api.x.com/graphql/syntheticId/UserPhotoTimeline/extra",
        "https://x.com/i/api/graphql/syntheticId/UserVideoTimeline",
    ],
)
def test_mismatched_host_path_or_operation_rejected_before_network(url: str):
    with pytest.raises(XRequestError, match="endpoint"):
        TimelineRequest.from_observed(
            source="photo", username="demo",
            url=url + "?" + urlencode({"variables": json.dumps({"screenName": "demo"})}),
            headers={"Authorization": "Bearer synthetic-only"},
        )


def test_conflicting_profile_name_keys_are_rejected():
    url = "https://x.com/i/api/graphql/syntheticId/UserPhotoTimeline?" + urlencode({
        "variables": json.dumps({"screenName": "demo", "screen_name": "another"}),
    })
    with pytest.raises(XRequestError, match="different profile"):
        TimelineRequest.from_observed(
            source="photo", username="demo", url=url,
            headers={"Authorization": "Bearer synthetic-only"},
        )


def test_auth_request_uses_scoped_cookies_csrf_and_bounded_cursor():
    jar = load_cookies_dict({"auth_token": "local-fixture", "ct0": "csrf-fixture"})
    calls = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(
            200, headers={"content-type": "application/json; charset=utf-8"},
            json={"data": {"synthetic": True}},
        )

    with _client(handle, jar) as client:
        with XTimelineTransport(
            cookies=jar, requests={"photo": _observed()}, client=client,
            rate_limit=RateLimitConfig(enabled=False),
        ) as transport:
            assert transport.fetch_page("photo", None) == {"data": {"synthetic": True}}
            transport.fetch_page("photo", "next-cursor")
        assert not client.is_closed
    assert len(calls) == 2
    first, second = calls
    assert first.url.host == "x.com"
    assert first.headers["authorization"] == "Bearer synthetic-only"
    assert first.headers["x-csrf-token"] == "csrf-fixture"
    assert "local-fixture" in first.headers["cookie"]
    assert "do-not-copy-header" not in first.headers["cookie"]
    assert json.loads(first.url.params["variables"])["cursor"] == "previous"
    assert json.loads(second.url.params["variables"])["cursor"] == "next-cursor"
    assert "synthetic_feature" in second.url.params["features"]


@pytest.mark.parametrize(
    "host", ["x.com.evil.test", "pbs.twimg.com", "localhost", "127.0.0.1"]
)
def test_untrusted_endpoint_rejected_before_network(host: str):
    with pytest.raises(XRequestError, match="endpoint"):
        _observed(host=host)


def test_wrong_profile_and_missing_metadata_fail_without_secrets():
    with pytest.raises(XRequestError, match="different profile"):
        _observed(name="other")
    jar = load_cookies_dict({"ct0": "synthetic"})
    with pytest.raises(XRequestError, match="cookies"):
        XTimelineTransport(cookies=jar, requests={"photo": _observed()})


@pytest.mark.parametrize("status", [302, 401, 403, 429])
def test_restriction_fails_closed_without_following_redirect(status: int):
    jar = load_cookies_dict({"auth_token": "local-fixture", "ct0": "csrf-fixture"})
    calls = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(
            status, headers={"location": "https://outside.example/private"}
        )

    with _client(handle, jar) as client:
        with XTimelineTransport(
            cookies=jar, requests={"photo": _observed()},
            client=client, stop_on_restriction=True,
        ) as transport, pytest.raises(SiteRestriction):
            transport.fetch_page("photo", None)
    assert len(calls) == 1


def test_http_200_html_or_api_errors_not_treated_as_empty_timeline():
    jar = load_cookies_dict({"auth_token": "local-fixture", "ct0": "csrf-fixture"})
    for response in (
        httpx.Response(200, headers={"content-type": "text/html"}, text="<html>login</html>"),
        httpx.Response(200, headers={"content-type": "application/json"}, json={"errors": [{}]}),
    ):
        with _client(lambda request, response=response: response, jar) as client:
            with XTimelineTransport(
                cookies=jar, requests={"photo": _observed()}, client=client
            ) as transport, pytest.raises(XRequestError):
                transport.fetch_page("photo", None)


def test_safe_mode_stops_on_login_html_and_api_errors():
    jar = load_cookies_dict({"auth_token": "local-fixture", "ct0": "csrf-fixture"})
    for response in (
        httpx.Response(200, headers={"content-type": "text/html"}, text="<html>login</html>"),
        httpx.Response(200, headers={"content-type": "application/json"}, json={"errors": [{}]}),
    ):
        with _client(lambda request, response=response: response, jar) as client:
            with XTimelineTransport(
                cookies=jar, requests={"photo": _observed()},
                client=client, stop_on_restriction=True,
            ) as transport, pytest.raises(SiteRestriction):
                transport.fetch_page("photo", None)


def test_observed_request_does_not_expose_authorization_in_repr():
    observed = _observed()
    assert "synthetic-only" not in repr(observed)
    assert "syntheticId" not in repr(observed)


def test_injected_transport_feeds_both_sources_without_claiming_complete_coverage():
    jar = load_cookies_dict({"auth_token": "fixture", "ct0": "fixture-csrf"})

    def handle(request: httpx.Request) -> httpx.Response:
        source = "photo" if request.url.path.endswith("UserPhotoTimeline") else "video"
        payload = {
            "data": {"user_result_by_screen_name": {"result": {
                f"profile_user_{source}_timeline": {"timeline": {"instructions": [{
                    "entries": [{"content": {"cursor_type": "Bottom", "value": "next"}}]
                }]}}
            }}}
        }
        return httpx.Response(
            200, headers={"content-type": "application/json"}, json=payload
        )

    with _client(handle, jar) as client:
        with XTimelineTransport(
            cookies=jar,
            requests={"photo": _observed(), "video": _observed(source="video")},
            client=client,
            rate_limit=RateLimitConfig(enabled=False),
        ) as transport:
            result = TwitsAPI().walk_pages(
                transport.fetch_page, username="demo", owner_user_id="42", max_pages_per_source=1
            )
    assert result.report.pages_fetched == 2
    assert result.report.api_error == ""
    assert result.report.truncated
    assert result.source_stop_reasons == {"photo": "page_budget", "video": "page_budget"}


def test_hard_budget_applies_even_when_pacing_is_disabled():
    jar = load_cookies_dict({"auth_token": "fixture", "ct0": "fixture-csrf"})
    calls = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(
            200, headers={"content-type": "application/json"}, json={"data": {}}
        )

    with _client(handle, jar) as client:
        with XTimelineTransport(
            cookies=jar, requests={"photo": _observed()}, client=client,
            rate_limit=RateLimitConfig(enabled=False),
        ) as transport:
            transport.fetch_page("photo", None)
            transport.fetch_page("photo", "next")
            with pytest.raises(XRequestError, match="budget"):
                transport.fetch_page("photo", "third")
        with pytest.raises(XRequestError, match="closed"):
            transport.fetch_page("photo", None)
    assert len(calls) == 2


@pytest.mark.parametrize("safe", [False, True])
def test_restriction_latches_and_never_tries_next_source(safe: bool):
    jar = load_cookies_dict({"auth_token": "fixture", "ct0": "fixture-csrf"})
    calls = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(429)

    with _client(handle, jar) as client:
        with XTimelineTransport(
            cookies=jar,
            requests={"photo": _observed(), "video": _observed(source="video")},
            client=client, stop_on_restriction=safe,
            rate_limit=RateLimitConfig(enabled=False),
        ) as transport:
            error_type = SiteRestriction if safe else XRequestError
            with pytest.raises(error_type):
                transport.fetch_page("photo", None)
            with pytest.raises(error_type):
                transport.fetch_page("video", None)
    assert len(calls) == 1


def test_transport_paces_sequential_requests_without_real_sleep():
    jar = load_cookies_dict({"auth_token": "fixture", "ct0": "fixture-csrf"})
    now = [10.0]
    waits = []

    def clock() -> float:
        return now[0]

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        now[0] += seconds

    with _client(
        lambda request: httpx.Response(
            200, headers={"content-type": "application/json"}, json={"data": {}}
        ), jar,
    ) as client:
        with XTimelineTransport(
            cookies=jar, requests={"photo": _observed()}, client=client,
            clock=clock, sleep=sleep,
        ) as transport:
            transport.fetch_page("photo", None)
            transport.fetch_page("photo", "next")
    assert waits == [4.0]


@pytest.mark.parametrize("budget", [0, -1, 11, True])
def test_invalid_budget_rejected_without_network(budget):
    jar = load_cookies_dict({"auth_token": "fixture", "ct0": "fixture-csrf"})
    with pytest.raises(ValueError, match="budget"):
        XTimelineTransport(
            cookies=jar, requests={"photo": _observed()}, max_requests=budget
        )
