"""Resolve the owner of an already observed timeline without extra requests.

X may omit the profile's numeric ID from a timeline response. Current responses
embed it in a base64 ``User:<numeric>`` identifier; older ones include
``rest_id``/``core``. When no root identity is present, only matching embedded
author handles with a single consistent numeric ID can establish the owner;
unrelated authors never supply an owner ID.
"""

from __future__ import annotations

import base64
import binascii
import re
from typing import Any

from twitstractormf._internal.parsing.timeline import (
    TimelinePage,
    TimelineSource,
    _tweet_nodes,
    parse_timeline_page,
)

_NUMERIC_ID = re.compile(r"[0-9]+")
_ENCODED_USER_ID = re.compile(r"User:([0-9]+)")


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _invalid_owner() -> ValueError:
    return ValueError("X timeline owner could not be verified")


def _decode_encoded_user_id(value: Any) -> str | None:
    """Decode X's base64 ``User:<id>`` result identifier, failing closed."""
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise _invalid_owner()
    try:
        decoded = base64.b64decode(value.encode("ascii"), validate=True).decode("ascii")
    except (UnicodeEncodeError, UnicodeDecodeError, binascii.Error, ValueError) as exc:
        raise _invalid_owner() from exc
    match = _ENCODED_USER_ID.fullmatch(decoded)
    if match is None:
        raise _invalid_owner()
    return match.group(1)


def _author_ids(instructions: list[Any], username: str) -> set[str]:
    ids: set[str] = set()
    for tweet in _tweet_nodes(instructions):
        author = _mapping(
            _mapping(_mapping(tweet.get("core")).get("user_results")).get("result")
        )
        handle = _mapping(author.get("core")).get("screen_name")
        if isinstance(handle, str) and handle.lower() == username.lower():
            author_id = author.get("rest_id")
            if not isinstance(author_id, str) or _NUMERIC_ID.fullmatch(author_id) is None:
                raise _invalid_owner()
            ids.add(author_id)
    return ids


def _resolve_owner_id(
    profile: dict[str, Any], embedded_ids: set[str], username: str
) -> str:
    candidates: set[str] = set()
    encoded_id = _decode_encoded_user_id(profile.get("id"))
    if encoded_id is not None:
        candidates.add(encoded_id)
    rest_id = profile.get("rest_id")
    if rest_id is not None:
        if not isinstance(rest_id, str) or _NUMERIC_ID.fullmatch(rest_id) is None:
            raise _invalid_owner()
        candidates.add(rest_id)
    if len(candidates) > 1:
        raise _invalid_owner()
    core = _mapping(profile.get("core"))
    handle = core.get("screen_name")
    if handle is not None and (
        not isinstance(handle, str) or handle.lower() != username.lower()
    ):
        raise _invalid_owner()
    # A root identity field was present but not usable: never fall back to
    # embedded authors when the response carried contradictory root metadata.
    has_root_metadata = (
        profile.get("id") is not None or rest_id is not None or handle is not None
    )
    if has_root_metadata and not candidates:
        raise _invalid_owner()
    if candidates:
        owner_id = next(iter(candidates))
        if embedded_ids and embedded_ids != {owner_id}:
            raise _invalid_owner()
        return owner_id
    if len(embedded_ids) != 1:
        raise _invalid_owner()
    return next(iter(embedded_ids))


def resolve_owner_user_id(
    payload: dict[str, Any], *, username: str, source: TimelineSource = "photo"
) -> str:
    """Return the verified numeric profile ID from one already observed page."""
    if source not in {"photo", "video"}:
        raise ValueError("source must be photo or video")
    if payload.get("errors"):
        raise ValueError("X timeline response contains errors")
    data = _mapping(payload.get("data"))
    user = _mapping(data.get("user_result_by_screen_name"))
    profile = _mapping(user.get("result"))
    timeline = _mapping(
        _mapping(profile.get(f"profile_user_{source}_timeline")).get("timeline")
    )
    instructions = timeline.get("instructions")
    if not isinstance(instructions, list):
        # X may serve both views through UserPhotoTimeline.
        other = "photo" if source == "video" else "video"
        timeline = _mapping(
            _mapping(profile.get(f"profile_user_{other}_timeline")).get("timeline")
        )
        instructions = timeline.get("instructions")
    if not isinstance(instructions, list):
        raise ValueError("X timeline is missing its instructions")
    return _resolve_owner_id(profile, _author_ids(instructions, username), username)


def parse_verified_timeline_page(
    payload: dict[str, Any],
    *,
    username: str,
    source: TimelineSource = "photo",
) -> TimelinePage:
    """Return only the verified author's posts from one already observed page.

    A page without enough identity evidence is not interpreted as an empty
    profile. This function never makes a network request or persists the payload.
    Its result remains a *partial first page*, not a full profile listing.
    """
    owner_id = resolve_owner_user_id(payload, username=username, source=source)
    return parse_timeline_page(
        payload, username=username, owner_user_id=owner_id, source=source
    )


def parse_verified_photo_page(payload: dict[str, Any], *, username: str) -> TimelinePage:
    """Backward-compatible photo-only entry point."""
    return parse_verified_timeline_page(payload, username=username, source="photo")
