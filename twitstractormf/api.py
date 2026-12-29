"""Public API facade; the parser is usable offline while live listing is pending."""

from __future__ import annotations

from typing import Any

from twitstractormf._internal.parsing.timeline import (
    TimelinePage,
    TimelineSource,
    parse_timeline_page,
)
from twitstractormf._internal.parsing.verified_photo import (
    parse_verified_photo_page as parse_verified_photo_payload,
)
from twitstractormf._internal.scrape.listing import fetch_profile, list_posts
from twitstractormf._internal.scrape.report import ScrapeReport
from twitstractormf._internal.scrape.walker import FetchPage, WalkResult, walk_timelines
from twitstractormf.models import Post, Profile


class TwitsAPI:
    def __init__(self, *, stop_on_restriction: bool = False) -> None:
        self.stop_on_restriction = stop_on_restriction
        self.last_report = ScrapeReport()

    def parse_page(
        self,
        payload: dict[str, Any],
        *,
        username: str,
        owner_user_id: str,
        source: TimelineSource,
        requested_cursor: str | None = None,
        seen_post_ids: set[str] | None = None,
    ) -> TimelinePage:
        page = parse_timeline_page(
            payload,
            username=username,
            owner_user_id=owner_user_id,
            source=source,
            requested_cursor=requested_cursor,
            seen_post_ids=seen_post_ids,
        )
        self.last_report.pages_fetched += 1
        self.last_report.posts += len(page.posts)
        self.last_report.media += sum(len(post.media) for post in page.posts)
        self.last_report.excluded += page.excluded
        self.last_report.unresolved += len(page.unresolved)
        if page.unresolved or page.stop_reason == "cursor_repeated":
            self.last_report.truncated = True
            self.last_report.stop_reason = (
                "unresolved media" if page.unresolved else page.stop_reason
            )
        return page

    def parse_verified_photo_page(
        self, payload: dict[str, Any], *, username: str
    ) -> TimelinePage:
        """Parse one already observed photo page with verified owner identity.

        This is not a live listing. Its report always indicates partial coverage
        because no video timeline or pagination was observed by this call.
        """
        self.last_report = ScrapeReport(
            truncated=True, stop_reason="photo timeline validation failed"
        )
        page = parse_verified_photo_payload(payload, username=username)
        self.last_report = ScrapeReport(
            posts=len(page.posts),
            media=sum(len(post.media) for post in page.posts),
            pages_fetched=1,
            excluded=page.excluded,
            unresolved=len(page.unresolved),
            truncated=True,
            stop_reason="first photo timeline page only; video coverage unknown",
        )
        return page

    def walk_pages(
        self,
        fetch_page: FetchPage,
        *,
        username: str,
        owner_user_id: str,
        max_pages_per_source: int = 1,
        limit: int | None = None,
    ) -> WalkResult:
        """Run the bounded offline/test walker with a caller-supplied source."""
        result = walk_timelines(
            fetch_page,
            username=username,
            owner_user_id=owner_user_id,
            max_pages_per_source=max_pages_per_source,
            limit=limit,
        )
        self.last_report = result.report
        return result

    def get_profile(self, username: str) -> Profile:
        return fetch_profile(username)

    def get_posts(self, username: str, *, limit: int | None = None) -> list[Post]:
        return list_posts(username, limit=limit)

    def close(self) -> None:
        """No transport is allocated by the offline facade."""
