"""Restricted X GraphQL requests using session-observed, in-memory metadata.

The IDs, feature flags and bearer token are never committed or guessed. A
separate (not yet implemented) discovery step must obtain them from the signed-in
web client. This module only sends validated requests to the same X origin.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from http.cookiejar import CookieJar
from threading import RLock
from typing import Any
from urllib.parse import parse_qsl, urlsplit, urlunsplit

import httpx

from twitstractormf._backend import CurlClient, build_client
from twitstractormf._internal.parsing.timeline import TimelineSource
from twitstractormf.rate_limit import RateLimitConfig, RequestPacer
from twitstractormf.safety import SiteRestriction

_PATH_X = re.compile(
    r"/i/api/graphql/[A-Za-z0-9_-]+/(UserPhotoTimeline|UserVideoTimeline)\Z"
)
_PATH_API = re.compile(
    r"/graphql/[A-Za-z0-9_-]+/(UserPhotoTimeline|UserVideoTimeline)\Z"
)
_QUERY_KEYS = frozenset({"variables", "features", "fieldToggles"})
_HEADER_KEYS = frozenset(
    {"authorization", "accept", "user-agent", "x-twitter-active-user", "x-twitter-auth-type"}
)
_MAX_JSON_BYTES = 8 * 1024 * 1024


class XRequestError(Exception):
    """Non-restriction X transport error; messages never include request data."""


def _check_origin(url: str, source: TimelineSource) -> tuple[str, dict[str, str]]:
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise XRequestError("invalid X timeline endpoint") from exc
    name = "UserPhotoTimeline" if source == "photo" else "UserVideoTimeline"
    host = (parts.hostname or "").lower()
    valid_path = (
        host == "x.com" and _PATH_X.fullmatch(parts.path)
    ) or (
        host == "api.x.com" and _PATH_API.fullmatch(parts.path)
    )
    if (
        parts.scheme != "https"
        or not valid_path
        or port not in {None, 443}
        or parts.username
        or parts.password
        or parts.fragment
        or not parts.path.endswith("/" + name)
    ):
        raise XRequestError("invalid X timeline endpoint")
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    if not _QUERY_KEYS.issuperset(query) or "variables" not in query:
        raise XRequestError("unexpected X timeline query parameters")
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", "")), query


@dataclass(frozen=True)
class TimelineRequest:
    """One observed request for this profile; private fields must not be logged."""

    source: TimelineSource
    username: str
    endpoint: str = field(repr=False)
    params: dict[str, str] = field(repr=False)
    headers: dict[str, str] = field(repr=False)

    @classmethod
    def from_observed(
        cls,
        *, source: TimelineSource, username: str,
        url: str, headers: dict[str, str],
    ) -> TimelineRequest:
        if source not in {"photo", "video"}:
            raise XRequestError("unknown X timeline source")
        endpoint, params = _check_origin(url, source)
        try:
            variables = json.loads(params["variables"])
        except (ValueError, TypeError) as exc:
            raise XRequestError("invalid X timeline variables") from exc
        if not isinstance(variables, dict):
            raise XRequestError("invalid X timeline variables")
        # X currently sends screenName; older observed clients used screen_name.
        # Reject two contradictory values rather than selecting one silently.
        handles = [
            variables[key] for key in ("screenName", "screen_name") if key in variables
        ]
        if (
            not handles
            or any(not isinstance(value, str) or value.lower() != username.lower()
                   for value in handles)
        ):
            raise XRequestError("X timeline request belongs to a different profile")
        for key in ("features", "fieldToggles"):
            if key in params:
                try:
                    parsed = json.loads(params[key])
                except ValueError as exc:
                    raise XRequestError("invalid X timeline metadata") from exc
                if not isinstance(parsed, dict):
                    raise XRequestError("invalid X timeline metadata")
        selected = {
            key.lower(): value for key, value in headers.items()
            if key.lower() in _HEADER_KEYS
        }
        bearer = selected.get("authorization", "")
        if not bearer.startswith("Bearer ") or "\r" in bearer or "\n" in bearer:
            raise XRequestError("X timeline authorization metadata is unavailable")
        if any("\r" in value or "\n" in value for value in selected.values()):
            raise XRequestError("invalid X timeline headers")
        return cls(source, username, endpoint, params, selected)

    def metadata_key(self) -> dict[str, str]:
        """Query parameters without a cursor, for source identity comparison."""
        variables = json.loads(self.params["variables"])
        variables.pop("cursor", None)
        return {
            **self.params,
            "variables": json.dumps(variables, separators=(",", ":")),
        }

    def query(self, cursor: str | None) -> dict[str, str]:
        variables = json.loads(self.params["variables"])
        if cursor is None:
            # X's photo timeline can require the initial opaque cursor that the
            # web client sent on its first page; dropping it yields an empty
            # terminated timeline. Preserve the observed variables unchanged.
            return {
                **self.params,
                "variables": json.dumps(variables, separators=(",", ":")),
            }
        if not isinstance(cursor, str) or not cursor or len(cursor) > 4096:
            raise XRequestError("invalid X timeline cursor")
        variables["cursor"] = cursor
        return {**self.params, "variables": json.dumps(variables, separators=(",", ":"))}


class XTimelineTransport:
    """One authenticated X session; client ownership is explicit."""

    def __init__(
        self,
        *,
        cookies: CookieJar,
        requests: dict[TimelineSource, TimelineRequest],
        client: httpx.Client | CurlClient | None = None,
        impersonate: str | None = None,
        timeout: float = 15.0,
        stop_on_restriction: bool = False,
        rate_limit: RateLimitConfig | None = None,
        pacer: RequestPacer | None = None,
        max_requests: int = 2,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if type(max_requests) is not int or not 1 <= max_requests <= 10:
            raise ValueError("X timeline request budget must be between 1 and 10")
        names = {
            cookie.name for cookie in cookies
            if cookie.domain.lstrip(".") == "x.com"
            and cookie.value and not cookie.is_expired()
        }
        if not {"auth_token", "ct0"}.issubset(names):
            raise XRequestError("signed-in X cookies are unavailable")
        for source, request in requests.items():
            if source == request.source:
                continue
            # X may serve video/media views through the UserPhotoTimeline
            # endpoint; allow a photo-observed spec to be reused as video.
            if {source, request.source} <= {"photo", "video"}:
                continue
            raise XRequestError("X timeline request metadata does not match its source")
        if len({request.username.lower() for request in requests.values()}) > 1:
            raise XRequestError("X timeline requests belong to different profiles")
        csrf = next(
            (
                cookie.value for cookie in cookies
                if cookie.name == "ct0" and cookie.domain.lstrip(".") == "x.com"
                and cookie.value and not cookie.is_expired()
            ),
            None,
        )
        if csrf is None:
            raise XRequestError("X CSRF cookie is unavailable")
        self._csrf = csrf
        self.requests = requests
        self.stop_on_restriction = stop_on_restriction
        self._owned = client is None
        self._client = client if client is not None else build_client(
            impersonate=impersonate,
            cookies=cookies,
            timeout=timeout,
            total_timeout=max(120.0, timeout * 4),
        )
        self._pacer = pacer or RequestPacer(
            rate_limit or RateLimitConfig(), clock=clock, sleep=sleep
        )
        self._max_requests = max_requests
        self._used = 0
        self._restricted = False
        self._closed = False
        self._lock = RLock()

    def _restriction(self) -> None:
        self._restricted = True
        if self.stop_on_restriction:
            raise SiteRestriction("X timeline access was restricted")
        raise XRequestError("X timeline access was restricted")

    def fetch_page(self, source: TimelineSource, cursor: str | None) -> dict[str, Any]:
        # Hold the lock through the request: no overlapping calls on one account,
        # even if a future caller invokes this from multiple threads.
        with self._lock:
            if self._closed:
                raise XRequestError("X timeline transport is closed")
            if self._restricted:
                self._restriction()
            if self._used >= self._max_requests:
                raise XRequestError("X timeline request budget exhausted")
            self._used += 1
            return self._fetch_page(source, cursor)

    def _fetch_page(self, source: TimelineSource, cursor: str | None) -> dict[str, Any]:
        request = self.requests.get(source)
        if request is None:
            raise XRequestError("X timeline request metadata is unavailable")
        headers = {**request.headers, "x-csrf-token": self._csrf}
        self._pacer.wait()
        try:
            # Always suppress client-level redirect-following for auth requests.
            with self._client.stream(
                "GET", request.endpoint, params=request.query(cursor),
                headers=headers, follow_redirects=False,
            ) as response:
                if response.status_code in {401, 403, 429} or response.is_redirect:
                    self._restriction()
                if response.status_code != 200:
                    raise XRequestError("X timeline request failed")
                mime = response.headers.get("content-type", "").split(";")[0].strip()
                if mime != "application/json":
                    # X may serve a login/challenge page with status 200.
                    if mime in {"text/html", "application/xhtml+xml"}:
                        self._restriction()
                    raise XRequestError("X timeline response is not JSON")
                chunks = bytearray()
                for chunk in response.iter_bytes():
                    chunks.extend(chunk)
                    if len(chunks) > _MAX_JSON_BYTES:
                        raise XRequestError("X timeline response is too large")
        except (httpx.HTTPError, OSError) as exc:
            raise XRequestError("X timeline network request failed") from exc
        try:
            payload = json.loads(chunks)
        except ValueError as exc:
            raise XRequestError("invalid X timeline JSON") from exc
        if not isinstance(payload, dict):
            raise XRequestError("invalid X timeline JSON")
        if payload.get("errors"):
            self._restriction()
        if "data" not in payload:
            raise XRequestError("X timeline response reported an error")
        return payload

    def close(self) -> None:
        with self._lock:
            self._closed = True
            if self._owned:
                self._client.close()

    def __enter__(self) -> XTimelineTransport:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()
