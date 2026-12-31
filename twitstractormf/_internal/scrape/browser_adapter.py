"""Observe an existing synchronous browser page; never open or navigate it.

Only a future owner of the page may decide when to navigate or close it.
After observing a restriction, the owner MUST stop its navigation and close
the page. The adapter itself neither sends HTTP requests nor owns the page.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol
from urllib.parse import urlsplit

from twitstractormf._internal.parsing.timeline import TimelineSource
from twitstractormf._internal.scrape.discovery import (
    DiscoveryIncomplete,
    ObservedTimelineResponse,
    PassiveTimelineDiscovery,
)
from twitstractormf._internal.scrape.transport import TimelineRequest
from twitstractormf.safety import SiteRestriction

_OPERATIONS = frozenset({"UserPhotoTimeline", "UserVideoTimeline"})
_HEADERS = (
    "authorization",
    "accept",
    "user-agent",
    "x-twitter-active-user",
    "x-twitter-auth-type",
)
_MAX_BYTES = 8 * 1024 * 1024


class BrowserRequest(Protocol):
    def header_value(self, name: str) -> str | None: ...


class BrowserResponse(Protocol):
    @property
    def url(self) -> str: ...

    @property
    def status(self) -> int: ...

    @property
    def headers(self) -> dict[str, str]: ...

    @property
    def request(self) -> BrowserRequest: ...

    def json(self) -> Any: ...


class BrowserPage(Protocol):
    def on(self, event: str, callback: Callable[[BrowserResponse], None]) -> Any: ...

    def remove_listener(
        self, event: str, callback: Callable[[BrowserResponse], None]
    ) -> Any: ...


def _x_path(url: str) -> str | None:
    try:
        parts = urlsplit(url)
        if (
            parts.scheme == "https"
            and parts.hostname in {"x.com", "api.x.com"}
            and parts.port in {None, 443}
        ):
            return parts.path
    except ValueError:
        pass
    return None


def _account_restricted(path: str, status: int) -> bool:
    if path.rstrip("/") in {"/login", "/i/flow/login", "/account/access"}:
        return True
    if status == 429:
        return True
    return (
        (status in {401, 403} or 300 <= status < 400)
        and (path.startswith("/i/api/") or path.startswith("/graphql/"))
    )


class PassivePageObserver:
    """Subscribe to responses only; the caller supplies a page already open."""

    def __init__(self, page: BrowserPage, username: str) -> None:
        self._page = page
        self._discovery = PassiveTimelineDiscovery(username)
        self._attached = False
        self._invalid = False
        self._restricted = False
        self._finished = False

    def attach(self) -> None:
        if self._attached or self._invalid or self._restricted or self._finished:
            raise DiscoveryIncomplete("X page observer cannot be attached")
        self._page.on("response", self._on_response)
        self._attached = True

    def detach(self) -> None:
        if self._attached:
            self._attached = False
            try:
                self._page.remove_listener("response", self._on_response)
            except Exception:
                # A page closed by its owner may already have removed listeners.
                # The _attached guard still prevents any later processing.
                pass

    @property
    def photo_timeline_empty(self) -> bool:
        return self._discovery.photo_timeline_empty

    def _on_response(self, response: BrowserResponse) -> None:
        try:
            if not self._attached or self._finished:
                return
            url = response.url
            path = _x_path(url)
            if path is None:
                return
            if _account_restricted(path, response.status):
                self._restricted = True
                self.detach()
                return
            if path.rsplit("/", 1)[-1] not in _OPERATIONS:
                return
            mime = response.headers.get("content-type", "")
            body: dict[str, Any] | None = None
            headers: dict[str, str] = {}
            if (
                response.status == 200
                and mime.split(";", 1)[0].strip().lower() == "application/json"
            ):
                try:
                    length = response.headers.get("content-length", "")
                    if not length.isdecimal() or int(length) <= _MAX_BYTES:
                        decoded = response.json()
                        body = decoded if isinstance(decoded, dict) else None
                    # Never read Cookie or CSRF from the browser's request.
                    headers = {
                        key: value for key in _HEADERS
                        if (value := response.request.header_value(key)) is not None
                    }
                except Exception:
                    # Browser errors may contain signed URLs or profile data.
                    body = None
            self._discovery.observe(
                ObservedTimelineResponse(
                    url=url,
                    request_headers=headers,
                    status=response.status,
                    content_type=mime,
                    body=body,
                )
            )
        except SiteRestriction:
            self._restricted = True
            self.detach()
        except DiscoveryIncomplete:
            self._invalid = True
            self.detach()
        except Exception:
            # Never expose raw browser exceptions: some include request URLs.
            self._invalid = True
            self.detach()

    def complete(
        self, *, allow_photo_only: bool = False, allow_video_only: bool = False
    ) -> dict[TimelineSource, TimelineRequest]:
        """The owner calls this only after ending its normal navigation."""
        if self._finished:
            raise DiscoveryIncomplete("X page observation has already ended")
        try:
            if self._restricted:
                raise SiteRestriction("X browser session was restricted")
            if self._invalid:
                raise DiscoveryIncomplete("X page observation could not be verified")
            return self._discovery.complete(
                allow_photo_only=allow_photo_only, allow_video_only=allow_video_only
            )
        finally:
            self._finished = True
            self.detach()

    def close(self) -> None:
        self._finished = True
        self.detach()
        self._discovery.close()

    def __enter__(self) -> PassivePageObserver:
        self.attach()
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()
