"""CLI run options; only explicitly selected profile images are live."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from twitstractormf._internal.command.output import console, err_console, report_scrape
from twitstractormf._internal.scrape.report import ScrapeReport
from twitstractormf.auth import load_from_browser
from twitstractormf.client import Twitscraper
from twitstractormf.downloader import DownloadStatus
from twitstractormf.models import Media
from twitstractormf.template import render_directory


@dataclass(frozen=True)
class RunOptions:
    username: str
    selected: frozenset[str]
    profile_pic_only: bool
    cookies: Path | None
    cookies_from_browser: str | None
    dest: Path
    limit: int | None
    photos_only: bool
    videos_only: bool
    filename_template: str | None
    directory_template: str | None
    overwrite: bool
    archive: bool
    adopt_existing: bool
    get_urls: bool
    cooldown_ms: int
    batch_cooldown_ms: int
    rps: float
    rate_limit: bool
    impersonate: str | None
    stop_on_restriction: bool
    verbose: bool


def execute_scrape(options: RunOptions) -> None:
    """Do not touch X for posts; both profile images share one page visit."""
    if "posts" in options.selected:
        raise NotImplementedError(
            "live post extraction is not available yet; use --profile or "
            "--profile-pic-only for profile images"
        )
    if options.impersonate is not None:
        raise ValueError("browser profile lookup does not support --impersonate")
    cookies = (
        load_from_browser(options.cookies_from_browser)
        if options.cookies_from_browser is not None else options.cookies
    )
    if cookies is None:
        raise ValueError("profile images require --cookies or --cookies-from-browser")
    dest = options.dest
    if options.directory_template:
        relative = render_directory(
            options.directory_template, username=options.username,
            category="twitter", subcategory="profile",
        )
        dest = options.dest / relative
        if not dest.resolve().is_relative_to(options.dest.resolve()):
            raise ValueError("--directory-template resolves outside --dest")
    with Twitscraper(
        cookies=cookies, archive=options.archive,
        stop_on_restriction=options.stop_on_restriction,
    ) as scraper:
        want_avatar = "avatar" in options.selected
        want_banner = "banner" in options.selected
        profile = scraper.get_profile(
            options.username, include_avatar=want_avatar, include_banner=want_banner
        )
        found: list[tuple[str, Media]] = []
        if want_avatar and profile.profile_pic_media is not None:
            found.append(("avatar", profile.profile_pic_media))
        if want_banner and profile.banner_media is not None:
            found.append(("banner", profile.banner_media))
        if want_avatar and profile.profile_pic_media is None:
            if options.profile_pic_only:
                raise ValueError("X profile avatar could not be verified")
            err_console.print("warning — this profile has no verified avatar", soft_wrap=True)
        if want_banner and profile.banner_media is None:
            err_console.print("warning — this profile has no banner", soft_wrap=True)
        report = ScrapeReport(media=len(found))
        if options.get_urls:
            for kind, media in found:
                console.print(media.url, soft_wrap=True)
                if kind == "avatar":
                    report.profile_pic = True
                else:
                    report.banner = True
            report_scrape(report)
            return
        for kind, media in found:
            outcome = scraper.download(
                media, dest, template=options.filename_template,
                username=options.username, subcategory="profile",
                overwrite=options.overwrite, adopt_existing=options.adopt_existing,
                archive_root=options.dest, max_bytes=20 * 1024 * 1024,
            )
            if outcome.status is DownloadStatus.DOWNLOADED:
                report.downloaded += 1
            elif outcome.status in {DownloadStatus.SKIPPED, DownloadStatus.ADOPTED}:
                report.skipped += 1
            else:
                report.failed += 1
            if outcome.path is not None and outcome.status in {
                DownloadStatus.DOWNLOADED, DownloadStatus.ADOPTED, DownloadStatus.SKIPPED,
            }:
                console.print(str(outcome.path), soft_wrap=True)
                if kind == "avatar":
                    report.profile_pic = True
                else:
                    report.banner = True
        report_scrape(report)
        if report.failed:
            raise ValueError("one or more X profile images failed or were blocked")
