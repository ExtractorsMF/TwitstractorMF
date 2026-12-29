"""Bounded, optional browser discovery for X profile images.

Only this explicit profile-only path opens a browser. It never scrolls,
replays GraphQL, saves browser state or captures request headers.
"""

from __future__ import annotations

import re
from http.cookiejar import CookieJar
from typing import Any, cast
from urllib.parse import urlsplit

from twitstractormf._internal.download.urls import is_valid_media_url
from twitstractormf._internal.scrape.browser_adapter import _account_restricted, _x_path
from twitstractormf.models import Media
from twitstractormf.safety import SiteRestriction

_IMAGE_EXT = frozenset({"jpg", "jpeg", "png", "webp", "gif"})
_BANNER_MIME = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/gif": "gif",
}


def avatar_media(url: str, username: str) -> Media:
    """Accept an actual X avatar, not a placeholder or an unrelated image."""
    if not is_valid_media_url(url):
        raise ValueError("X profile avatar URL could not be verified")
    path = urlsplit(url).path
    segments = path.split("/")
    if (
        len(segments) != 4
        or segments[:2] != ["", "profile_images"]
        or re.fullmatch(r"[0-9]{1,20}", segments[2]) is None
    ):
        raise ValueError("X profile avatar URL could not be verified")
    image_id, filename = segments[2], segments[3]
    extension = filename.rsplit(".", 1)[-1].lower()
    if extension not in _IMAGE_EXT:
        raise ValueError("X profile avatar format could not be verified")
    versioned_id = f"{username}_{image_id}"
    return Media(
        id=versioned_id, post_id=versioned_id, index=1,
        type="image", url=url, ext=extension, file_id=image_id,
    )


def _banner_path(url: str) -> tuple[str, str]:
    if not is_valid_media_url(url):
        raise ValueError("X profile banner URL could not be verified")
    segments = urlsplit(url).path.split("/")
    if (
        len(segments) != 5
        or segments[:2] != ["", "profile_banners"]
        or re.fullmatch(r"[0-9]{1,20}", segments[2]) is None
        or re.fullmatch(r"[0-9]{1,20}", segments[3]) is None
        or re.fullmatch(r"[0-9]{1,4}x[0-9]{1,4}", segments[4]) is None
    ):
        raise ValueError("X profile banner URL could not be verified")
    return segments[2], segments[3]


def banner_media(url: str, username: str, content_type: str) -> Media:
    """Accept only a versioned X banner with an observed image MIME."""
    _account_id, version = _banner_path(url)
    extension = _BANNER_MIME.get(content_type.split(";", 1)[0].strip().lower())
    if extension is None:
        raise ValueError("X profile banner format could not be verified")
    versioned_id = f"{username}_banner_{version}"
    return Media(
        id=versioned_id, post_id=versioned_id, index=1,
        type="image", url=url, ext=extension, file_id=version,
    )


def _browser_cookies(jar: CookieJar) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for cookie in jar:
        domain = cookie.domain.lstrip(".").lower()
        if domain not in {"x.com", "twitter.com"} and not domain.endswith(
            (".x.com", ".twitter.com")
        ):
            continue
        result.append({
            "name": cookie.name,
            "value": cookie.value,
            "domain": cookie.domain,
            "path": cookie.path or "/",
            "secure": cookie.secure,
            "httpOnly": bool(cookie.has_nonstandard_attr("HttpOnly")),
            "expires": cookie.expires if cookie.expires is not None else -1,
        })
    if not any(item["name"] == "auth_token" for item in result):
        raise ValueError("an authorized X session is required for avatar discovery")
    return result


