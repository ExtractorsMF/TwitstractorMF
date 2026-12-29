"""Public scraper facade; only explicitly requested profile images are live."""

from __future__ import annotations

from http.cookiejar import CookieJar
from pathlib import Path
from typing import Any

import httpx

from twitstractormf._internal.scrape.avatar import discover_profile
from twitstractormf.api import ScrapeReport, TwitsAPI
from twitstractormf.auth import load_cookies_dict, load_netscape_cookies
from twitstractormf.downloader import (
    DownloadOutcome,
    DownloadStatus,
    download_media,
)
from twitstractormf.models import Media, Post, Profile


class Twitscraper:
    def __init__(
        self,
        cookies: str | Path | CookieJar | dict[str, str] | None = None,
        *,
        impersonate: str | None = None,
        timeout: float = 15.0,
        rate_limit: bool = True,
        cooldown_ms: int = 3000,
        cooldown_after_100_ms: int = 120000,
        rps: float = 0.25,
        archive: bool = False,
        stop_on_restriction: bool = False,
    ) -> None:
        if isinstance(cookies, (str, Path)):
            self.cookies: Any = load_netscape_cookies(cookies)
        elif isinstance(cookies, dict):
            self.cookies = load_cookies_dict(cookies)
        else:
            self.cookies = cookies
        self.impersonate = impersonate
        self.timeout = timeout
        self.rate_limit = rate_limit
        self.cooldown_ms = cooldown_ms
        self.cooldown_after_100_ms = cooldown_after_100_ms
        self.rps = rps
        self.archive = archive
        self.api = TwitsAPI(stop_on_restriction=stop_on_restriction)

    @property
    def last_report(self) -> ScrapeReport:
        return self.api.last_report

    def get_profile(
        self, username: str, *, include_avatar: bool = True, include_banner: bool = True
    ) -> Profile:
        if not isinstance(self.cookies, CookieJar):
            raise ValueError("an authorized X session is required for profile discovery")
        avatar, banner = discover_profile(
            username, self.cookies, avatar=include_avatar, banner=include_banner
        )
        self.api.last_report = ScrapeReport(
            profile_pic=avatar is not None, banner=banner is not None
        )
        return Profile(
            username=username,
            profile_pic_url=avatar.url if avatar else None,
            profile_pic_media=avatar,
            banner_url=banner.url if banner else None,
            banner_media=banner,
        )

    def get_posts(self, username: str, *, limit: int | None = None) -> list[Post]:
        return self.api.get_posts(username, limit=limit)

    def download(self, media: Media, dest: str | Path, **kwargs: Any) -> DownloadOutcome:
        kwargs.setdefault("archive", self.archive)
        kwargs.setdefault("stop_on_restriction", self.api.stop_on_restriction)
        if "client" in kwargs:
            return download_media(media, dest, **kwargs)
        with httpx.Client(cookies=self.cookies, timeout=self.timeout, trust_env=False) as client:
            return download_media(media, dest, client=client, **kwargs)

    def download_many(
        self, medias: list[Media], dest: str | Path, **kwargs: Any
    ) -> list[DownloadOutcome]:
        return [self.download(media, dest, **kwargs) for media in medias]

    def download_profile_pic(
        self, username: str, dest: str | Path, **kwargs: Any
    ) -> DownloadOutcome:
        profile = self.get_profile(username, include_banner=False)
        if profile.profile_pic_media is None:
            raise ValueError("X profile avatar could not be verified")
        if "filename_template" in kwargs:
            kwargs["template"] = kwargs.pop("filename_template")
        kwargs.setdefault("subcategory", "profile")
        outcome = self.download(profile.profile_pic_media, dest, username=username, **kwargs)
        self.api.last_report.profile_pic = outcome.path is not None
        return outcome

    def download_banner(self, username: str, dest: str | Path, **kwargs: Any) -> DownloadOutcome:
        profile = self.get_profile(username, include_avatar=False)
        if profile.banner_media is None:
            return DownloadOutcome(None, DownloadStatus.SKIPPED)
        if "filename_template" in kwargs:
            kwargs["template"] = kwargs.pop("filename_template")
        kwargs.setdefault("subcategory", "profile")
        outcome = self.download(profile.banner_media, dest, username=username, **kwargs)
        self.api.last_report.banner = outcome.path is not None
        return outcome

    def close(self) -> None:
        self.api.close()

    def __enter__(self) -> Twitscraper:
        return self

    def __exit__(self, exc_type: object, exc_value: object, traceback: object) -> None:
        self.close()
