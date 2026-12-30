"""Bounded, opt-in browser discovery of X photo and video timeline requests.

This runner owns one explicit navigation to a profile's media tab, presses the
Photos/Videos filter through the normal UI and observes the responses already
made by the signed-in web client. It never replays GraphQL itself, scrolls,
persists browser state or captures request headers/cookies to disk.
"""

from __future__ import annotations

import re
from http.cookiejar import CookieJar
from typing import Any, cast
from urllib.parse import parse_qsl, urlsplit

from twitstractormf._backend import chromium_executable_path, chromium_launch_args
from twitstractormf._internal.parsing.timeline import TimelineSource
from twitstractormf._internal.scrape.avatar import _browser_cookies
from twitstractormf._internal.scrape.browser_adapter import (
    PassivePageObserver,
    _account_restricted,
    _x_path,
)
from twitstractormf._internal.scrape.discovery import DiscoveryIncomplete
from twitstractormf._internal.scrape.transport import TimelineRequest
from twitstractormf.safety import SiteRestriction

_MAX_REQUESTS = 140
_MAX_API_REQUESTS = 24
_ALLOWED_HOSTS = frozenset({"x.com", "api.x.com", "abs.twimg.com"})


def _locator_first(page: Any, role: str, name: str) -> Any | None:
    try:
        locator = page.get_by_role(role, name=name, exact=True)
        if locator.count() > 0:
            return locator.first
    except Exception:
        return None
    return None


def _videos_control(page: Any) -> Any | None:
    for role in ("menuitem", "tab", "button"):
        locator = _locator_first(page, role, "Videos")
        if locator is not None:
            return locator
    try:
        text = page.get_by_text("Videos", exact=True)
        if text.count() > 0:
            return text.first
    except Exception:
        return None
    return None


def _timeline_requests_from_page(
    page: Any, username: str
) -> dict[TimelineSource, TimelineRequest]:
    """Observe both timeline requests on a page owned by the caller."""
    if re.fullmatch(r"[A-Za-z0-9_]{1,15}", username) is None:
        raise ValueError("invalid X profile handle")
    restricted = False
    exceeded = False
    requests = 0
    api_requests = 0

    def on_response(response: Any) -> None:
        nonlocal restricted
        path = _x_path(response.url)
        if path is not None and _account_restricted(path, response.status):
            restricted = True
            try:
                page.close()
            except Exception:
                pass

    def on_route(route: Any) -> None:
        nonlocal exceeded, requests, api_requests
        request = route.request
        try:
            parts = urlsplit(request.url)
        except Exception:
            route.abort()
            return
        if request.method not in {"GET", "HEAD"}:
            route.abort()
            return
        if request.resource_type in {"image", "media", "font"}:
            route.abort()
            return
        if (
            parts.scheme != "https"
            or (parts.hostname or "").lower() not in _ALLOWED_HOSTS
            or parts.port not in {None, 443}
        ):
            route.abort()
            return
        requests += 1
        if parts.hostname in {"x.com", "api.x.com"} and parts.path.startswith(
            ("/i/api/", "/graphql/")
        ):
            api_requests += 1
        if requests > _MAX_REQUESTS or api_requests > _MAX_API_REQUESTS:
            exceeded = True
            route.abort()
            return
        route.continue_()

    def check_state() -> None:
        if restricted:
            raise SiteRestriction("X browser session was restricted")
        if exceeded:
            raise ValueError("X timeline observation exceeded the bounded request budget")

    page.route("**/*", on_route)
    page.on("response", on_response)
    observer = PassivePageObserver(page, username)
    try:
        observer.attach()
        response = page.goto(
            f"https://x.com/{username}/media",
            wait_until="domcontentloaded",
            timeout=25000,
        )
        check_state()
        if response is None or response.status != 200:
            raise ValueError("X media page could not be verified")
        page.wait_for_timeout(3000)
        check_state()
        photos = _locator_first(page, "tab", "Photos")
        if photos is None:
            photos = _locator_first(page, "button", "Photos")
        if photos is not None:
            photos.click(timeout=5000)
            page.wait_for_timeout(1000)
            check_state()
        videos = _videos_control(page)
        if videos is None:
            raise ValueError("X video timeline could not be opened")
        videos.click(timeout=5000)
        page.wait_for_timeout(4000)
        check_state()
        parts = urlsplit(page.url)
        query = parse_qsl(parts.query, keep_blank_values=True)
        video_filter = query == [("filter", "video")] or query == [
            ("filter", "videos")
        ]
        if (
            parts.scheme != "https"
            or (parts.hostname or "").lower() != "x.com"
            or parts.path.strip("/").lower() != f"{username.lower()}/media"
            or not (not query or video_filter)
            or parts.fragment
        ):
            raise ValueError("X media page redirected away from the requested account")
        return observer.complete()
    except (SiteRestriction, DiscoveryIncomplete, ValueError):
        if restricted:
            try:
                page.close()
            except Exception:
                pass
            raise SiteRestriction("X browser session was restricted") from None
        raise
    except Exception:
        if restricted:
            try:
                page.close()
            except Exception:
                pass
            raise SiteRestriction("X browser session was restricted") from None
        # Browser errors can include profile URLs, headers or signed media URLs.
        raise ValueError("X timeline observation failed") from None
    finally:
        observer.close()
        try:
            page.remove_listener("response", on_response)
        except Exception:
            # A page closed by its owner may already have removed listeners.
            pass


def discover_timeline_requests(
    username: str, jar: CookieJar
) -> dict[TimelineSource, TimelineRequest]:
    """Visit the media tab once and return in-memory request metadata only."""
    if re.fullmatch(r"[A-Za-z0-9_]{1,15}", username) is None:
        raise ValueError("invalid X profile handle")
    cookies = _browser_cookies(jar, purpose="timeline discovery")
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise ValueError(
            "timeline discovery requires the optional extra: uv sync --extra avatar"
        ) from exc
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                headless=True,
                args=chromium_launch_args(),
                executable_path=chromium_executable_path(),
            )
            try:
                context = browser.new_context(
                    user_agent=(
                        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                    )
                )
                context.add_cookies(cast(Any, cookies))
                page = context.new_page()
                return _timeline_requests_from_page(page, username)
            finally:
                browser.close()
    except (SiteRestriction, DiscoveryIncomplete, ValueError):
        raise
    except Exception as exc:
        msg = str(exc).lower()
        if "executable doesn't exist" in msg or "playwright install" in msg:
            raise ValueError(
                "X timeline browser is unavailable. Install Playwright's Chromium with: "
                "uv run playwright install chromium, or set CHROMIUM_PATH/BRAVE_PATH "
                "to your installed browser executable."
            ) from None
        raise ValueError("X timeline observation failed") from None
