"""Live post listing: browser discovery -> bounded transport walk.

The browser observes only request metadata for one profile; the transport then
replays only those validated requests with the user's session cookies. All
parsing, merging and coverage accounting stay pure and fail closed.
"""

from __future__ import annotations

import re
from http.cookiejar import CookieJar
from typing import Any

from twitstractormf._internal.parsing.timeline import TimelineSource
from twitstractormf._internal.parsing.verified_photo import resolve_owner_user_id
from twitstractormf._internal.scrape.avatar import discover_profile
from twitstractormf._internal.scrape.timeline_runner import discover_timeline_requests
from twitstractormf._internal.scrape.transport import XTimelineTransport
from twitstractormf._internal.scrape.walker import WalkResult, walk_timelines
from twitstractormf.models import Post, Profile
from twitstractormf.rate_limit import RateLimitConfig

_HANDLE = re.compile(r"[A-Za-z0-9_]{1,15}")


def scrape_posts(
    username: str,
    *,
    cookies: CookieJar,
    limit: int | None = None,
    max_pages_per_source: int = 1,
    timeout: float = 15.0,
    rate_limit: RateLimitConfig | None = None,
    stop_on_restriction: bool = False,
    impersonate: str | None = None,
) -> WalkResult:
    """List verified photo/video posts for one profile with bounded requests."""
    if _HANDLE.fullmatch(username) is None:
        raise ValueError("invalid X profile handle")
    if not isinstance(cookies, CookieJar):
        raise ValueError("an authorized X session is required for timeline discovery")
    if not 1 <= max_pages_per_source <= 5:
        raise ValueError("page budget must be 1–5 and post limit must be positive")
    if limit is not None and (
        isinstance(limit, bool) or not isinstance(limit, int) or limit < 1
    ):
        raise ValueError("page budget must be 1–5 and post limit must be positive")
    requests = discover_timeline_requests(username, cookies)
    budget = min(10, max(2, 2 * max_pages_per_source))
    with XTimelineTransport(
        cookies=cookies,
        requests=requests,
        timeout=timeout,
        impersonate=impersonate,
        stop_on_restriction=stop_on_restriction,
        rate_limit=rate_limit,
        max_requests=budget,
    ) as transport:
        first_photo = transport.fetch_page("photo", None)
        owner_user_id = resolve_owner_user_id(
            first_photo, username=username, source="photo"
        )
        cached_photo: list[dict[str, Any]] = [first_photo]

        def fetch_page(source: TimelineSource, cursor: str | None) -> dict[str, Any]:
            if source == "photo" and cursor is None and cached_photo:
                return cached_photo.pop()
            return transport.fetch_page(source, cursor)

        return walk_timelines(
            fetch_page,
            username=username,
            owner_user_id=owner_user_id,
            max_pages_per_source=max_pages_per_source,
            limit=limit,
        )


def list_posts(
    username: str,
    *,
    limit: int | None = None,
    cookies: CookieJar | None = None,
    max_pages_per_source: int = 1,
    timeout: float = 15.0,
    rate_limit: RateLimitConfig | None = None,
    stop_on_restriction: bool = False,
    impersonate: str | None = None,
) -> list[Post]:
    if cookies is None:
        raise ValueError("an authorized X session is required for timeline discovery")
    return scrape_posts(
        username,
        cookies=cookies,
        limit=limit,
        max_pages_per_source=max_pages_per_source,
        timeout=timeout,
        rate_limit=rate_limit,
        stop_on_restriction=stop_on_restriction,
        impersonate=impersonate,
    ).posts


def fetch_profile(
    username: str,
    *,
    cookies: CookieJar | None = None,
    include_avatar: bool = True,
    include_banner: bool = True,
) -> Profile:
    """Resolve selected profile assets with one authorized browser visit."""
    if _HANDLE.fullmatch(username) is None:
        raise ValueError("invalid X profile handle")
    if not isinstance(cookies, CookieJar):
        raise ValueError("an authorized X session is required for profile discovery")
    if not include_avatar and not include_banner:
        raise ValueError("at least one profile image must be requested")
    avatar, banner = discover_profile(
        username, cookies, avatar=include_avatar, banner=include_banner
    )
    return Profile(
        username=username,
        profile_pic_url=avatar.url if avatar else None,
        profile_pic_media=avatar,
        banner_url=banner.url if banner else None,
        banner_media=banner,
    )
