"""Synthetic payloads only: never commit real profile JSON, cookies or media URLs."""

from __future__ import annotations

from twitstractormf._internal.parsing.timeline import parse_timeline_page
from twitstractormf.api import TwitsAPI

OWNER = "42"


def _post(
    post_id: str,
    media: list[dict],
    *,
    owner: str = OWNER,
    reply: bool = False,
    repost: bool = False,
    quote: bool = False,
) -> dict:
    tweet = {
        "rest_id": post_id,
        "core": {"user_results": {"result": {"rest_id": owner, "core": {"screen_name": "demo"}}}},
        "details": {"created_at_ms": "1704067200000"},
        "media_entities2": media,
    }
    if reply:
        tweet["reply_to_user_results"] = {"result": {"rest_id": "99"}}
    if repost:
        tweet["retweeted_status_result"] = {"result": {}}
    if quote:
        tweet["quoted_status_result"] = {
            "result": {"media_entities2": [_photo("quoted", "quoted.jpg")]}
        }
    return tweet


def _photo(media_id: str, name: str) -> dict:
    return {
        "id_str": media_id,
        "type": "photo",
        "media_url_https": f"https://pbs.twimg.com/media/{name}",
        "original_info": {"width": 1000, "height": 600},
    }


def _video(media_id: str, *, with_variants: bool = True) -> dict:
    info: dict = {"duration_millis": 5000}
    if with_variants:
        info["variants"] = [
            {"content_type": "application/x-mpegURL", "url": "https://video.twimg.com/v.m3u8"},
            {
                "content_type": "video/mp4",
                "url": "https://video.twimg.com/360x240/low.mp4",
                "bitrate": 256000,
            },
            {
                "content_type": "video/mp4",
                "url": "https://video.twimg.com/1280x720/best.mp4",
                "bitrate": 2000000,
            },
        ]
    return {
        "id_str": media_id,
        "type": "video",
        "media_url_https": "https://pbs.twimg.com/ext_tw_video/thumb.jpg",
        "video_info": info,
    }


def _photo_page(*tweets: dict, bottom: str = "next") -> dict:
    return {
        "data": {"user_result_by_screen_name": {"result": {
            "profile_user_photo_timeline": {"timeline": {"instructions": [
                {"__typename": "TimelineAddToModule", "module_items": [
                    {"item": {"itemContent": {"tweet_results": {"result": post}}}}
                    for post in tweets
                ]},
                {"__typename": "TimelineAddEntries", "entries": [
                    {"content": {
                        "__typename": "TimelineTimelineCursor",
                        "cursor_type": "Bottom",
                        "value": bottom,
                    }}
                ]},
            ]}}
        }}}
    }


def test_mixed_carousel_never_uses_video_thumbnail_as_video():
    raw = _photo_page(_post("postA", [_video("m1", with_variants=False), _photo("m2", "a.jpg")]))
    page = parse_timeline_page(raw, username="demo", owner_user_id=OWNER, source="photo")

    assert len(page.posts) == 1
    assert [(media.id, media.index, media.type) for media in page.posts[0].media] == [
        ("postA_2", 2, "image")
    ]
    assert [(item.post_id, item.index, item.reason) for item in page.unresolved] == [
        ("postA", 1, "no_mp4_variant")
    ]
    assert page.posts[0].datetime_iso == "2024-01-01T00:00:00+00:00"


def test_photo_timeline_falls_back_to_legacy_created_at():
    tweet = _post("postPhoto", [_photo("p1", "a.jpg")])
    tweet.pop("details", None)
    tweet.setdefault("legacy", {})["created_at"] = "Mon Jan 01 00:00:00 +0000 2024"
    page = parse_timeline_page(
        _photo_page(tweet), username="demo", owner_user_id=OWNER, source="photo"
    )
    assert page.posts[0].datetime_iso == "2024-01-01T00:00:00+00:00"


def test_photo_timeline_falls_back_to_legacy_created_at_ms():
    tweet = _post("postPhotoMs", [_photo("p1", "a.jpg")])
    tweet.pop("details", None)
    tweet.setdefault("legacy", {})["created_at_ms"] = "1704067200000"
    page = parse_timeline_page(
        _photo_page(tweet), username="demo", owner_user_id=OWNER, source="photo"
    )
    assert page.posts[0].datetime_iso == "2024-01-01T00:00:00+00:00"


