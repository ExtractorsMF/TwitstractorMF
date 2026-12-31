"""Pure, synthetic reconciliation of timeline media identities."""

from test_timeline import OWNER, _photo, _photo_page, _post, _video

from twitstractormf._internal.parsing.timeline import parse_timeline_page
from twitstractormf._internal.scrape.merge import merge_timeline_pages


def _video_page(*tweets: dict) -> dict:
    return {"data": {"user_result_by_screen_name": {"result": {
        "profile_user_video_timeline": {"timeline": {"instructions": [{
            "entries": [
                {"content": {"itemContent": {"tweet_results": {"result": post}}}}
                for post in tweets
            ]
        }]}}
    }}}}


def _parse(payload: dict, source: str):
    return parse_timeline_page(
        payload, username="demo", owner_user_id=OWNER, source=source  # type: ignore[arg-type]
    )


def test_verified_matching_video_fills_mixed_carousel_without_reordering():
    photo = _parse(
        _photo_page(_post("postA", [_video("v1", with_variants=False), _photo("p1", "a.jpg")])),
        "photo",
    )
    video = _parse(_video_page(_post("postA", [_video("v1")])), "video")
    merged = merge_timeline_pages([photo], [video])

    assert [m.index for m in merged.posts[0].media] == [1, 2]
    assert [m.id for m in merged.posts[0].media] == ["postA_1", "postA_2"]
    assert [m.type for m in merged.posts[0].media] == ["video", "image"]
    assert merged.posts[0].media[0].url.endswith("best.mp4")
    assert merged.unresolved == []
    assert photo.posts[0].media[0].index == 2  # inputs remain unchanged


def test_other_video_does_not_hide_unresolved_mixed_media():
    photo = _parse(
        _photo_page(_post("postA", [_video("v1", with_variants=False), _photo("p1", "a.jpg")])),
        "photo",
    )
    unrelated = _parse(_video_page(_post("postB", [_video("v1")])), "video")
    merged = merge_timeline_pages([photo], [unrelated])
    assert [post.id for post in merged.posts] == ["postA", "postB"]
    assert [(item.post_id, item.reason) for item in merged.unresolved] == [
        ("postA", "no_mp4_variant")
    ]


def test_different_media_id_in_same_post_never_fills_missing_video():
    photo = _parse(_photo_page(_post("postA", [_video("wanted", with_variants=False)])), "photo")
    other_video = _parse(_video_page(_post("postA", [_video("other")])), "video")
    merged = merge_timeline_pages([photo], [other_video])
    assert merged.posts[0].media == []
    assert [(item.media_id, item.reason) for item in merged.unresolved] == [
        ("wanted", "no_mp4_variant")
    ]


def test_duplicate_post_and_media_across_sources_are_idempotent():
    photo = _parse(_photo_page(_post("postA", [_photo("p1", "a.jpg")])), "photo")
    repeated = _parse(_photo_page(_post("postA", [_photo("p1", "a.jpg")])), "photo")
    merged = merge_timeline_pages([photo, repeated], [])
    assert len(merged.posts) == 1
    assert [media.id for media in merged.posts[0].media] == ["postA"]
    assert merged.unresolved == []


def test_later_page_different_media_claiming_same_slot_is_not_misnamed():
    first = _parse(_photo_page(_post("postA", [_photo("p1", "a.jpg")])), "photo")
    later = _parse(_photo_page(_post("postA", [_photo("p2", "b.jpg")])), "photo")
    merged = merge_timeline_pages([first, later], [])

    assert [media.file_id for media in merged.posts[0].media] == ["p1"]
    assert [(item.media_id, item.reason) for item in merged.unresolved] == [
        ("p2", "media_index_conflict")
    ]


def test_duplicate_page_cannot_replace_an_original_media_with_thumbnail():
    original = _parse(_photo_page(_post("postA", [_video("v1")])), "photo")
    duplicate = _parse(_photo_page(_post("postA", [_video("v1")])), "photo")
    merged = merge_timeline_pages([original, duplicate], [])
    assert len(merged.posts[0].media) == 1
    assert merged.posts[0].media[0].type == "video"
    assert merged.posts[0].media[0].url.endswith("best.mp4")
