"""Public API facade; the parser is usable offline while live listing is pending."""

from __future__ import annotations

from http.cookiejar import CookieJar
from typing import Any

from twitstractormf._backend import validate_impersonate_target
from twitstractormf._internal.parsing.timeline import (
    TimelinePage,
    TimelineSource,
    parse_timeline_page,
)
from twitstractormf._internal.parsing.verified_photo import (
    parse_verified_photo_page as parse_verified_photo_payload,
)
from twitstractormf._internal.parsing.verified_photo import (
    parse_verified_timeline_page,
    resolve_owner_user_id,
)
from twitstractormf._internal.scrape.listing import fetch_profile, scrape_posts
from twitstractormf._internal.scrape.report import ScrapeReport
from twitstractormf._internal.scrape.walker import FetchPage, WalkResult, walk_timelines
from twitstractormf.models import Post, Profile
from twitstractormf.rate_limit import RateLimitConfig, RequestPacer


class TwitsAPI:
    def __init__(
        self,
        *,
        stop_on_restriction: bool = False,
        cookies: CookieJar | None = None,
        timeout: float = 15.0,
        rate_limit: RateLimitConfig | None = None,
        pacer: RequestPacer | None = None,
        max_pages_per_source: int = 5,
        impersonate: str | None = None,
        verbose: bool = False,
    ) -> None:
        if impersonate is not None:
            validate_impersonate_target(impersonate)
        self.stop_on_restriction = stop_on_restriction
        self.cookies = cookies
        self.timeout = timeout
        self.rate_limit = rate_limit
        self.pacer = pacer
        self.max_pages_per_source = max_pages_per_source
        self.impersonate = impersonate
        self.verbose = verbose
        self.last_report = ScrapeReport()
        self.last_owner_user_id: str | None = None
        self._last_owner_username: str | None = None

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

    def parse_verified_video_page(
        self, payload: dict[str, Any], *, username: str
    ) -> TimelinePage:
        """Parse one already observed video page with verified owner identity."""
        self.last_report = ScrapeReport(
            truncated=True, stop_reason="video timeline validation failed"
        )
        page = parse_verified_timeline_page(payload, username=username, source="video")
        self.last_report = ScrapeReport(
            posts=len(page.posts),
            media=sum(len(post.media) for post in page.posts),
            pages_fetched=1,
            excluded=page.excluded,
            unresolved=len(page.unresolved),
            truncated=True,
            stop_reason="first video timeline page only; pagination unknown",
        )
        return page

    def resolve_owner_user_id(
        self, payload: dict[str, Any], *, username: str, source: TimelineSource = "photo"
    ) -> str:
        """Return the verified numeric profile ID from one observed page."""
        return resolve_owner_user_id(payload, username=username, source=source)

    def walk_pages(
        self,
        fetch_page: FetchPage,
        *,
        username: str,
        owner_user_id: str,
        max_pages_per_source: int = 5,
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

    def get_profile(
        self,
        username: str,
        *,
        include_avatar: bool = True,
        include_banner: bool = True,
    ) -> Profile:
        if not isinstance(self.cookies, CookieJar):
            raise ValueError(
                "an authorized X session is required for profile discovery"
            )
        if self.pacer is not None:
            self.pacer.wait()
        profile = fetch_profile(
            username,
            cookies=self.cookies,
            include_avatar=include_avatar,
            include_banner=include_banner,
            pacer=self.pacer,
            stop_on_restriction=self.stop_on_restriction,
        )
        if self.pacer is not None:
            self.pacer.note_external_activity()
        self.last_report = ScrapeReport(
            profile_pic=profile.profile_pic_media is not None,
            banner=profile.banner_media is not None,
        )
        if (
            self.last_owner_user_id
            and self._last_owner_username == username.lower()
            and profile.username.lower() == username.lower()
        ):
            return profile.model_copy(update={"user_id": self.last_owner_user_id})
        return profile

    def get_posts(
        self, username: str, *, limit: int | None = None,
        source: TimelineSource | None = None,
    ) -> list[Post]:
        # Never carry a previously verified numeric ID into a new profile,
        # including when discovery of the new profile fails.
        self.last_owner_user_id = None
        self._last_owner_username = None
        if not isinstance(self.cookies, CookieJar):
            raise ValueError(
                "an authorized X session is required for timeline discovery"
            )
        if source not in {None, "photo", "video"}:
            raise ValueError("invalid X timeline source")
        if self.pacer is not None:
            self.pacer.wait()
        result = scrape_posts(
            username,
            cookies=self.cookies,
            limit=limit,
            max_pages_per_source=self.max_pages_per_source,
            timeout=self.timeout,
            rate_limit=self.rate_limit,
            stop_on_restriction=self.stop_on_restriction,
            impersonate=self.impersonate,
            pacer=self.pacer,
            source=source,
            verbose=self.verbose,
        )
        if self.pacer is not None:
            self.pacer.note_external_activity()
        self.last_report = result.report
        self.last_owner_user_id = result.owner_user_id or None
        if self.last_owner_user_id:
            self._last_owner_username = username.lower()
        return result.posts

    def close(self) -> None:
        """No transport is allocated by the offline facade."""
