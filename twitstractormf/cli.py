"""Typer entry point; only explicit profile-image selections are live."""

from __future__ import annotations

from pathlib import Path

import typer

from twitstractormf import __version__
from twitstractormf._backend import known_impersonate_targets
from twitstractormf._internal.command.output import err_console
from twitstractormf._internal.command.run import RunOptions, execute_scrape
from twitstractormf._internal.command.selection import parse_target, select_content
from twitstractormf.auth import SUPPORTED_BROWSERS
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
    limit: int | None = typer.Option(None, "--limit", "-l", help="Maximum posts"),
    include: list[str] | None = typer.Option(
        None, "--include", "-i", help="posts, profile (both), avatar, banner (repeatable)"
    ),
    exclude: list[str] | None = typer.Option(
        None, "--exclude", help="posts, profile (both), avatar, banner"
    ),
    photos_only: bool = typer.Option(False, "--photos-only", help="Photos only"),
    videos_only: bool = typer.Option(False, "--videos-only", help="Videos only"),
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
    """Download selected profile images, or reject unfinished post scopes."""
    try:
        username = parse_target(target)
        if impersonate:
            valid = known_impersonate_targets()
            if impersonate not in valid:
                raise ValueError(
                    "unknown --impersonate target; install the antibot extra "
                    "and choose a supported curl_cffi target"
                )
        selected, warn = select_content(
            include, exclude, profile_pic_only=profile_pic_only, profile=profile
        )
        if cookies is not None and cookies_from_browser:
            raise ValueError("choose either --cookies or --cookies-from-browser")
        if cookies_from_browser and cookies_from_browser.lower() not in SUPPORTED_BROWSERS:
            raise ValueError("unsupported --cookies-from-browser source")
        if cookies is not None and not cookies.is_file():
            raise ValueError("--cookies must name an existing Netscape cookies file")
        if limit is not None and limit < 1:
            raise ValueError("--limit must be positive")
        if cooldown < 0 or batch_cooldown < 0 or rps <= 0:
            raise ValueError("cooldown must be nonnegative and --rps must be positive")
        if warn:
            err_console.print(
                "warning — --include takes precedence over --profile and --profile-pic-only"
            )
        execute_scrape(
            RunOptions(
                username=username,
                selected=frozenset(selected),
                profile_pic_only=profile_pic_only and include is None and not profile,
                cookies=cookies,
                cookies_from_browser=cookies_from_browser.lower() if cookies_from_browser else None,
                dest=dest,
                limit=limit,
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
    except (ValueError, NotImplementedError) as exc:
        err_console.print(f"error — {exc}", soft_wrap=True)
        raise typer.Exit(1) from exc
    except SiteRestriction:
        err_console.print("error — X session was restricted; stopped without retry", soft_wrap=True)
        raise typer.Exit(1) from None


if __name__ == "__main__":
    app()
