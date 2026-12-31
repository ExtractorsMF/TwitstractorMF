"""Passive validation of X requests the user's browser *already* made.

This module never opens a page or sends HTTP requests. A future browser adapter
must stop observation and close the page on SiteRestriction. Metadata remains
in memory only; do not log events, save HAR files, or persist returned specs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, NoReturn
from urllib.parse import urlsplit

from twitstractormf._internal.parsing.timeline import TimelineSource, _tweet_nodes
from twitstractormf._internal.scrape.transport import TimelineRequest, XRequestError
from twitstractormf.safety import SiteRestriction

_OPERATIONS: dict[str, TimelineSource] = {
    "UserPhotoTimeline": "photo",
    "UserVideoTimeline": "video",
}


class DiscoveryIncomplete(Exception):
    """The observed browser traffic did not verify both required sources."""


@dataclass(frozen=True)
class ObservedTimelineResponse:
    """A single already completed browser request and its response."""

    url: str = field(repr=False)
    request_headers: dict[str, str] = field(repr=False)
    status: int
    content_type: str
    body: dict[str, Any] | None = field(repr=False)


class PassiveTimelineDiscovery:
    """Accept only validated browser responses for one target profile."""

    def __init__(self, username: str) -> None:
        self.username = username
        self._requests: dict[TimelineSource, TimelineRequest] = {}
        self._blocked = False
        self._closed = False
        self._invalid = False
        self._photo_nodes_observed = False

    @property
    def photo_timeline_empty(self) -> bool:
        """Only a verified photo response with no tweet nodes is considered empty."""
        return "photo" in self._requests and not self._photo_nodes_observed

    def _invalidate(self) -> NoReturn:
        self._invalid = True
        self._requests.clear()
        raise DiscoveryIncomplete("X timeline observation could not be verified")

    def observe(self, event: ObservedTimelineResponse) -> bool:
        """Return True only for a verified timeline response; never issue I/O."""
        if self._closed:
            raise DiscoveryIncomplete("X timeline discovery is closed")
        if self._blocked:
            raise SiteRestriction("X browser session was restricted")
        if self._invalid:
            raise DiscoveryIncomplete("X timeline observation could not be verified")
        try:
            parts = urlsplit(event.url)
            if (
                parts.scheme != "https"
                or parts.hostname not in {"x.com", "api.x.com"}
                or parts.port not in {None, 443}
            ):
                return False
        except ValueError:
            return False
        operation = parts.path.rsplit("/", 1)[-1]
        source = _OPERATIONS.get(operation)
        if source is None:
            return False
        if event.status in {401, 403, 429} or 300 <= event.status < 400:
            self._blocked = True
            self._requests.clear()
            raise SiteRestriction("X browser session was restricted")
        if event.status != 200:
            self._invalidate()
        mime = event.content_type.split(";", 1)[0].strip().lower()
        if mime in {"text/html", "application/xhtml+xml"}:
            self._blocked = True
            self._requests.clear()
            raise SiteRestriction("X browser session was restricted")
        if mime != "application/json" or not isinstance(event.body, dict):
            self._invalidate()
        if event.body.get("errors"):
            self._blocked = True
            self._requests.clear()
            raise SiteRestriction("X browser session was restricted")
        data = event.body.get("data")
        user = data.get("user_result_by_screen_name") if isinstance(data, dict) else None
        result = user.get("result") if isinstance(user, dict) else None
        source_data = (
            result.get(f"profile_user_{source}_timeline")
            if isinstance(result, dict) else None
        )
        timeline = source_data.get("timeline") if isinstance(source_data, dict) else None
        if not isinstance(timeline, dict) or not isinstance(timeline.get("instructions"), list):
            self._invalidate()
        if source == "photo" and _tweet_nodes(timeline["instructions"]):
            self._photo_nodes_observed = True
        try:
            spec = TimelineRequest.from_observed(
                source=source,
                username=self.username,
                url=event.url,
                headers=event.request_headers,
            )
        except XRequestError:
            self._invalidate()
        existing = self._requests.get(source)
        if existing is not None:
            if (
                existing.endpoint != spec.endpoint
                or existing.metadata_key() != spec.metadata_key()
                or existing.headers != spec.headers
            ):
                self._invalidate()
            return True
        self._requests[source] = spec
        return True

    def complete(
        self, *, allow_photo_only: bool = False, allow_video_only: bool = False
    ) -> dict[TimelineSource, TimelineRequest]:
        if self._blocked:
            raise SiteRestriction("X browser session was restricted")
        sources = set(self._requests)
        accepted = [{"photo", "video"}]
        if allow_photo_only:
            accepted.append({"photo"})
        if allow_video_only:
            accepted.append({"video"})
        if self._closed or self._invalid or sources not in accepted:
            raise DiscoveryIncomplete("both X timeline sources must be observed")
        return dict(self._requests)

    def close(self) -> None:
        self._requests.clear()
        self._closed = True
