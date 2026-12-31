"""Typer entry point for profile media and bounded post extraction."""

from __future__ import annotations

from pathlib import Path

import typer

from twitstractormf import __version__
from twitstractormf._backend import validate_impersonate_target
from twitstractormf._internal.command.auth import validate_cookie_source
from twitstractormf._internal.command.output import err_console
from twitstractormf._internal.command.run import RunOptions, execute_scrape
from twitstractormf._internal.command.selection import parse_target, select_content
from twitstractormf._internal.scrape.discovery import DiscoveryIncomplete
from twitstractormf._internal.scrape.transport import XRequestError
from twitstractormf.safety import SiteRestriction

app = typer.Typer(add_completion=False, help="twitstractormf — Twitter/X media extractor")


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"twitstractormf {__version__}")
        raise typer.Exit()


@app.command()
def main(
    target: str = typer.Argument(..., help="X profile URL or @username"),
    version: bool = typer.Option(
        False, "--version", callback=_version_callback, is_eager=True,
        help="Show the installed version and exit",
    ),
    cookies: Path | None = typer.Option(None, "--cookies", "-c", help="Netscape cookies.txt"),
    cookies_from_browser: str | None = typer.Option(
        None, "--cookies-from-browser", help="Use an X session from a supported browser"
    ),
    dest: Path = typer.Option(Path("./dl"), "--dest", "-d", help="Output directory"),
    limit: int | None = typer.Option(None, "--limit", "-l", help="Maximum posts (not files)"),
    media_limit: int | None = typer.Option(
        None, "--media-limit", help="Maximum selected media items to process (including skips)"
    ),
    max_pages: int | None = typer.Option(
        None, "--max-pages", help="Maximum timeline pages per source (photo/video), 1-5"
    ),
    include: list[str] | None = typer.Option(
        None, "--include", "-i", help="posts, profile (both), avatar, banner (repeatable)"
    ),
    exclude: list[str] | None = typer.Option(
        None, "--exclude", help="posts, profile (both), avatar, banner"
    ),
    photos_only: bool = typer.Option(False, "--photos-only", help="Post photos only"),
    videos_only: bool = typer.Option(False, "--videos-only", help="Post videos only"),
    profile: bool = typer.Option(False, "--profile", help="Avatar and banner only"),
    profile_pic_only: bool = typer.Option(False, "--profile-pic-only", help="Avatar only"),
    filename_template: str | None = typer.Option(None, "--filename-template"),
    directory_template: str | None = typer.Option(None, "--directory-template"),
    overwrite: bool = typer.Option(False, "--overwrite"),
    archive: bool = typer.Option(False, "--archive"),
    no_adopt_existing: bool = typer.Option(False, "--no-adopt-existing"),
    get_urls: bool = typer.Option(False, "--get-urls", help="URL-only dry run"),
    cooldown: int = typer.Option(3000, "--cooldown", help="Cooldown between downloads in ms"),
    batch_cooldown: int = typer.Option(120000, "--batch-cooldown"),
    rps: float = typer.Option(0.25, "--rps"),
    no_rate_limit: bool = typer.Option(False, "--no-rate-limit"),
    impersonate: str | None = typer.Option(None, "--impersonate"),
    stop_on_restriction: bool = typer.Option(False, "--stop-on-restriction"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Download selected posts and profile images from an X account."""
    try:
        username = parse_target(target)
        if impersonate is not None:
            validate_impersonate_target(impersonate)
        selected, warn = select_content(
            include, exclude, profile_pic_only=profile_pic_only, profile=profile,
            photos_only=photos_only, videos_only=videos_only,
        )
        browser = validate_cookie_source(
            cookies=cookies, cookies_from_browser=cookies_from_browser
        )
        if limit is not None and limit < 1:
            raise ValueError("--limit must be positive")
        if media_limit is not None and media_limit < 1:
            raise ValueError("--media-limit must be positive")
        if max_pages is not None and not 1 <= max_pages <= 5:
            raise ValueError("--max-pages must be between 1 and 5")
        if cooldown < 0 or batch_cooldown < 0 or rps <= 0:
            raise ValueError("cooldown must be nonnegative and --rps must be positive")
        if warn:
            if photos_only or videos_only:
                err_console.print(
                    "warning — --include controls content scope; --photos-only/--videos-only "
                    "still filter post media"
                )
            else:
                err_console.print(
                    "warning — --include takes precedence over --profile and --profile-pic-only"
                )
        execute_scrape(
            RunOptions(
                username=username,
                selected=frozenset(selected),
                profile_pic_only=profile_pic_only and include is None and not profile,
                cookies=cookies,
                cookies_from_browser=browser,
                dest=dest,
                limit=limit,
                media_limit=media_limit,
                max_pages=max_pages,
                photos_only=photos_only,
                videos_only=videos_only,
                filename_template=filename_template,
                directory_template=directory_template,
                overwrite=overwrite,
                archive=archive,
                adopt_existing=not no_adopt_existing,
                get_urls=get_urls,
                cooldown_ms=cooldown,
                batch_cooldown_ms=batch_cooldown,
                rps=rps,
                rate_limit=not no_rate_limit,
                impersonate=impersonate,
                stop_on_restriction=stop_on_restriction,
                verbose=verbose,
            )
        )
    except (ValueError, NotImplementedError, XRequestError, DiscoveryIncomplete) as exc:
        err_console.print(f"error — {exc}", soft_wrap=True)
        raise typer.Exit(1) from exc
    except SiteRestriction:
        err_console.print("error — X session was restricted; stopped without retry", soft_wrap=True)
        raise typer.Exit(1) from None


if __name__ == "__main__":
    app()
