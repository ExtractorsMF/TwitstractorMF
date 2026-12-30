"""Offline walks use synthetic payloads; no real X session or HTTP requests."""

from __future__ import annotations

import pytest
from test_timeline import OWNER, _photo, _photo_page, _post, _video

from twitstractormf._internal.scrape.walker import walk_timelines
from twitstractormf.api import TwitsAPI
from twitstractormf.safety import SiteRestriction


def _video_page(*tweets: dict, bottom: str = "next") -> dict:
    return {"data": {"user_result_by_screen_name": {"result": {
        "profile_user_video_timeline": {"timeline": {"instructions": [{
            "entries": [
                *[
                    {"content": {"itemContent": {"tweet_results": {"result": post}}}}
                    for post in tweets
                ],
                {"content": {"cursor_type": "Bottom", "value": bottom}},
            ]
        }]}}
    }}}}


def test_bounded_walk_reconciles_video_and_counts_once():
    calls: list[tuple[str, str | None]] = []

    def fetch(source: str, cursor: str | None) -> dict:
        calls.append((source, cursor))
        if source == "photo":
            return _photo_page(
                _post("postA", [_video("v1", with_variants=False), _photo("p1", "a.jpg")]),
                bottom="photo-next",
            )
        return _video_page(_post("postA", [_video("v1")]), bottom="video-next")

    api = TwitsAPI()
    result = api.walk_pages(fetch, username="demo", owner_user_id=OWNER, max_pages_per_source=1)
    assert calls == [("photo", None), ("video", None)]
    assert [media.type for media in result.posts[0].media] == ["video", "image"]
    assert result.unresolved == []
    assert result.report.posts == 1
    assert result.report.media == 2
    assert result.report.pages_fetched == 2
    assert result.report.truncated
    assert result.source_stop_reasons == {"photo": "page_budget", "video": "page_budget"}
    assert api.last_report is result.report


def test_repeated_cursor_stops_without_more_requests():
    calls: list[tuple[str, str | None]] = []

    def fetch(source: str, cursor: str | None) -> dict:
        calls.append((source, cursor))
        if source == "video":
            return _video_page(bottom="end")
        return _photo_page(bottom="end")

    result = walk_timelines(
        fetch, username="demo", owner_user_id=OWNER, max_pages_per_source=5
    )
    assert calls == [("photo", None), ("photo", "end"), ("video", None), ("video", "end")]
    assert result.source_stop_reasons == {
        "photo": "cursor_repeated", "video": "cursor_repeated"
    }
    assert result.report.truncated


def test_later_page_can_add_media_to_an_existing_post():
    def fetch(source: str, cursor: str | None) -> dict:
        if source == "video":
            return _video_page(bottom="end")
        if cursor is None:
            return _photo_page(_post("postA", [_photo("one", "one.jpg")]), bottom="next")
        return _photo_page(
            _post("postA", [_photo("one", "one.jpg"), _photo("two", "two.jpg")]),
            bottom="end",
        )

    result = walk_timelines(
        fetch, username="demo", owner_user_id=OWNER, max_pages_per_source=2,
    )
    assert len(result.posts) == 1
    assert [media.file_id for media in result.posts[0].media] == ["one", "two"]
    assert [media.id for media in result.posts[0].media] == ["postA_1", "postA_2"]
    assert result.report.media == 2


def test_later_page_can_resolve_unavailable_variant_for_same_media():
    def fetch(source: str, cursor: str | None) -> dict:
        if source == "video":
            return _video_page(bottom="end")
        if cursor is None:
            return _photo_page(
                _post("postA", [_video("v1", with_variants=False)]), bottom="next"
            )
        return _photo_page(_post("postA", [_video("v1")]), bottom="end")

    result = walk_timelines(
        fetch, username="demo", owner_user_id=OWNER, max_pages_per_source=2,
    )
    assert [media.file_id for media in result.posts[0].media] == ["v1"]
    assert result.unresolved == []


def test_partial_results_survive_ordinary_failure_without_leaking_message():
    calls: list[tuple[str, str | None]] = []

    def fetch(source: str, cursor: str | None) -> dict:
        calls.append((source, cursor))
        if source == "photo" and cursor:
            raise RuntimeError("do-not-log-a-signed-url")
        if source == "photo":
            return _photo_page(_post("postA", [_photo("p1", "a.jpg")]), bottom="next")
        return _video_page(bottom="next")

    result = walk_timelines(
        fetch, username="demo", owner_user_id=OWNER, max_pages_per_source=2
    )
    assert [post.id for post in result.posts] == ["postA"]
    assert result.report.api_error == "RuntimeError"
    assert result.report.stop_reason == "request_or_schema_error"
    assert "do-not-log" not in result.report.api_error
    assert result.source_stop_reasons["photo"] == "request_or_schema_error"
    assert result.source_stop_reasons["video"] == "not_attempted_after_error"
    assert calls == [("photo", None), ("photo", "next")]


def test_site_restriction_aborts_entire_walk_without_fallback():
    calls: list[str] = []

    def fetch(source: str, cursor: str | None) -> dict:
        calls.append(source)
        raise SiteRestriction("HTTP 429")

    with pytest.raises(SiteRestriction):
        walk_timelines(fetch, username="demo", owner_user_id=OWNER)
    assert calls == ["photo"]


def test_post_limit_does_not_count_unreturned_media():
    def fetch(source: str, cursor: str | None) -> dict:
        if source == "photo":
            return _photo_page(
                _post("postA", [_photo("p1", "a.jpg")]),
                _post("postB", [_video("v2", with_variants=False)]),
            )
        return _video_page()

    result = walk_timelines(fetch, username="demo", owner_user_id=OWNER, limit=1)
    assert [post.id for post in result.posts] == ["postA"]
    assert result.report.media == 1
    assert result.report.unresolved == 0
    assert result.source_stop_reasons["combined"] == "post_limit"


def test_page_budget_has_small_hard_cap():
    with pytest.raises(ValueError, match="page budget"):
        walk_timelines(
            lambda source, cursor: {},
            username="demo", owner_user_id=OWNER, max_pages_per_source=6,
        )
