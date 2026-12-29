"""Local Netscape cookie loading; never log values or place cookies in fixtures."""

from __future__ import annotations

import time
from http.cookiejar import Cookie, CookieJar
from pathlib import Path

from twitstractormf._internal.cookies.librewolf import BrowserCookieError, load_librewolf

_ALLOWED_DOMAINS = ("x.com", "twitter.com")
SUPPORTED_BROWSERS = frozenset(
    {"librewolf", "brave", "chrome", "chromium", "edge", "firefox", "opera", "vivaldi"}
)


def load_netscape_cookies(path: str | Path) -> CookieJar:
    source = Path(path).expanduser()
    jar = CookieJar()
    for line in source.read_text(encoding="utf-8").splitlines():
        if not line or (line.startswith("#") and not line.startswith("#HttpOnly_")):
            continue
        fields = line.split("\t")
        if len(fields) != 7:
            continue
        domain, _include_subdomains, cookie_path, secure, raw_expiry, name, value = fields
        http_only = domain.startswith("#HttpOnly_")
        domain = domain.removeprefix("#HttpOnly_")
        host = domain.lstrip(".").lower()
        if not any(host == allowed or host.endswith("." + allowed) for allowed in _ALLOWED_DOMAINS):
            continue
        try:
            expiry = int(raw_expiry)
        except ValueError:
            continue
        # Some browser exports use milliseconds rather than Netscape's seconds.
        if expiry > 100_000_000_000:
            expiry //= 1000
        if expiry > 0 and expiry <= time.time():
            continue
        if not name or not value:
            continue
        jar.set_cookie(
            Cookie(
                version=0, name=name, value=value, port=None, port_specified=False,
                domain=domain, domain_specified=True, domain_initial_dot=domain.startswith("."),
                path=cookie_path or "/", path_specified=True, secure=secure.upper() == "TRUE",
                expires=expiry if expiry > 0 else None, discard=expiry <= 0,
                comment=None, comment_url=None,
                rest={"HttpOnly": "true"} if http_only else {},
                rfc2109=False,
            )
        )
    return jar


def load_cookies_dict(values: dict[str, str]) -> CookieJar:
    """Scope caller-provided X cookies to x.com, never the twimg.com CDN."""
    jar = CookieJar()
    for name, value in values.items():
        if not name or not value:
            continue
        jar.set_cookie(
            Cookie(
                version=0, name=name, value=value, port=None, port_specified=False,
                domain=".x.com", domain_specified=True, domain_initial_dot=True,
                path="/", path_specified=True, secure=True, expires=None, discard=False,
                comment=None, comment_url=None, rest={}, rfc2109=False,
            )
        )
    return jar


def load_from_browser(browser: str) -> CookieJar:
    """Load only X cookies; never write/export or log live session material."""
    browser = browser.lower()
    if browser == "librewolf":
        imported = load_librewolf()
    else:
        if browser not in SUPPORTED_BROWSERS:
            raise BrowserCookieError("unsupported browser for --cookies-from-browser")
        try:
            import browser_cookie3
        except ImportError as exc:
            raise BrowserCookieError(
                "browser-cookie3 is required; install twitstractormf[browser]"
            ) from exc
        try:
            imported = getattr(browser_cookie3, browser)(domain_name="x.com")
        except Exception as exc:
            raise BrowserCookieError(
                "browser cookies could not be read; use --cookies with a Netscape export"
            ) from exc

    filtered = CookieJar()
    for cookie in imported:
        host = cookie.domain.lstrip(".").lower()
        if host == "x.com" or host.endswith(".x.com"):
            filtered.set_cookie(cookie)
        elif host == "twitter.com" or host.endswith(".twitter.com"):
            filtered.set_cookie(cookie)
    if not any(cookie.name == "auth_token" for cookie in filtered):
        raise BrowserCookieError(
            "no signed-in X session found in that browser; use --cookies with a Netscape export"
        )
    return filtered
