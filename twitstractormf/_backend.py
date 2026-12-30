"""HTTP backends: httpx by default, optional curl_cffi TLS impersonation.

``--impersonate <target>`` swaps the API/download clients for a curl_cffi
Session that imitates a real browser TLS/HTTP2 fingerprint. Everything else is
written against the small stream surface both libraries share, so the default
httpx path is unchanged.
"""

from __future__ import annotations

import socket
from typing import TYPE_CHECKING, Any, cast

import httpx

if TYPE_CHECKING:  # pragma: no cover
    from curl_cffi.requests.session import HttpMethod
else:
    HttpMethod = str

_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})


def _curl_exc() -> Any:
    """curl_cffi's exception module, or None when the extra is not installed."""
    try:
        from curl_cffi.requests import exceptions as curl_exceptions
    except ImportError:
        return None
    return curl_exceptions


def is_retryable_status(status: int) -> bool:
    """Responses worth retrying after a transient failure (5xx only here)."""
    return 500 <= status < 600


def is_transient_error(exc: BaseException) -> bool:
    """True for flaky-network failures from either backend.

    curl_cffi's RequestException subclasses OSError, so it must be classified
    before the generic OSError branch.
    """
    curl = _curl_exc()
    if curl is not None:
        if isinstance(exc, curl.HTTPError):
            status = getattr(getattr(exc, "response", None), "status_code", None)
            return status is not None and is_retryable_status(int(status))
        if isinstance(exc, (curl.Timeout, curl.ConnectionError)):
            return True
        if isinstance(exc, curl.RequestException):
            return False

    if isinstance(exc, httpx.HTTPStatusError):
        return is_retryable_status(exc.response.status_code)
    if isinstance(exc, httpx.TransportError):
        return True
    if isinstance(exc, httpx.HTTPError):
        return False
    if isinstance(exc, OSError):
        return exc.errno in (-3, socket.EAI_AGAIN)
    return False


def known_impersonate_targets() -> set[str]:
    """Every target curl_cffi understands, or an empty set without the extra."""
    try:
        from typing import get_args

        from curl_cffi.requests.impersonate import BrowserTypeLiteral
    except ImportError:
        return set()
    targets = {str(item) for item in get_args(BrowserTypeLiteral)}
    try:
        from curl_cffi.requests.impersonate import REAL_TARGET_MAP
    except ImportError:
        REAL_TARGET_MAP = {}
    if hasattr(REAL_TARGET_MAP, "keys"):
        targets.update(str(item) for item in REAL_TARGET_MAP.keys())
    return targets


def validate_impersonate_target(target: str) -> None:
    """Validate before any browser/network work so bad flags fail early."""
    if target in known_impersonate_targets():
        return
    raise ValueError(
        f"unknown --impersonate target {target!r}; install the antibot extra "
        "and choose a supported curl_cffi target"
    )


class _CurlStreamResponse:
    """Present a curl_cffi streamed response through the httpx surface."""

    __slots__ = ("_resp",)

    def __init__(self, resp: Any) -> None:
        self._resp = resp

    @property
    def status_code(self) -> int:
        return int(self._resp.status_code)

    @property
    def headers(self) -> Any:
        return self._resp.headers

    @property
    def is_redirect(self) -> bool:
        return self.status_code in _REDIRECT_STATUSES

    def raise_for_status(self) -> None:
        self._resp.raise_for_status()

    def iter_bytes(self, chunk_size: int | None = None) -> Any:
        # curl_cffi names this iter_content and decides its own chunk size.
        return self._resp.iter_content()


