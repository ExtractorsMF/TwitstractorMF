"""CLI cookie loading/validation for TwitstractorMF."""

from __future__ import annotations

from pathlib import Path

from twitstractormf.auth import SUPPORTED_BROWSERS, load_from_browser


def validate_cookie_source(
    *,
    cookies: Path | None,
    cookies_from_browser: str | None,
) -> str | None:
    """Validate CLI cookie source options and return normalized browser name."""
    if cookies is not None and cookies_from_browser:
        raise ValueError("choose either --cookies or --cookies-from-browser")
    browser = cookies_from_browser.lower() if cookies_from_browser else None
    if browser and browser not in SUPPORTED_BROWSERS:
        raise ValueError(
            "unsupported --cookies-from-browser source; use one of: "
            + ", ".join(sorted(SUPPORTED_BROWSERS))
        )
    if cookies is not None and not cookies.is_file():
        raise ValueError("--cookies must name an existing Netscape cookies file")
    return browser


def load_cli_cookies(*, cookies: Path | None, cookies_from_browser: str | None):
    """Load the selected cookie source; return a CookieJar or a cookies.txt path."""
    if cookies_from_browser is not None:
        return load_from_browser(cookies_from_browser)
    if cookies is not None:
        return cookies
    raise ValueError("X access requires --cookies or --cookies-from-browser")
