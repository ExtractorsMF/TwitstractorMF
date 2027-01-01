"""Public scraper facade; only explicitly requested profile images are live."""

from __future__ import annotations

from http.cookiejar import CookieJar
from pathlib import Path
from typing import Any

import httpx

from twitstractormf._backend import CurlClient, build_client, validate_impersonate_target
from twitstractormf._internal.parsing.timeline import TimelineSource
from twitstractormf.api import ScrapeReport, TwitsAPI
from twitstractormf.auth import load_cookies_dict, load_netscape_cookies
from twitstractormf.downloader import (
    DownloadOutcome,
    DownloadStatus,
    download_media,
)
from twitstractormf.models import Media, Post, Profile
from twitstractormf.rate_limit import BatchCooldownLimiter, RateLimitConfig, RequestPacer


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
        max_pages_per_source: int = 5,
        verbose: bool = False,
    ) -> None:
        if impersonate is not None:
            validate_impersonate_target(impersonate)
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
        self.download_limiter = BatchCooldownLimiter(
            cooldown_ms=cooldown_ms,
            rps=rps,
            batch_size=100,
            batch_cooldown_ms=cooldown_after_100_ms,
            enabled=rate_limit,
        )
        config = RateLimitConfig(
            cooldown_ms=cooldown_ms,
            cooldown_after_100_ms=cooldown_after_100_ms,
            rps=rps,
            enabled=rate_limit,
        )
        self.request_pacer = RequestPacer(config)
        self.api = TwitsAPI(
            stop_on_restriction=stop_on_restriction,
            cookies=self.cookies if isinstance(self.cookies, CookieJar) else None,
            timeout=timeout,
            rate_limit=config,
            pacer=self.request_pacer,
            max_pages_per_source=max_pages_per_source,
            impersonate=impersonate,
            verbose=verbose,
        )

    @property
    def last_report(self) -> ScrapeReport:
        return self.api.last_report

    @property
    def last_owner_user_id(self) -> str | None:
        return self.api.last_owner_user_id

    def get_profile(
        self, username: str, *, include_avatar: bool = True, include_banner: bool = True
    ) -> Profile:
        return self.api.get_profile(
            username, include_avatar=include_avatar, include_banner=include_banner
        )

    def get_posts(
        self, username: str, *, limit: int | None = None,
        source: TimelineSource | None = None,
    ) -> list[Post]:
        if not isinstance(self.cookies, CookieJar):
            raise ValueError(
                "an authorized X session is required for timeline discovery"
            )
        return self.api.get_posts(username, limit=limit, source=source)

    def _build_download_client(self) -> httpx.Client | CurlClient:
        # CDN assets need no X session cookies; never hand them to the CDN
        # regardless of backend cookie-domain behavior.
        return build_client(
            impersonate=self.impersonate,
            timeout=self.timeout,
            total_timeout=900.0,
        )

    def _download_defaults(self, kwargs: dict[str, Any]) -> None:
        kwargs.setdefault("archive", self.archive)
        kwargs.setdefault("stop_on_restriction", self.api.stop_on_restriction)
        kwargs.setdefault("limiter", self.download_limiter)
        kwargs.setdefault("pacer", self.request_pacer)
        kwargs.setdefault("rate_limit", self.rate_limit)

    def download(self, media: Media, dest: str | Path, **kwargs: Any) -> DownloadOutcome:
        """Download one media item, reusing a caller-supplied client when provided."""
        self._download_defaults(kwargs)
        if "client" in kwargs:
            return download_media(media, dest, **kwargs)
        client = self._build_download_client()
        try:
            return download_media(media, dest, client=client, **kwargs)
        finally:
            client.close()

    def download_many(
        self, medias: list[Media], dest: str | Path, **kwargs: Any
    ) -> list[DownloadOutcome]:
        """Download media items sequentially, sharing one HTTP client per batch."""
        if not medias:
            return []
        if "client" in kwargs:
            return [self.download(media, dest, **kwargs) for media in medias]
        client = self._build_download_client()
        try:
            return [self.download(media, dest, client=client, **kwargs) for media in medias]
        finally:
            client.close()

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
