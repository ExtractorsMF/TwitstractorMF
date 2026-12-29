"""Resolve the owner of an already observed photo timeline without extra requests.

X may omit the profile's ID from a photo timeline response. In that case only
matching embedded author handles with a single consistent numeric ID can
establish the owner; unrelated authors never supply an owner ID.
"""

from __future__ import annotations

import re
from typing import Any

from twitstractormf._internal.parsing.timeline import (
    TimelinePage,
    _tweet_nodes,
    parse_timeline_page,
)


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _author_ids(instructions: list[Any], username: str) -> set[str]:
    ids: set[str] = set()
    for tweet in _tweet_nodes(instructions):
        author = _mapping(
            _mapping(_mapping(tweet.get("core")).get("user_results")).get("result")
        )
        handle = _mapping(author.get("core")).get("screen_name")
        if isinstance(handle, str) and handle.lower() == username.lower():
            author_id = author.get("rest_id")
            if not isinstance(author_id, str) or re.fullmatch(r"[0-9]+", author_id) is None:
                raise ValueError("X photo timeline owner could not be verified")
            ids.add(author_id)
    return ids


def parse_verified_photo_page(payload: dict[str, Any], *, username: str) -> TimelinePage:
    """Return only verified author's photos/posts from one already observed page.

    A page without enough identity evidence is not interpreted as an empty
    profile. This function never makes a network request or persists the payload.
    Its result remains a *partial first page*, not a full profile listing.
    """
    if payload.get("errors"):
        raise ValueError("X photo timeline response contains errors")
    data = _mapping(payload.get("data"))
    user = _mapping(data.get("user_result_by_screen_name"))
    profile = _mapping(user.get("result"))
    timeline = _mapping(_mapping(profile.get("profile_user_photo_timeline")).get("timeline"))
    instructions = timeline.get("instructions")
    if not isinstance(instructions, list):
        raise ValueError("X photo timeline is missing its instructions")
    embedded_ids = _author_ids(instructions, username)
    owner_id = profile.get("rest_id")
    core = _mapping(profile.get("core"))
    handle = core.get("screen_name")
    if owner_id is not None or handle is not None:
        if (
            not isinstance(owner_id, str)
            or re.fullmatch(r"[0-9]+", owner_id) is None
            or not isinstance(handle, str)
            or handle.lower() != username.lower()
            or (embedded_ids and embedded_ids != {owner_id})
        ):
            raise ValueError("X photo timeline owner could not be verified")
    else:
        if len(embedded_ids) != 1:
            raise ValueError("X photo timeline owner could not be verified")
        owner_id = next(iter(embedded_ids))
    return parse_timeline_page(
        payload, username=username, owner_user_id=owner_id, source="photo"
    )
