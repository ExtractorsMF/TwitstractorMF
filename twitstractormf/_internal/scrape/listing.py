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
from twitstractormf.rate_limit import RateLimitConfig, RequestPacer

_HANDLE = re.compile(r"[A-Za-z0-9_]{1,15}")


def scrape_posts(
    username: str,
    *,
    cookies: CookieJar,
    limit: int | None = None,
    max_pages_per_source: int = 1,
    timeout: float = 15.0,
    rate_limit: RateLimitConfig | None = None,
    pacer: RequestPacer | None = None,
    source: TimelineSource | None = None,
    stop_on_restriction: bool = False,
    impersonate: str | None = None,
    verbose: bool = False,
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
    if source not in {None, "photo", "video"}:
        raise ValueError("invalid X timeline source")
    requests = (
        discover_timeline_requests(username, cookies, verbose=verbose)
        if source is None
        else discover_timeline_requests(username, cookies, source=source, verbose=verbose)
    )
    if pacer is not None:
        pacer.note_external_activity()
    budget = min(10, max(2, (1 if source is not None else 2) * max_pages_per_source))
    with XTimelineTransport(
        cookies=cookies,
        requests=requests,
        timeout=timeout,
        impersonate=impersonate,
        stop_on_restriction=stop_on_restriction,
        rate_limit=rate_limit,
        max_requests=budget,
        pacer=pacer,
    ) as transport:
        primary: TimelineSource = source or "photo"
        first_page = transport.fetch_page(primary, None)
        owner_user_id = resolve_owner_user_id(
            first_page, username=username, source=primary
        )
        cached_page: list[dict[str, Any]] = [first_page]

        def fetch_page(source: TimelineSource, cursor: str | None) -> dict[str, Any]:
            if source == primary and cursor is None and cached_page:
                return cached_page.pop()
            return transport.fetch_page(source, cursor)

        return walk_timelines(
            fetch_page,
            username=username,
            owner_user_id=owner_user_id,
            max_pages_per_source=max_pages_per_source,
            limit=limit,
            sources=(primary,) if source is not None else ("photo", "video"),
        )


def list_posts(
    username: str,
    *,
    limit: int | None = None,
    cookies: CookieJar | None = None,
    max_pages_per_source: int = 5,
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
    stop_on_restriction: bool = False,
    pacer: RequestPacer | None = None,
) -> Profile:
    """Resolve selected profile assets with one authorized browser visit."""
    if _HANDLE.fullmatch(username) is None:
        raise ValueError("invalid X profile handle")
    if not isinstance(cookies, CookieJar):
        raise ValueError("an authorized X session is required for profile discovery")
    if not include_avatar and not include_banner:
        raise ValueError("at least one profile image must be requested")
    kwargs: dict[str, Any] = {}
    if pacer is not None:
        kwargs["pacer"] = pacer
    if stop_on_restriction:
        kwargs["stop_on_restriction"] = True
    avatar, banner = discover_profile(
        username, cookies, avatar=include_avatar, banner=include_banner, **kwargs
    )
    return Profile(
        username=username,
        profile_pic_url=avatar.url if avatar else None,
        profile_pic_media=avatar,
        banner_url=banner.url if banner else None,
        banner_media=banner,
    )
