"""Bounded, optional browser discovery for X profile images.

Only this explicit profile-only path opens a browser. It never scrolls,
replays GraphQL, saves browser state or captures request headers.
"""

from __future__ import annotations

import re
from http.cookiejar import CookieJar
from typing import Any, cast
from urllib.parse import urlsplit

import httpx

from twitstractormf._backend import (
    chromium_executable_path,
    chromium_launch_args,
    to_playwright_cookies,
)
from twitstractormf._internal.download.urls import is_valid_media_url
from twitstractormf._internal.scrape.browser_adapter import _account_restricted, _x_path
from twitstractormf.models import Media
from twitstractormf.rate_limit import RequestPacer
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


_BANNER_URL_RE = re.compile(
    r"https://pbs\.twimg\.com/profile_banners/"
    r"(?P<uid>[0-9]{1,20})/(?P<ver>[0-9]{1,20})/"
    r"(?P<size>[0-9]{1,4}x[0-9]{1,4})"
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


def _banner_candidates_from_html(html: str) -> list[str]:
    seen: set[str] = set()
    candidates: list[str] = []
    for match in _BANNER_URL_RE.finditer(html):
        uid = match.group("uid")
        ver = match.group("ver")
        url = f"https://pbs.twimg.com/profile_banners/{uid}/{ver}/1500x500"
        if url in seen:
            continue
        seen.add(url)
        candidates.append(url)
    return candidates


def _verified_banner_content_type(
    url: str, *, stop_on_restriction: bool = False, pacer: RequestPacer | None = None
) -> str | None:
    if pacer is not None:
        pacer.note_external_activity()
        pacer.wait()
    try:
        with httpx.Client(follow_redirects=False, timeout=10.0, trust_env=False) as client:
            with client.stream(
                "GET",
                url,
                headers={"User-Agent": "Mozilla/5.0"},
            ) as response:
                if response.status_code in {401, 403, 429}:
                    if stop_on_restriction:
                        raise SiteRestriction("X profile media access was restricted")
                    return None
                if response.status_code != 200:
                    return None
                content_type = (
                    response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                )
                return content_type if content_type in _BANNER_MIME else None
    except Exception:
        return None
    finally:
        if pacer is not None:
            pacer.note_external_activity()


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


def _browser_cookies(jar: CookieJar, *, purpose: str = "avatar discovery") -> list[dict[str, Any]]:
    filtered = CookieJar()
    for cookie in jar:
        domain = cookie.domain.lstrip(".").lower()
        if (
            domain == "x.com"
            or domain.endswith(".x.com")
            or domain == "twitter.com"
            or domain.endswith(".twitter.com")
        ):
            filtered.set_cookie(cookie)
    result = to_playwright_cookies(filtered)
    if not any(item["name"] == "auth_token" for item in result):
        raise ValueError(f"an authorized X session is required for {purpose}")
    return result


def _profile_from_page(
    page: Any, username: str, *, avatar: bool, banner: bool,
    stop_on_restriction: bool = False, pacer: RequestPacer | None = None,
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
        parts = urlsplit(response.url)
        if (
            (path is not None and _account_restricted(path, response.status))
            or (
                parts.scheme == "https" and parts.hostname == "pbs.twimg.com"
                and response.status in {401, 403, 429}
            )
        ):
            restricted = True
            page.close()
            return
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
        if parts.hostname in {"x.com", "api.x.com"} and parts.path.startswith(
            ("/i/api/", "/graphql/")
        ):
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
        # Give the profile header time to render before reading anchors.
        for suffix in ("photo", "header_photo"):
            if (suffix == "photo" and avatar) or (suffix == "header_photo" and banner):
                try:
                    page.wait_for_selector(
                        f'a[href$="/{suffix}"]', timeout=5000, state="attached"
                    )
                except Exception:
                    pass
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

        def meta_image() -> str | None:
            for prop in ("og:image", "twitter:image"):
                try:
                    locator = page.locator(
                        f'meta[property="{prop}"], meta[name="{prop}"]'
                    )
                    value = locator.first.get_attribute("content")
                except Exception:
                    value = None
                if isinstance(value, str) and value:
                    return value
            return None

        avatar_result: Media | None = None
        banner_result: Media | None = None
        if avatar:
            found, src = own_image("photo")
            if not found or not isinstance(src, str):
                meta_src = meta_image()
                if isinstance(meta_src, str) and meta_src.startswith(
                    "https://abs.twimg.com/sticky/default_profile_images/"
                ):
                    avatar_result = None
                elif isinstance(meta_src, str):
                    try:
                        avatar_result = avatar_media(meta_src, username)
                    except ValueError:
                        raise ValueError("X profile avatar could not be verified") from None
                else:
                    raise ValueError("X profile avatar could not be verified")
            elif not src.startswith("https://abs.twimg.com/sticky/default_profile_images/"):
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
            else:
                for candidate in _banner_candidates_from_html(page.content())[:2]:
                    if pacer is None and not stop_on_restriction:
                        content_type = _verified_banner_content_type(candidate)
                    else:
                        content_type = _verified_banner_content_type(
                            candidate, stop_on_restriction=stop_on_restriction, pacer=pacer
                        )
                    if content_type is None:
                        continue
                    try:
                        banner_result = banner_media(candidate, username, content_type)
                    except ValueError:
                        continue
                    break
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
    username: str, jar: CookieJar, *, avatar: bool = True, banner: bool = True,
    stop_on_restriction: bool = False, pacer: RequestPacer | None = None,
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
            "profile discovery requires Playwright; install project dependencies "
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
                    user_agent=(
                        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                    )
                )
                context.add_cookies(cast(Any, cookies))
                page = context.new_page()
                return _profile_from_page(
                    page, username, avatar=avatar, banner=banner,
                    stop_on_restriction=stop_on_restriction, pacer=pacer,
                )
            finally:
                browser.close()
    except (SiteRestriction, ValueError):
        raise
    except Exception as exc:
        msg = str(exc).lower()
        if "executable doesn't exist" in msg or "playwright install" in msg:
            raise ValueError(
                "X profile browser is unavailable. Install Playwright's Chromium with: "
                "uv run playwright install chromium, or set CHROMIUM_PATH/BRAVE_PATH "
                "to your installed browser executable."
            ) from None
        raise ValueError("X avatar observation failed") from None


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