def _profile_from_page(
    page: Any, username: str, *, avatar: bool, banner: bool
) -> tuple[Media | None, Media | None]:
    """Inspect only the profile's own image anchors after one normal navigation."""
    restricted = False
    exceeded = False
    requests = 0
    api_requests = 0
    avatars = 0
    banners = 0
    banner_mimes: dict[str, str] = {}

    def on_response(response: Any) -> None:
        nonlocal restricted
        path = _x_path(response.url)
        if path is not None and _account_restricted(path, response.status):
            restricted = True
            page.close()
            return
        parts = urlsplit(response.url)
        if (
            banner and parts.scheme == "https" and parts.hostname == "pbs.twimg.com"
            and parts.path.startswith("/profile_banners/") and response.status == 200
        ):
            banner_mimes[response.url] = response.headers.get("content-type", "")

    def on_route(route: Any) -> None:
        nonlocal exceeded, requests, api_requests, avatars, banners
        request = route.request
        parts = urlsplit(request.url)
        if request.method not in {"GET", "HEAD"}:
            route.abort()
            return
        if request.resource_type in {"image", "media", "font"}:
            if (
                request.resource_type == "image"
                and parts.hostname == "pbs.twimg.com"
                and (
                    (avatar and parts.path.startswith("/profile_images/") and avatars < 10)
                    or (
                        banner and parts.path.startswith("/profile_banners/")
                        and banners < 2
                    )
                )
                and requests < 120
            ):
                if parts.path.startswith("/profile_images/"):
                    avatars += 1
                else:
                    banners += 1
                requests += 1
                route.continue_()
            else:
                route.abort()
            return
        if (
            parts.scheme != "https"
            or parts.hostname not in {"x.com", "api.x.com", "abs.twimg.com"}
            or parts.port not in {None, 443}
        ):
            route.abort()
            return
        requests += 1
        if parts.hostname in {"x.com", "api.x.com"} and parts.path.startswith("/i/api/"):
            api_requests += 1
        if requests > 120 or api_requests > 20:
            exceeded = True
            route.abort()
            return
        route.continue_()

    page.on("response", on_response)
    page.route("**/*", on_route)
    try:
        response = page.goto(
            f"https://x.com/{username}", wait_until="domcontentloaded", timeout=20000
        )
        if restricted:
            raise SiteRestriction("X browser session was restricted")
        if exceeded or response is None or response.status != 200:
            raise ValueError("X profile could not be verified")
        page.wait_for_timeout(3500)
        if restricted:
            raise SiteRestriction("X browser session was restricted")
        if exceeded:
            raise ValueError("X profile exceeded the bounded request budget")
        parts = urlsplit(page.url)
        if (
            parts.scheme != "https"
            or parts.hostname != "x.com"
            or parts.path.strip("/").lower() != username.lower()
            or parts.query
            or parts.fragment
        ):
            raise ValueError("X profile redirected away from the requested account")
        def own_image(suffix: str) -> tuple[bool, str | None]:
            links = page.locator(f'a[href$="/{suffix}"]')
            for index in range(min(links.count(), 8)):
                link = links.nth(index)
                if (
                    (link.get_attribute("href") or "").lower()
                    != f"/{username.lower()}/{suffix}"
                ):
                    continue
                return True, link.locator("img").first.get_attribute("src")
            return False, None

        avatar_result: Media | None = None
        banner_result: Media | None = None
        if avatar:
            found, src = own_image("photo")
            if not found or not isinstance(src, str):
                raise ValueError("X profile avatar could not be verified")
            if not src.startswith("https://abs.twimg.com/sticky/default_profile_images/"):
                avatar_result = avatar_media(src, username)
        if banner:
            found, src = own_image("header_photo")
            if found:
                if not isinstance(src, str):
                    raise ValueError("X profile banner could not be verified")
                identity = _banner_path(src)
                # X can serve the same banner version at a different dimension
                # via srcset. Only use a 200 image response actually observed.
                candidates = [src] if src in banner_mimes else []
                candidates.extend(
                    url for url in banner_mimes
                    if url != src and _banner_path(url) == identity
                )
                if not candidates:
                    raise ValueError("X profile banner response could not be verified")
                selected = candidates[0]
                banner_result = banner_media(selected, username, banner_mimes[selected])
        return avatar_result, banner_result
    except SiteRestriction:
        raise
    except ValueError:
        raise
    except Exception:
        if restricted:
            raise SiteRestriction("X browser session was restricted") from None
        # Browser errors can include profile URLs, headers or signed media URLs.
        raise ValueError("X avatar observation failed") from None
    finally:
        try:
            page.remove_listener("response", on_response)
        except Exception:
            # A restricted page may already have been closed by its owner.
            pass


def discover_profile(
    username: str, jar: CookieJar, *, avatar: bool = True, banner: bool = True
) -> tuple[Media | None, Media | None]:
    """Visit once for the selected profile images; never persist the context."""
    if not avatar and not banner:
        raise ValueError("at least one profile image must be requested")
    if re.fullmatch(r"[A-Za-z0-9_]{1,15}", username) is None:
        raise ValueError("invalid X profile handle")
    cookies = _browser_cookies(jar)
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise ValueError(
            "avatar discovery requires the optional extra: uv sync --extra avatar"
        ) from exc
    try:
        with sync_playwright() as playwright:
            browser = playwright.firefox.launch(headless=True)
            try:
                context = browser.new_context()
                context.add_cookies(cast(Any, cookies))
                page = context.new_page()
                return _profile_from_page(page, username, avatar=avatar, banner=banner)
            finally:
                browser.close()
    except (SiteRestriction, ValueError):
        raise
    except Exception:
        raise ValueError(
            "X profile browser is unavailable; install Firefox with: "
            "uv run playwright install firefox"
        ) from None


def _avatar_from_page(page: Any, username: str) -> Media:
    """Keep the avatar-only adapter available for existing callers."""
    media, _banner = _profile_from_page(page, username, avatar=True, banner=False)
    if media is None:
        raise ValueError("X profile avatar could not be verified")
    return media


def discover_avatar(username: str, jar: CookieJar) -> Media:
    media, _banner = discover_profile(username, jar, avatar=True, banner=False)
    if media is None:
        raise ValueError("X profile avatar could not be verified")
    return media
