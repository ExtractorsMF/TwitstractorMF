"""Passive discovery tests use synthetic events; no browser or X requests."""

from __future__ import annotations

import json
from urllib.parse import urlencode

import httpx
import pytest

from twitstractormf._internal.scrape.discovery import (
    DiscoveryIncomplete,
    ObservedTimelineResponse,
    PassiveTimelineDiscovery,
)
from twitstractormf._internal.scrape.transport import XTimelineTransport
from twitstractormf.api import TwitsAPI
from twitstractormf.auth import load_cookies_dict
from twitstractormf.rate_limit import RateLimitConfig
from twitstractormf.safety import SiteRestriction


def _event(
    source: str,
    *,
    status: int = 200,
    host: str = "x.com",
    username: str = "demo",
    query_id: str = "synthetic",
    body: dict | None = None,
    content_type: str = "application/json",
    cursor: str | None = None,
) -> ObservedTimelineResponse:
    operation = "UserPhotoTimeline" if source == "photo" else "UserVideoTimeline"
    variables: dict[str, str] = {"screenName": username}
    if cursor is not None:
        variables["cursor"] = cursor
    url = (
        f"https://{host}/i/api/graphql/{query_id}/{operation}?"
        + urlencode({
            "variables": json.dumps(variables),
            "features": json.dumps({"synthetic": True}),
        })
    )
    if body is None:
        body = {
            "data": {"user_result_by_screen_name": {"result": {
                f"profile_user_{source}_timeline": {
                    "timeline": {"instructions": []}
                }
            }}}
        }
    return ObservedTimelineResponse(
        url=url,
        request_headers={
            "Authorization": "Bearer synthetic-secret",
            "Cookie": "auth_token=never-keep-this-header",
            "X-CSRF-Token": "synthetic-csrf",
        },
        status=status,
        content_type=content_type,
        body=body,
    )


def test_two_valid_sources_required_and_no_sensitive_fields_in_repr():
    discovery = PassiveTimelineDiscovery("demo")
    photo = _event("photo")
    assert "synthetic-secret" not in repr(photo)
    assert "never-keep-this-header" not in repr(photo)
    assert discovery.observe(photo)
    assert discovery.photo_timeline_empty
    with pytest.raises(DiscoveryIncomplete, match="video timeline source missing"):
        discovery.complete()
    assert set(discovery.complete(allow_photo_only=True)) == {"photo"}
    assert discovery.observe(_event("video"))
    specs = discovery.complete()
    assert set(specs) == {"photo", "video"}
    assert all("cookie" not in spec.headers for spec in specs.values())
    assert all("x-csrf-token" not in spec.headers for spec in specs.values())
    discovery.close()
    with pytest.raises(DiscoveryIncomplete):
        discovery.complete()


def test_no_sources_observed_reports_actionable_error():
    discovery = PassiveTimelineDiscovery("demo")
    with pytest.raises(
        DiscoveryIncomplete, match="no X timeline GraphQL responses were observed"
    ):
        discovery.complete()
    discovery = PassiveTimelineDiscovery("demo")
    with pytest.raises(
        DiscoveryIncomplete, match="no X timeline GraphQL responses were observed"
    ):
        discovery.complete(allow_photo_only=True)


def test_api_x_com_graphql_endpoint_is_discovered():
    discovery = PassiveTimelineDiscovery("demo")
    for source in ("photo", "video"):
        operation = "UserPhotoTimeline" if source == "photo" else "UserVideoTimeline"
        url = (
            f"https://api.x.com/graphql/syntheticId/{operation}?"
            + urlencode({"variables": json.dumps({"screenName": "demo"})})
        )
        event = ObservedTimelineResponse(
            url=url,
            request_headers={"Authorization": "Bearer synthetic-secret"},
            status=200,
            content_type="application/json",
            body={
                "data": {"user_result_by_screen_name": {"result": {
                    f"profile_user_{source}_timeline": {
                        "timeline": {"instructions": []}
                    }
                }}}
            },
        )
        assert discovery.observe(event)
    specs = discovery.complete()
    assert specs["photo"].endpoint == (
        "https://api.x.com/graphql/syntheticId/UserPhotoTimeline"
    )
    assert specs["video"].endpoint == (
        "https://api.x.com/graphql/syntheticId/UserVideoTimeline"
    )


def test_unknown_host_or_wrong_user_cannot_be_discovered():
    discovery = PassiveTimelineDiscovery("demo")
    assert not discovery.observe(_event("photo", host="x.com.attacker.invalid"))
    with pytest.raises(DiscoveryIncomplete, match="could not be verified"):
        discovery.observe(_event("photo", username="another"))
    with pytest.raises(DiscoveryIncomplete):
        discovery.complete()