class CurlClient:
    """Small httpx-shaped wrapper around a curl_cffi Session."""

    def __init__(
        self,
        *,
        impersonate: str,
        cookies: Any = None,
        headers: dict[str, str] | None = None,
        connect_timeout: float = 15.0,
        total_timeout: float = 600.0,
        http2: bool = True,
    ) -> None:
        try:
            from curl_cffi import requests as curl_requests
        except ImportError as exc:  # pragma: no cover - depends on env
            raise ImportError(
                "--impersonate requires curl_cffi. "
                "Install it with: pip install 'twitstractormf[antibot]'"
            ) from exc

        self.impersonate = impersonate
        targets = known_impersonate_targets()
        if impersonate not in targets:
            examples = ", ".join(sorted(targets)[:6])
            raise ValueError(
                f"unknown impersonation target: {impersonate!r}. "
                f"Valid targets include: {examples} (and versioned forms like "
                "'chrome131' or 'safari18_0')"
            )

        kwargs: dict[str, Any] = {
            "timeout": (connect_timeout, total_timeout),
            "trust_env": False,
        }
        if http2:
            from curl_cffi.const import CurlHttpVersion

            kwargs["http_version"] = CurlHttpVersion.V2_0
        self._session = curl_requests.Session(impersonate=impersonate, **kwargs)

        # curl_cffi converts a CookieJar on assignment and keeps cookie domains.
        if cookies is not None:
            self._session.cookies = cookies
        if headers:
            self._session.headers.update(headers)

    def request(self, method: str, url: str, **kwargs: Any) -> Any:
        kwargs.setdefault("allow_redirects", True)
        return self._session.request(cast("HttpMethod", method), url, **kwargs)

    def stream(
        self,
        method: str,
        url: str,
        *,
        follow_redirects: bool | None = None,
        **kwargs: Any,
    ) -> Any:
        from contextlib import contextmanager

        if follow_redirects is not None:
            kwargs["allow_redirects"] = follow_redirects
        else:
            kwargs.setdefault("allow_redirects", False)
        verb = cast("HttpMethod", method)

        @contextmanager
        def _ctx() -> Any:
            with self._session.stream(verb, url, **kwargs) as resp:
                yield _CurlStreamResponse(resp)

        return _ctx()

    def close(self) -> None:
        self._session.close()

    def __enter__(self) -> CurlClient:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()


HttpClient = httpx.Client | CurlClient


def build_client(
    *,
    impersonate: str | None,
    cookies: Any = None,
    headers: dict[str, str] | None = None,
    timeout: float = 15.0,
    total_timeout: float = 600.0,
    follow_redirects: bool = False,
) -> HttpClient:
    """Build the selected backend for X API or CDN requests."""
    if impersonate is not None:
        return CurlClient(
            impersonate=impersonate,
            cookies=cookies,
            headers=headers,
            connect_timeout=timeout,
            total_timeout=total_timeout,
        )
    return httpx.Client(
        cookies=cookies,
        headers=headers,
        timeout=timeout,
        trust_env=False,
        follow_redirects=follow_redirects,
    )


# ─── Playwright ──────────────────────────────────────────────────────────────


def chromium_launch_args() -> list[str]:
    """Args for ``chromium.launch``.

    ``--no-sandbox`` is required in many CI/container environments but reduces
    isolation. Disable with ``TWITSTRACTOR_USE_SANDBOX=1`` when supported.
    """
    import os

    args = ["--disable-blink-features=AutomationControlled"]
    if os.environ.get("TWITSTRACTOR_USE_SANDBOX") != "1":
        args.insert(0, "--no-sandbox")
    return args


def chromium_user_agent(browser_version: str) -> str:
    """Use the major version of the launched browser, not a stale fixed one."""
    import re

    match = re.fullmatch(r"([1-9][0-9]{1,2})(?:\.[0-9]+)*", browser_version)
    if match is None:
        raise ValueError("Chromium browser version could not be verified")
    major = match.group(1)
    return (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        f"(KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36"
    )


def chromium_executable_path() -> str | None:
    """Optional system browser path (Brave/Chrome/Chromium) for Playwright.

    Prefers explicit env vars, then common system executables so the user's
    installed browser can be reused without downloading a Playwright bundle.
    """
    import os
    import shutil

    for env in (
        "PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH",
        "CHROMIUM_PATH",
        "BRAVE_PATH",
    ):
        value = os.environ.get(env)
        if value:
            return value
    for name in (
        "brave-browser",
        "brave-browser-stable",
        "brave-origin",
        "brave-origin-beta",
        "brave-origin-nightly",
        "brave",
        "google-chrome-stable",
        "google-chrome",
        "chromium-browser",
        "chromium",
        "microsoft-edge",
    ):
        found = shutil.which(name)
        if found:
            return found
    return None


def to_playwright_cookies(jar: Any) -> list[dict[str, Any]]:
    """Convert a CookieJar to Playwright's ``BrowserContext.add_cookies`` shape.

    The leading dot on the domain is preserved so cookies are sent to subdomains
    (e.g. ``.x.com`` applies to ``x.com`` and its subdomains as expected).
    """
    out: list[dict[str, Any]] = []
    for cookie in jar or ():
        try:
            domain = getattr(cookie, "domain", "") or ""
            if not domain:
                continue
            entry: dict[str, Any] = {
                "name": cookie.name,
                "value": cookie.value,
                "domain": domain,
                "path": getattr(cookie, "path", "/") or "/",
                "secure": bool(getattr(cookie, "secure", True)),
            }
            expires = getattr(cookie, "expires", None)
            if expires is not None:
                entry["expires"] = expires
            if bool(getattr(cookie, "has_nonstandard_attr", lambda _n: False)("HttpOnly")):
                entry["httpOnly"] = True
            out.append(entry)
        except Exception:
            continue
    return out
