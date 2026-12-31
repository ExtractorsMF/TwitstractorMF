"""Pure, fail-closed parsing of the observed X photo and video timelines.

This module consumes already-authorized payloads. It does not discover query IDs,
make network requests, or treat video poster images as downloadable videos.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal
from urllib.parse import urlparse

from twitstractormf._internal.download.urls import is_valid_media_url
from twitstractormf.models import Media, Post

TimelineSource = Literal["photo", "video"]
_IMAGE_EXTENSIONS = {"jpg", "jpeg", "png", "webp", "gif"}


@dataclass(frozen=True)
class UnresolvedMedia:
    post_id: str
    index: int
    media_id: str
    reason: str


@dataclass
class TimelinePage:
    posts: list[Post] = field(default_factory=list)
    unresolved: list[UnresolvedMedia] = field(default_factory=list)
    bottom_cursor: str | None = None
    stop_reason: str = ""
    excluded: int = 0


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _image_extension(url: str) -> str | None:
    parsed = urlparse(url)
    ext = parsed.path.rsplit("/", 1)[-1].rsplit(".", 1)[-1].lower()
    if ext not in _IMAGE_EXTENSIONS:
        from urllib.parse import parse_qs

        ext = parse_qs(parsed.query).get("format", [""])[0].lower()
    return ext if ext in _IMAGE_EXTENSIONS else None


_TWITTER_SNOWFLAKE_EPOCH_MS = 1288834974657


def _parse_epoch_ms(value: Any) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return datetime.fromtimestamp(int(value) / 1000, timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _timestamp(tweet: dict[str, Any]) -> str | None:
    details = _mapping(tweet.get("details"))
    legacy = _mapping(tweet.get("legacy"))
    for millis in (
        details.get("created_at_ms"),
        legacy.get("created_at_ms"),
        tweet.get("created_at_ms"),
    ):
        parsed = _parse_epoch_ms(millis)
        if parsed:
            return parsed
    for raw in (legacy.get("created_at"), details.get("created_at"), tweet.get("created_at")):
        if not isinstance(raw, str) or not raw:
            continue
        try:
            dt = datetime.strptime(raw, "%a %b %d %H:%M:%S %z %Y")
            return dt.astimezone(timezone.utc).isoformat()
        except (TypeError, ValueError):
            pass
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc).isoformat()
        except (TypeError, ValueError):
            continue
    for raw_id in (tweet.get("rest_id"), tweet.get("id")):
        if raw_id is None or isinstance(raw_id, bool):
            continue
        try:
            snowflake = int(raw_id)
        except (TypeError, ValueError):
            continue
        if snowflake <= 0:
            continue
        parsed = _parse_epoch_ms((snowflake >> 22) + _TWITTER_SNOWFLAKE_EPOCH_MS)
        if parsed:
            return parsed
    return None


def _media_for_post(
    tweet: dict[str, Any], post_id: str
) -> tuple[list[Media], list[UnresolvedMedia]]:
    items = tweet.get("media_entities2")
    if not isinstance(items, list):
        return [], []
    media: list[Media] = []
    unresolved: list[UnresolvedMedia] = []
    for index, raw in enumerate(items, start=1):
        entity = _mapping(raw)
        media_id = str(entity.get("id_str") or "")
        if not media_id:
            unresolved.append(UnresolvedMedia(post_id, index, "", "missing_media_id"))
            continue
        stable_id = post_id if len(items) == 1 else f"{post_id}_{index}"
        original = _mapping(entity.get("original_info"))
        width = original.get("width") if isinstance(original.get("width"), int) else None
        height = original.get("height") if isinstance(original.get("height"), int) else None
        kind = entity.get("type")
        if kind == "photo":
            url = entity.get("media_url_https")
            if not isinstance(url, str) or not is_valid_media_url(url):
                unresolved.append(UnresolvedMedia(post_id, index, media_id, "invalid_photo_url"))
                continue
            extension = _image_extension(url)
            if not extension:
                unresolved.append(
                    UnresolvedMedia(post_id, index, media_id, "unknown_photo_extension")
                )
                continue
            media.append(
                Media(
                    id=stable_id, post_id=post_id, index=index, type="image",
                    url=url, ext=extension, width=width, height=height, file_id=media_id,
                )
            )
        elif kind in {"video", "animated_gif"}:
            availability = _mapping(entity.get("ext_media_availability")).get("status")
            if isinstance(availability, str) and availability.lower() != "available":
                unresolved.append(
                    UnresolvedMedia(post_id, index, media_id, "media_unavailable")
                )
                continue
            variants = _mapping(entity.get("video_info")).get("variants")
            candidates: list[tuple[int, str]] = []
            for raw_variant in variants if isinstance(variants, list) else []:
                variant = _mapping(raw_variant)
                url = variant.get("url")
                if (
                    variant.get("content_type") == "video/mp4"
                    and isinstance(url, str)
                    and is_valid_media_url(url, video=True)
                ):
                    bitrate = variant.get("bitrate")
                    candidates.append((bitrate if isinstance(bitrate, int) else -1, url))
            if not candidates:
                unresolved.append(
                    UnresolvedMedia(post_id, index, media_id, "no_mp4_variant")
                )
                continue
            candidates.sort(key=lambda item: item[0], reverse=True)
            best_url = candidates[0][1]
            media.append(
                Media(
                    id=stable_id, post_id=post_id, index=index, type="video", url=best_url,
                    ext="mp4", width=width, height=height, file_id=media_id,
                    fallback_urls=list(
                        dict.fromkeys(url for _, url in candidates[1:] if url != best_url)
                    ),
                )
            )
        else:
            unresolved.append(
                UnresolvedMedia(post_id, index, media_id, "unsupported_media_type")
            )
    return media, unresolved


def _unwrap_tweet_result(result: Any) -> dict[str, Any]:
    mapped = _mapping(result)
    if mapped.get("__typename") == "TweetWithVisibilityResults":
        inner = _mapping(mapped.get("tweet"))
        if inner:
            return inner
    return mapped


def _tweet_nodes(instructions: list[Any]) -> list[dict[str, Any]]:
    nodes: list[dict[str, Any]] = []
    for raw_instruction in instructions:
        instruction = _mapping(raw_instruction)
        for raw_module in instruction.get("module_items") or []:
            item = _mapping(_mapping(raw_module).get("item"))
            content = _mapping(item.get("itemContent"))
            tweet = _unwrap_tweet_result(
                _mapping(_mapping(content.get("tweet_results")).get("result"))
            )
            if tweet:
                nodes.append(tweet)
        for raw_entry in instruction.get("entries") or []:
            entry = _mapping(raw_entry)
            content = _mapping(entry.get("content"))
            tweet = _unwrap_tweet_result(
                _mapping(
                    _mapping(content.get("itemContent")).get("tweet_results")
                ).get("result")
            )
            if tweet:
                nodes.append(tweet)
    return nodes


def parse_timeline_page(
    payload: dict[str, Any],
    *,
    username: str,
    owner_user_id: str,
    source: TimelineSource,
    requested_cursor: str | None = None,
    seen_post_ids: set[str] | None = None,
) -> TimelinePage:
    """Return only original author's non-reply posts, with unresolved media explicit.

    A repeated Bottom cursor stops a walk safely; it is not proof that the whole
    profile was enumerated. The owner ID must come from a verified profile source.
    """
    if not owner_user_id:
        raise ValueError("a verified owner user ID is required")
    if source not in {"photo", "video"}:
        raise ValueError("source must be photo or video")
    data = _mapping(payload.get("data"))
    user = _mapping(data.get("user_result_by_screen_name"))
    result = _mapping(user.get("result"))
    timeline = _mapping(_mapping(result.get(f"profile_user_{source}_timeline")).get("timeline"))
    instructions = timeline.get("instructions")
    if not isinstance(instructions, list):
        # X may serve both views through UserPhotoTimeline.
        other = "photo" if source == "video" else "video"
        timeline = _mapping(
            _mapping(result.get(f"profile_user_{other}_timeline")).get("timeline")
        )
        instructions = timeline.get("instructions")
    if not isinstance(instructions, list):
        raise ValueError("timeline response is missing its instructions")
    page = TimelinePage()
    for raw_instruction in instructions:
        for raw_entry in _mapping(raw_instruction).get("entries") or []:
            content = _mapping(_mapping(raw_entry).get("content"))
            if content.get("cursor_type") == "Bottom" and isinstance(content.get("value"), str):
                page.bottom_cursor = content["value"]
    seen = set(seen_post_ids or ())
    for tweet in _tweet_nodes(instructions):
        post_id = tweet.get("rest_id")
        if not isinstance(post_id, str) or not post_id or post_id in seen:
            continue
        seen.add(post_id)
        author = _mapping(_mapping(tweet.get("core")).get("user_results"))
        author_id = _mapping(author.get("result")).get("rest_id")
        legacy = _mapping(tweet.get("legacy"))
        if (
            author_id != owner_user_id
            or tweet.get("reply_to_results")
            or tweet.get("reply_to_user_results")
            or legacy.get("in_reply_to_status_id_str")
            or tweet.get("retweeted_status_result")
            or legacy.get("retweeted_status_result")
        ):
            page.excluded += 1
            continue
        media, unresolved = _media_for_post(tweet, post_id)
        page.unresolved.extend(unresolved)
        if media or unresolved:
            page.posts.append(
                Post(
                    id=post_id,
                    permalink=f"https://x.com/{username}/status/{post_id}",
                    username=username,
                    datetime_iso=_timestamp(tweet),
                    media=media,
                )
            )
    if requested_cursor and page.bottom_cursor == requested_cursor:
        page.stop_reason = "cursor_repeated"
    elif not page.bottom_cursor:
        page.stop_reason = "cursor_missing"
    else:
        page.stop_reason = "has_more"
    return page