def test_photo_timeline_falls_back_to_snowflake_rest_id():
    tweet = _post("1985401280160776417", [_photo("p1", "a.jpg")])
    tweet.pop("details", None)
    tweet["legacy"] = {}
    page = parse_timeline_page(
        _photo_page(tweet), username="demo", owner_user_id=OWNER, source="photo"
    )
    assert page.posts[0].datetime_iso == "2025-11-03T17:38:46.819000+00:00"


def test_visibility_wrapper_tweet_is_unwrapped():
    tweet = _post("wrapped", [_photo("p1", "a.jpg")])
    wrapped = {"__typename": "TweetWithVisibilityResults", "tweet": tweet}
    raw = _photo_page(wrapped)
    page = parse_timeline_page(raw, username="demo", owner_user_id=OWNER, source="photo")
    assert [post.id for post in page.posts] == ["wrapped"]
    assert page.posts[0].datetime_iso == "2024-01-01T00:00:00+00:00"


def test_author_reply_repost_quote_and_duplicate_rules():
    own_quote = _post("quotedA", [_photo("own", "own.jpg")], quote=True)
    raw = _photo_page(
        _post("reply", [_photo("r", "r.jpg")], reply=True),
        _post("foreign", [_photo("f", "f.jpg")], owner="99"),
        _post("repost", [_photo("rt", "rt.jpg")], repost=True),
        own_quote,
        own_quote,
    )
    page = parse_timeline_page(
        raw, username="demo", owner_user_id=OWNER, source="photo", seen_post_ids={"already"}
    )
    assert [post.id for post in page.posts] == ["quotedA"]
    assert [item.file_id for item in page.posts[0].media] == ["own"]
    assert page.excluded == 3


def test_unavailable_video_is_reported_not_downloaded():
    tweet = _post("postA", [_video("v1")])
    tweet["media_entities2"][0]["ext_media_availability"] = {"status": "Unavailable"}
    raw = {
        "data": {"user_result_by_screen_name": {"result": {
            "profile_user_video_timeline": {"timeline": {"instructions": [{
                "entries": [{"content": {"itemContent": {"tweet_results": {"result": tweet}}}}]
            }]}}
        }}}
    }
    page = parse_timeline_page(raw, username="demo", owner_user_id=OWNER, source="video")
    assert len(page.posts) == 1
    assert page.posts[0].media == []
    assert len(page.unresolved) == 1
    assert page.unresolved[0].reason == "media_unavailable"
    assert page.unresolved[0].media_id == "v1"


def test_video_timeline_mp4_variant_and_repeated_cursor():
    raw = {
        "data": {"user_result_by_screen_name": {"result": {
            "profile_user_video_timeline": {"timeline": {"instructions": [{
                "entries": [
                    {"content": {"itemContent": {"tweet_results": {
                        "result": _post("videoA", [_video("v1")])
                    }}}},
                    {"content": {"cursor_type": "Bottom", "value": "same"}},
                ]
            }]}}
        }}}
    }
    page = parse_timeline_page(
        raw, username="demo", owner_user_id=OWNER, source="video", requested_cursor="same"
    )
    media = page.posts[0].media[0]
    assert media.url.endswith("/best.mp4")
    assert media.fallback_urls == ["https://video.twimg.com/360x240/low.mp4"]
    assert page.stop_reason == "cursor_repeated"
    assert page.unresolved == []


def test_cursor_only_page_is_not_claimed_complete():
    page = parse_timeline_page(
        _photo_page(bottom="same"), username="demo", owner_user_id=OWNER,
        source="photo", requested_cursor="same",
    )
    assert page.posts == []
    assert page.stop_reason == "cursor_repeated"
    api = TwitsAPI()
    api.parse_page(
        _photo_page(bottom="same"), username="demo", owner_user_id=OWNER,
        source="photo", requested_cursor="same",
    )
    assert api.last_report.truncated


def test_missing_owner_or_payload_fails_explicitly():
    import pytest

    with pytest.raises(ValueError, match="owner"):
        parse_timeline_page(_photo_page(), username="demo", owner_user_id="", source="photo")
    with pytest.raises(ValueError, match="instructions"):
        parse_timeline_page({}, username="demo", owner_user_id=OWNER, source="photo")
