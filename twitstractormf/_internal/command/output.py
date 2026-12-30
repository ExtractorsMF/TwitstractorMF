"""Machine-readable output belongs to stdout; all diagnostics to stderr."""

from __future__ import annotations

from rich.console import Console

from twitstractormf._internal.scrape.report import ScrapeReport

console = Console(soft_wrap=True)
err_console = Console(stderr=True, soft_wrap=True)


def report_scrape(report: ScrapeReport) -> None:
    err_console.print(
        "summary — "
        f"posts: {report.posts} | media: {report.media} | "
        f"downloaded: {report.downloaded} | skipped: {report.skipped} | "
        f"failed: {report.failed} | filtered: {report.filtered} | "
        f"profile pic: {int(report.profile_pic)} | banner: {int(report.banner)}",
        soft_wrap=True,
    )
    if report.unresolved:
        err_console.print(
            f"warning — {report.unresolved} media item(s) have no verified downloadable URL",
            soft_wrap=True,
        )
    if report.api_error:
        err_console.print(
            "warning — X timeline request or response failed; only partial results "
            "were processed",
            soft_wrap=True,
        )
    if report.truncated:
        err_console.print(
            f"warning — profile coverage is uncertain ({report.stop_reason or 'unknown reason'})",
            soft_wrap=True,
        )
