"""CLI run options and orchestration for profile media and posts."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

from twitstractormf._internal.command.auth import load_cli_cookies
from twitstractormf._internal.command.output import console, err_console, report_scrape
from twitstractormf._internal.command.paths import render_dest, validate_directory_template
from twitstractormf._internal.scrape.report import ScrapeReport
from twitstractormf.client import Twitscraper
from twitstractormf.downloader import DownloadOutcome, DownloadStatus
from twitstractormf.models import Media

_PROFILE_MAX_BYTES = 20 * 1024 * 1024
_MAX_CONSECUTIVE_MEDIA_FAILURES = 2
_MEDIA_FAILURE_STOP = "consecutive media failures"
_FAILURE_STATUSES = {
    DownloadStatus.BLOCKED,
    DownloadStatus.FAILED,
    DownloadStatus.ARCHIVE_ERROR,
}


@dataclass(frozen=True)
class RunOptions:
    username: str
    selected: frozenset[str]
    profile_pic_only: bool
    cookies: Path | None
    cookies_from_browser: str | None
    dest: Path
    limit: int | None
    media_limit: int | None
    max_pages: int | None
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





def _count_outcome(report: ScrapeReport, outcome: DownloadOutcome) -> None:
    if outcome.status is DownloadStatus.DOWNLOADED:
        report.downloaded += 1
    elif outcome.status in {DownloadStatus.SKIPPED, DownloadStatus.ADOPTED}:
        report.skipped += 1
    else:
        # BLOCKED, FAILED, ARCHIVE_ERROR
        report.failed += 1


def _print_path(outcome: DownloadOutcome) -> None:
    if outcome.path is not None and outcome.status in {
        DownloadStatus.DOWNLOADED,
        DownloadStatus.ADOPTED,
        DownloadStatus.SKIPPED,
    }:
        console.print(str(outcome.path), soft_wrap=True)


def _run_posts(
    scraper: Twitscraper, options: RunOptions, report: ScrapeReport, remaining: int | None
) -> int | None:
    if options.verbose:
        err_console.print(
            f"listing posts for @{options.username}", soft_wrap=True
        )
    media_type = "image" if options.photos_only else "video" if options.videos_only else None
    # The walker bounds pages independently of the post limit. Fetch the same
    # bounded pages, then apply --limit to eligible posts instead of accidentally
    # selecting a photo-only post for --videos-only.
    if options.photos_only:
        posts = scraper.get_posts(options.username, limit=None, source="photo")
    elif options.videos_only:
        posts = scraper.get_posts(options.username, limit=None, source="video")
    else:
        posts = scraper.get_posts(options.username, limit=options.limit)
    listed = replace(scraper.last_report)
    if media_type is not None:
        posts = [post for post in posts if any(m.type == media_type for m in post.media)]
        if options.limit is not None:
            posts = posts[:options.limit]
        listed.posts = len(posts)
        listed.media = sum(len(post.media) for post in posts)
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

    consecutive_failures = 0
    for post in posts:
        for media in post.media:
            if options.photos_only and media.type != "image":
                report.filtered += 1
                continue
            if options.videos_only and media.type != "video":
                report.filtered += 1
                continue
            if remaining == 0:
                return remaining
            if remaining is not None:
                remaining -= 1
            if options.get_urls:
                console.print(media.url, soft_wrap=True)
                continue
            folder = "videos" if media.type == "video" else "photos"
            dest = render_dest(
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
            consecutive_failures = (
                consecutive_failures + 1 if outcome.status in _FAILURE_STATUSES else 0
            )
            if consecutive_failures >= _MAX_CONSECUTIVE_MEDIA_FAILURES:
                report.truncated = True
                report.stop_reason = _MEDIA_FAILURE_STOP
                return remaining
    return remaining


def _run_profile(
    scraper: Twitscraper, options: RunOptions, report: ScrapeReport, remaining: int | None
) -> int | None:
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
            if remaining == 0:
                break
            console.print(media.url, soft_wrap=True)
            if remaining is not None:
                remaining -= 1
            if kind == "avatar":
                report.profile_pic = True
            else:
                report.banner = True
        return remaining
    dest = render_dest(
        options.dest,
        options.directory_template,
        username=options.username,
        subcategory="profile",
    )
    consecutive_failures = 0
    for kind, media in found:
        if remaining == 0:
            break
        if remaining is not None:
            remaining -= 1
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
        consecutive_failures = (
            consecutive_failures + 1 if outcome.status in _FAILURE_STATUSES else 0
        )
        if consecutive_failures >= _MAX_CONSECUTIVE_MEDIA_FAILURES:
            report.truncated = True
            report.stop_reason = _MEDIA_FAILURE_STOP
            break
        if outcome.path is not None and outcome.status in {
            DownloadStatus.DOWNLOADED,
            DownloadStatus.ADOPTED,
            DownloadStatus.SKIPPED,
        }:
            if kind == "avatar":
                report.profile_pic = True
            else:
                report.banner = True
    return remaining


def execute_scrape(options: RunOptions) -> None:
    """Download selected posts and/or profile assets with one shared session."""
    if options.photos_only and options.videos_only:
        raise ValueError("choose either --photos-only or --videos-only")
    if options.media_limit is not None and options.media_limit < 1:
        raise ValueError("--media-limit must be positive")
    validate_directory_template(
        options.dest, options.directory_template, options.username
    )
    cookies = load_cli_cookies(
        cookies=options.cookies, cookies_from_browser=options.cookies_from_browser
    )
    max_pages_per_source = options.max_pages if options.max_pages is not None else 5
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
        max_pages_per_source=max_pages_per_source,
        verbose=options.verbose,
    ) as scraper:
        report = ScrapeReport()
        remaining = options.media_limit
        if "posts" in options.selected:
            remaining = _run_posts(scraper, options, report, remaining)
        if (
            remaining != 0
            and report.stop_reason != _MEDIA_FAILURE_STOP
            and ("avatar" in options.selected or "banner" in options.selected)
        ):
            _run_profile(scraper, options, report, remaining)
        report_scrape(report)
        if report.failed:
            raise ValueError("one or more X media items failed or were blocked")
        if report.api_error:
            raise ValueError("X timeline listing failed; downloaded results are partial")
