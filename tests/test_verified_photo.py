"""The owner verifier uses only synthetic pages and never requests X."""

from __future__ import annotations

import base64

import pytest
from test_timeline import _photo, _photo_page, _post, _video

from twitstractormf._internal.parsing.verified_photo import (
    parse_verified_photo_page,
    parse_verified_timeline_page,
    resolve_owner_user_id,
)
from twitstractormf.api import TwitsAPI


def _encoded_user(user_id: str) -> str:
    return base64.b64encode(f"User:{user_id}".encode()).decode()


def test_embedded_author_identity_suffices_without_root_profile_id():
    payload = _photo_page(_post("first", [_photo("one", "first.jpg")]))
    page = parse_verified_photo_page(payload, username="DEMO")
    assert [post.id for post in page.posts] == ["first"]
    assert [media.type for media in page.posts[0].media] == ["image"]


def test_empty_page_requires_verified_root_profile():
    payload = _photo_page()
    with pytest.raises(ValueError, match="owner"):
        parse_verified_photo_page(payload, username="demo")
    result = payload["data"]["user_result_by_screen_name"]["result"]
    result.update(rest_id="42", core={"screen_name": "demo"})
    assert parse_verified_photo_page(payload, username="demo").posts == []


def test_encoded_root_id_verifies_empty_page_and_matches_authors():
    payload = _photo_page()
    result = payload["data"]["user_result_by_screen_name"]["result"]
    result["id"] = _encoded_user("42")
    assert parse_verified_photo_page(payload, username="demo").posts == []
    assert resolve_owner_user_id(payload, username="demo") == "42"

    payload = _photo_page(_post("first", [_photo("one", "first.jpg")]))
    result = payload["data"]["user_result_by_screen_name"]["result"]
    result["id"] = _encoded_user("42")
    assert resolve_owner_user_id(payload, username="DEMO") == "42"
    assert [post.id for post in parse_verified_photo_page(payload, username="demo").posts] == [
        "first"
    ]


def test_encoded_root_id_conflict_or_malformation_fails_closed():
    payload = _photo_page(_post("first", [_photo("one", "first.jpg")]))
    result = payload["data"]["user_result_by_screen_name"]["result"]
    result["id"] = _encoded_user("77")
    with pytest.raises(ValueError, match="owner"):
        parse_verified_photo_page(payload, username="demo")

    payload = _photo_page()
    result = payload["data"]["user_result_by_screen_name"]["result"]
    for bad_id in (
        "not-base64!",
        base64.b64encode(b"User:abc").decode(),
        base64.b64encode(b"Tweet:42").decode(),
        base64.b64encode(b"User:42x").decode(),
        123,
    ):
        result["id"] = bad_id
        with pytest.raises(ValueError, match="owner"):
            parse_verified_photo_page(payload, username="demo")


def test_encoded_root_id_conflicting_with_rest_id_fails_closed():
    payload = _photo_page(_post("first", [_photo("one", "first.jpg")]))
    result = payload["data"]["user_result_by_screen_name"]["result"]
    result.update(id=_encoded_user("42"), rest_id="77", core={"screen_name": "demo"})
    with pytest.raises(ValueError, match="owner"):
        parse_verified_photo_page(payload, username="demo")


def test_video_timeline_with_encoded_root_id_is_verified():
    payload = {
        "data": {"user_result_by_screen_name": {"result": {
            "id": _encoded_user("42"),
            "profile_user_video_timeline": {"timeline": {"instructions": [{
                "entries": [
                    {"content": {"itemContent": {"tweet_results": {
                        "result": _post("videoA", [_video("v1")])
                    }}}},
                    {"content": {"cursor_type": "Bottom", "value": "next"}},
                ]
            }]}},
        }}}
    }
    page = parse_verified_timeline_page(payload, username="demo", source="video")
    assert [post.id for post in page.posts] == ["videoA"]
    assert page.posts[0].media[0].type == "video"
    assert resolve_owner_user_id(payload, username="demo", source="video") == "42"


def test_conflicting_embedded_author_and_root_id_fail_closed():
    payload = _photo_page(_post("first", [_photo("one", "first.jpg")]))
    result = payload["data"]["user_result_by_screen_name"]["result"]
    result.update(rest_id="77", core={"screen_name": "demo"})
    with pytest.raises(ValueError, match="owner"):
        parse_verified_photo_page(payload, username="demo")


@pytest.mark.parametrize("bad_id", ["oops", "", None])
def test_matching_handle_without_numeric_author_id_fails(bad_id):
    payload = _photo_page(_post("first", [_photo("one", "first.jpg")], owner=bad_id))
    with pytest.raises(ValueError, match="owner"):
        parse_verified_photo_page(payload, username="demo")


def test_error_even_with_valid_profile_identity_is_not_empty_listing():
    payload = _photo_page(_post("first", [_photo("one", "first.jpg")]))
    payload["errors"] = [{"message": "synthetic"}]
    with pytest.raises(ValueError, match="errors"):
        parse_verified_photo_page(payload, username="demo")


def test_api_report_never_claims_one_photo_page_is_complete():
    api = TwitsAPI()
    page = api.parse_verified_photo_page(
        _photo_page(_post("first", [_photo("one", "first.jpg")])),
        username="demo",
    )
    assert len(page.posts) == 1
    assert api.last_report.posts == 1
    assert api.last_report.media == 1
    assert api.last_report.pages_fetched == 1
    assert api.last_report.truncated
    assert "video coverage unknown" in api.last_report.stop_reason
    with pytest.raises(ValueError, match="owner"):
        api.parse_verified_photo_page(_photo_page(), username="demo")
    assert api.last_report.posts == 0
    assert api.last_report.truncated
    assert api.last_report.stop_reason == "photo timeline validation failed"
