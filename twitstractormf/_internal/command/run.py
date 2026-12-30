"""CLI run options and orchestration for profile media and posts."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

from twitstractormf._internal.command.output import console, err_console, report_scrape
from twitstractormf._internal.scrape.report import ScrapeReport
from twitstractormf.auth import load_from_browser
from twitstractormf.client import Twitscraper
from twitstractormf.downloader import DownloadOutcome, DownloadStatus
from twitstractormf.models import Media
from twitstractormf.template import render_directory

_PROFILE_MAX_BYTES = 20 * 1024 * 1024


@dataclass(frozen=True)
class RunOptions:
    username: str
    selected: frozenset[str]
    profile_pic_only: bool
    cookies: Path | None
    cookies_from_browser: str | None
    dest: Path
    limit: int | None
    max_pages: int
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


def _render_dest(
    base: Path,
    template: str | None,
    *,
    username: str,
    subcategory: str,
) -> Path:
    if not template:
        return base
    relative = render_directory(
        template,
        username=username,
        category="twitter",
        subcategory=subcategory,
    )
    dest = base / relative
    if not dest.resolve().is_relative_to(base.resolve()):
        raise ValueError("--directory-template resolves outside --dest")
    return dest


def _validate_directory_template(base: Path, template: str | None, username: str) -> None:
    # Validate before cookies/browser/network so a broken template cannot waste
    # an authenticated page visit.
    _render_dest(base, template, username=username, subcategory="posts")


def _count_outcome(report: ScrapeReport, outcome: DownloadOutcome) -> None:
    if outcome.status is DownloadStatus.DOWNLOADED:
        report.downloaded += 1
    elif outcome.status in {DownloadStatus.SKIPPED, DownloadStatus.ADOPTED}:
        report.skipped += 1
    else:
        report.failed += 1


def _print_path(outcome: DownloadOutcome) -> None:
    if outcome.path is not None and outcome.status in {
        DownloadStatus.DOWNLOADED,
        DownloadStatus.ADOPTED,
        DownloadStatus.SKIPPED,
    }:
        console.print(str(outcome.path), soft_wrap=True)


def _run_posts(
    scraper: Twitscraper, options: RunOptions, report: ScrapeReport
) -> None:
    if options.verbose:
        err_console.print(
            f"listing posts for @{options.username}", soft_wrap=True
        )
    posts = scraper.get_posts(options.username, limit=options.limit)
    listed = replace(scraper.last_report)
    if options.verbose:
        err_console.print(
            f"listed {listed.posts} post(s) across {listed.pages_fetched} page(s)",
            soft_wrap=True,
        )
    report.posts = listed.posts
    report.media = listed.media
    report.pages_fetched = listed.pages_fetched
    report.excluded = listed.excluded
    report.unresolved = listed.unresolved
    report.truncated = listed.truncated
    report.stop_reason = listed.stop_reason
    report.api_error = listed.api_error

    for post in posts:
        for media in post.media:
            if options.photos_only and media.type != "image":
                report.filtered += 1
                continue
            if options.videos_only and media.type != "video":
                report.filtered += 1
                continue
            if options.get_urls:
                console.print(media.url, soft_wrap=True)
                continue
            folder = "videos" if media.type == "video" else "photos"
            dest = _render_dest(
                options.dest,
                options.directory_template,
                username=options.username,
                subcategory=folder,
            )
            outcome = scraper.download(
                media,
                dest,
                template=options.filename_template,
                username=options.username,
                date_iso=post.datetime_iso,
                subcategory=folder,
                overwrite=options.overwrite,
                adopt_existing=options.adopt_existing,
                archive_root=options.dest,
            )
            _count_outcome(report, outcome)
            _print_path(outcome)


def _run_profile(
    scraper: Twitscraper, options: RunOptions, report: ScrapeReport
) -> None:
    want_avatar = "avatar" in options.selected
    want_banner = "banner" in options.selected
    if options.verbose:
        err_console.print(
            f"resolving profile assets for @{options.username}", soft_wrap=True
        )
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
    report.media += len(found)
    if options.get_urls:
        for kind, media in found:
            console.print(media.url, soft_wrap=True)
            if kind == "avatar":
                report.profile_pic = True
            else:
                report.banner = True
        return
    dest = _render_dest(
        options.dest,
        options.directory_template,
        username=options.username,
        subcategory="profile",
    )
    for kind, media in found:
        outcome = scraper.download(
            media,
            dest,
            template=options.filename_template,
            username=options.username,
            subcategory="profile",
            overwrite=options.overwrite,
            adopt_existing=options.adopt_existing,
            archive_root=options.dest,
            max_bytes=_PROFILE_MAX_BYTES,
        )
        _count_outcome(report, outcome)
        _print_path(outcome)
        if outcome.path is not None and outcome.status in {
            DownloadStatus.DOWNLOADED,
            DownloadStatus.ADOPTED,
            DownloadStatus.SKIPPED,
        }:
            if kind == "avatar":
                report.profile_pic = True
            else:
                report.banner = True


def execute_scrape(options: RunOptions) -> None:
    """Download selected posts and/or profile assets with one shared session."""
    if options.photos_only and options.videos_only:
        raise ValueError("choose either --photos-only or --videos-only")
    _validate_directory_template(
        options.dest, options.directory_template, options.username
    )
    cookies = (
        load_from_browser(options.cookies_from_browser)
        if options.cookies_from_browser is not None else options.cookies
    )
    if cookies is None:
        raise ValueError("X access requires --cookies or --cookies-from-browser")
    with Twitscraper(
        cookies=cookies,
        impersonate=options.impersonate,
        timeout=15.0,
        rate_limit=options.rate_limit,
        cooldown_ms=options.cooldown_ms,
        cooldown_after_100_ms=options.batch_cooldown_ms,
        rps=options.rps,
        archive=options.archive,
        stop_on_restriction=options.stop_on_restriction,
        max_pages_per_source=options.max_pages,
    ) as scraper:
        report = ScrapeReport()
        if "posts" in options.selected:
            _run_posts(scraper, options, report)
        if "avatar" in options.selected or "banner" in options.selected:
            _run_profile(scraper, options, report)
        report_scrape(report)
        if report.failed:
            raise ValueError("one or more X media items failed or were blocked")