def test_wrong_response_schema_does_not_claim_photo_source():
    discovery = PassiveTimelineDiscovery("demo")
    with pytest.raises(DiscoveryIncomplete):
        discovery.observe(_event("photo", body={"data": {}}))
    another = PassiveTimelineDiscovery("demo")
    with pytest.raises(DiscoveryIncomplete):
        another.observe(
            _event("photo", body={"data": {"user_result_by_screen_name": {"result": {
                "profile_user_photo_timeline": {"timeline": {"instructions": None}}
            }}}})
        )
    with pytest.raises(DiscoveryIncomplete):
        discovery.complete()


@pytest.mark.parametrize(
    ("status", "mime", "body"),
    [
        (401, "application/json", None),
        (403, "application/json", None),
        (429, "application/json", None),
        (302, "application/json", None),
        (200, "text/html", None),
        (200, "application/json", {"errors": [{"message": "fixture"}]}),
    ],
)
def test_restriction_aborts_and_discards_all_metadata(status, mime, body):
    discovery = PassiveTimelineDiscovery("demo")
    discovery.observe(_event("photo"))
    with pytest.raises(SiteRestriction):
        discovery.observe(_event("video", status=status, content_type=mime, body=body))
    with pytest.raises(SiteRestriction):
        discovery.complete()
    with pytest.raises(SiteRestriction):
        discovery.complete(allow_photo_only=True)
    with pytest.raises(SiteRestriction):
        discovery.observe(_event("photo"))


def test_conflicting_query_ids_fail_without_reusing_older_spec():
    discovery = PassiveTimelineDiscovery("demo")
    discovery.observe(_event("photo"))
    with pytest.raises(DiscoveryIncomplete, match="could not be verified"):
        discovery.observe(_event("photo", query_id="different"))
    with pytest.raises(DiscoveryIncomplete):
        discovery.complete()


def test_repeated_cursor_request_does_not_create_a_second_source():
    discovery = PassiveTimelineDiscovery("demo")
    assert discovery.observe(_event("photo"))
    assert discovery.observe(_event("photo"))
    with pytest.raises(DiscoveryIncomplete):
        discovery.complete()


def test_observed_source_with_different_paging_cursor_is_still_same_operation():
    discovery = PassiveTimelineDiscovery("demo")
    assert discovery.observe(_event("photo", cursor="first-cursor"))
    assert discovery.observe(_event("photo", cursor="second-cursor"))
    assert discovery.observe(_event("video"))
    specs = discovery.complete()
    assert set(specs) == {"photo", "video"}
    assert json.loads(specs["photo"].params["variables"])["cursor"] == "first-cursor"


@pytest.mark.parametrize("source", ["photo", "video"])
def test_first_populated_response_replaces_empty_initial_request(source):
    discovery = PassiveTimelineDiscovery("demo")
    discovery.observe(_event(source, cursor="empty-cursor"))
    if source == "photo":
        assert discovery.photo_timeline_empty
    populated = {
        "data": {"user_result_by_screen_name": {"result": {
            f"profile_user_{source}_timeline": {"timeline": {"instructions": [{
                "module_items": [{
                    "item": {"itemContent": {"tweet_results": {"result": {
                        "rest_id": "123"
                    }}}}
                }]
            }]}}
        }}}
    }
    discovery.observe(_event(source, cursor="populated-cursor", body=populated))
    discovery.observe(_event(source, cursor="later-cursor", body=populated))
    request = discovery.complete(
        allow_photo_only=source == "photo", allow_video_only=source == "video"
    )[source]
    assert json.loads(request.params["variables"])["cursor"] == "populated-cursor"
    if source == "photo":
        assert not discovery.photo_timeline_empty


def test_validated_observations_feed_two_request_offline_walk():
    discovery = PassiveTimelineDiscovery("demo")
    assert discovery.observe(_event("photo"))
    assert discovery.observe(_event("video"))
    specs = discovery.complete()
    discovery.close()
    calls = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        source = "photo" if request.url.path.endswith("UserPhotoTimeline") else "video"
        return httpx.Response(
            200, headers={"content-type": "application/json"}, json=_event(source).body
        )

    cookies = load_cookies_dict({"auth_token": "fixture", "ct0": "fixture-csrf"})
    with httpx.Client(cookies=cookies, transport=httpx.MockTransport(respond)) as client:
        with XTimelineTransport(
            cookies=cookies, requests=specs, client=client,
            rate_limit=RateLimitConfig(enabled=False),
        ) as transport:
            walk = TwitsAPI().walk_pages(
                transport.fetch_page, username="demo", owner_user_id="42"
            )
    assert len(calls) == 2
    assert walk.report.pages_fetched == 2
    assert walk.report.truncated
