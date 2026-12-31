"""Bounded, opt-in browser discovery of X photo and video timeline requests.

This runner owns one explicit navigation to a profile's media tab, presses the
Photos/Videos filter when exposed through the normal UI and observes responses
already made by the signed-in web client. A verified photo-only observation
remains partial; it never replays GraphQL itself, scrolls, persists browser
state or captures request headers/cookies to disk.
"""

from __future__ import annotations

import re
import sys
from dataclasses import replace
from http.cookiejar import CookieJar
from typing import Any, cast
from urllib.parse import parse_qsl, urlsplit

from twitstractormf._backend import (
    chromium_executable_path,
    chromium_launch_args,
    chromium_user_agent,
)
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
_SENSITIVE_PROFILE_WARNINGS = (
    "This profile may include potentially sensitive content",
    "Este perfil puede incluir contenido potencialmente delicado",
)
_SENSITIVE_PROFILE_BUTTONS = ("Yes, view profile", "Sí, ver perfil")


def _locator_first(page: Any, role: str, name: str) -> Any | None:
    try:
        locator = page.get_by_role(role, name=name, exact=True)
        if locator.count() > 0:
            return locator.first
    except Exception:
        return None
    return None


def _videos_control(page: Any) -> Any | None:
    for name in ("Videos", "Vídeos"):
        for role in ("menuitem", "tab", "button"):
            locator = _locator_first(page, role, name)
            if locator is not None:
                return locator
        try:
            text = page.get_by_text(name, exact=True)
            if text.count() > 0:
                return text.first
        except Exception:
            continue
    return None


def _confirm_sensitive_profile(page: Any, username: str) -> bool:
    """Use X's own profile control only for its recognized sensitive-content notice."""
    parts = urlsplit(page.url)
    if (
        parts.scheme != "https"
        or parts.hostname != "x.com"
        or parts.path.rstrip("/").lower() != f"/{username.lower()}/media"
        or parts.query
        or parts.fragment
    ):
        return False
    for warning in _SENSITIVE_PROFILE_WARNINGS:
        if page.get_by_text(warning, exact=False).count() == 0:
            continue
        for name in _SENSITIVE_PROFILE_BUTTONS:
            if (button := _locator_first(page, "button", name)) is not None:
                button.click(timeout=5000)
                return True
    return False


def _own_photo_visible(page: Any, username: str) -> bool:
    """Check only own post links that directly wrap an X CDN photo."""
    try:
        return bool(page.evaluate(
            r"""(handle) => Array.from(document.querySelectorAll('a[href]')).some(link => {
                try {
                    const post = new URL(link.getAttribute('href'), location.href);
                    if (
                        post.protocol !== 'https:' || post.hostname !== 'x.com'
                        || !new RegExp('^/' + handle + '/status/[0-9]+/photo/[0-9]+/?$', 'i')
                            .test(post.pathname)
                    ) return false;
                    return Array.from(link.querySelectorAll('img[src]')).some(img => {
                        const media = new URL(img.src);
                        return media.protocol === 'https:'
                            && media.hostname === 'pbs.twimg.com'
                            && media.pathname.startsWith('/media/');
                    });
                } catch { return false; }
            })""",
            username,
        ))
    except Exception:
        # An inaccessible DOM is not evidence of a photo. The observer's
        # existing request/schema checks still fail closed when needed.
        return False


def _timeline_requests_from_page(
    page: Any,
    username: str,
    *,
    source: TimelineSource | None = None,
    verbose: bool = False,
) -> dict[TimelineSource, TimelineRequest]:
    """Observe timelines on a page owned by the caller; never invent a source."""
    if re.fullmatch(r"[A-Za-z0-9_]{1,15}", username) is None:
        raise ValueError("invalid X profile handle")
    if source not in {None, "photo", "video"}:
        raise ValueError("invalid X timeline source")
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
        if _confirm_sensitive_profile(page, username):
            page.wait_for_timeout(3000)
            check_state()
        photos = next(
            (
                locator
                for name in ("Photos", "Fotos")
                for role in ("tab", "button")
                if (locator := _locator_first(page, role, name)) is not None
            ),
            None,
        )
        if photos is not None and source != "video":
            photos.click(timeout=5000)
            page.wait_for_timeout(1000)
            check_state()
        if source != "video" and observer.photo_timeline_empty and _own_photo_visible(
            page, username
        ):
            raise DiscoveryIncomplete(
                "X photo timeline is empty while own profile photos are visible"
            )
        videos = _videos_control(page)
        if videos is not None and source != "photo":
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
        # A verified photo request can still yield partial, explicitly
        # reported results when X does not expose a video control/response.
        # No guessed endpoint or additional browser navigation is permitted.
        try:
            observed = observer.complete(
                allow_photo_only=True, allow_video_only=source == "video"
            )
        except DiscoveryIncomplete as exc:
            diag = observer.diagnostics_summary(final_url=getattr(page, "url", None))
            if verbose:
                print(f"debug — timeline discovery: {diag}", file=sys.stderr)
            raise DiscoveryIncomplete(f"{exc} ({diag})") from None
        if source is not None:
            if source not in observed:
                # X may serve the requested media view through UserPhotoTimeline
                # (no separate UserVideoTimeline response). Reuse the observed
                # media timeline request instead of failing hard.
                fallback = "photo" if source == "video" else "video"
                if fallback in observed:
                    if verbose:
                        diag = observer.diagnostics_summary(
                            final_url=getattr(page, "url", None)
                        )
                        print(
                            "debug — timeline discovery: "
                            f"requested {source} missing, using {fallback} timeline ({diag})",
                            file=sys.stderr,
                        )
                    return {source: replace(observed[fallback], source=source)}
                diag = observer.diagnostics_summary(final_url=getattr(page, "url", None))
                raise DiscoveryIncomplete(
                    f"requested X timeline source was not observed ({diag})"
                )
            return {source: observed[source]}
        if verbose:
            diag = observer.diagnostics_summary(final_url=getattr(page, "url", None))
            print(f"debug — timeline discovery: {diag}", file=sys.stderr)
        return observed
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
    username: str,
    jar: CookieJar,
    *,
    source: TimelineSource | None = None,
    verbose: bool = False,
) -> dict[TimelineSource, TimelineRequest]:
    """Visit the media tab once; return only observed, verified request metadata."""
    if re.fullmatch(r"[A-Za-z0-9_]{1,15}", username) is None:
        raise ValueError("invalid X profile handle")
    cookies = _browser_cookies(jar, purpose="timeline discovery")
    if verbose and not any(cookie.name == "ct0" for cookie in jar):
        print(
            "debug — no ct0 cookie found in session jar; X may require ct0 for "
            "authenticated timeline discovery",
            file=sys.stderr,
        )
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise ValueError(
            "timeline discovery requires Playwright; install project dependencies "
            "(for example: uv sync)"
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
                    user_agent=chromium_user_agent(browser.version)
                )
                context.add_cookies(cast(Any, cookies))
                page = context.new_page()
                return _timeline_requests_from_page(
                    page, username, source=source, verbose=verbose
                )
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
