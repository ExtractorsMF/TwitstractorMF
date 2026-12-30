"""Bounded timeline walk with an injected source; no X transport is embedded here."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from twitstractormf._internal.parsing.timeline import (
    TimelinePage,
    TimelineSource,
    UnresolvedMedia,
    parse_timeline_page,
)
from twitstractormf._internal.scrape.merge import merge_timeline_pages
from twitstractormf._internal.scrape.report import ScrapeReport
from twitstractormf.models import Post

FetchPage = Callable[[TimelineSource, str | None], dict[str, Any]]


@dataclass
class WalkResult:
    posts: list[Post]
    unresolved: list[UnresolvedMedia]
    report: ScrapeReport
    source_stop_reasons: dict[str, str]
    owner_user_id: str = ""


def walk_timelines(
    fetch_page: FetchPage,
    *,
    username: str,
    owner_user_id: str,
    max_pages_per_source: int = 5,
    limit: int | None = None,
    sources: tuple[TimelineSource, ...] = ("photo", "video"),
) -> WalkResult:
    """Consume at most ``max_pages_per_source`` pages from each source.

    The caller is responsible for authorized requests and pacing. SiteRestriction
    subclasses BaseException and intentionally escapes without retry or fallback.
    A repeated/missing cursor is a safe stop, not proof of complete coverage.
    """
    if not 1 <= max_pages_per_source <= 5 or (limit is not None and limit < 1):
        raise ValueError("page budget must be 1–5 and post limit must be positive")
    if not owner_user_id:
        raise ValueError("a verified owner user ID is required")
    if not sources or len(set(sources)) != len(sources) or any(
        source not in {"photo", "video"} for source in sources
    ):
        raise ValueError("invalid X timeline sources")

    report = ScrapeReport()
    pages: dict[TimelineSource, list[TimelinePage]] = {"photo": [], "video": []}
    stops: dict[str, str] = {}
    halted = False

    for source in sources:
        if halted:
            stops[source] = "not_attempted_after_error"
            continue
        cursor: str | None = None
        for _ in range(max_pages_per_source):
            try:
                payload = fetch_page(source, cursor)
                page = parse_timeline_page(
                    payload,
                    username=username,
                    owner_user_id=owner_user_id,
                    source=source,
                    requested_cursor=cursor,
                )
            except Exception as exc:
                # Never log the exception message: HTTP errors can contain
                # signed URLs, tokens or request headers.
                report.api_error = type(exc).__name__
                stops[source] = "request_or_schema_error"
                halted = True
                break
            pages[source].append(page)
            report.pages_fetched += 1
            report.excluded += page.excluded
            if isinstance(payload.get("errors"), list) and payload["errors"]:
                stops[source] = "api_reported_errors"
                halted = True
                break
            if page.stop_reason != "has_more":
                stops[source] = page.stop_reason
                break
            cursor = page.bottom_cursor
        else:
            stops[source] = "page_budget"
    for source in ("photo", "video"):
        if source not in sources:
            stops[source] = "not_requested"

    merged = merge_timeline_pages(pages["photo"], pages["video"])
    report.posts = len(merged.posts)
    report.media = sum(len(post.media) for post in merged.posts)
    report.unresolved = len(merged.unresolved)
    if limit is not None and len(merged.posts) > limit:
        merged.posts = merged.posts[:limit]
        allowed = {post.id for post in merged.posts}
        merged.unresolved = [item for item in merged.unresolved if item.post_id in allowed]
        report.posts = len(merged.posts)
        report.media = sum(len(post.media) for post in merged.posts)
        report.unresolved = len(merged.unresolved)
        stops["combined"] = "post_limit"

    # None of the observed cursor patterns proves the profile was exhausted.
    # Until a verified terminal signal exists, never report complete coverage.
    report.truncated = True
    if halted:
        report.stop_reason = "request_or_schema_error"
    elif merged.unresolved:
        report.stop_reason = "unresolved media"
    elif len(sources) == 1:
        report.stop_reason = "one media source not requested; timeline coverage not verified"
    else:
        report.stop_reason = "timeline coverage not verified"
    return WalkResult(
        merged.posts, merged.unresolved, report, stops, owner_user_id=owner_user_id
    )
