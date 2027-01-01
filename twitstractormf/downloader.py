"""Stable downloader facade for already resolved X media URLs."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path

import httpx

from twitstractormf._backend import CurlClient, build_client
from twitstractormf._internal.download.paths import CONTENT_DIRS as CONTENT_DIRS
from twitstractormf._internal.download.paths import _split_subfolder as _split_subfolder
from twitstractormf._internal.download.transfer import (
    TransferBlocked,
    _check_media,
    transfer_media,
)
from twitstractormf._internal.download.urls import is_valid_media_url as is_valid_media_url
from twitstractormf.archive import ArchiveError, DownloadLedger, ledger_path_for
from twitstractormf.models import Media
from twitstractormf.rate_limit import BatchCooldownLimiter, RequestPacer
from twitstractormf.safety import SiteRestriction

# Default pacing mirrors the CLI defaults; Twitscraper injects its own limiter
# so listing and downloads share the user's configured cooldown values.
_default_download_limiter = BatchCooldownLimiter(
    cooldown_ms=3000, batch_size=100, batch_cooldown_ms=120000, enabled=True
)


class DownloadStatus(Enum):
    DOWNLOADED = "downloaded"
    SKIPPED = "skipped"
    ADOPTED = "adopted"
    BLOCKED = "blocked"
    FAILED = "failed"
    ARCHIVE_ERROR = "archive_error"


@dataclass(frozen=True)
class DownloadOutcome:
    path: Path | None
    status: DownloadStatus


def download_media(
    media: Media,
    dest: str | Path,
    *,
    client: httpx.Client | CurlClient | None = None,
    impersonate: str | None = None,
    template: str | None = None,
    username: str | None = None,
    date_iso: str | None = None,
    subcategory: str = "posts",
    overwrite: bool = False,
    adopt_existing: bool = True,
    stop_on_restriction: bool = False,
    max_bytes: int = 512 * 1024 * 1024,
    archive: bool = False,
    archive_root: str | Path | None = None,
    limiter: BatchCooldownLimiter | None = None,
    pacer: RequestPacer | None = None,
    rate_limit: bool = True,
) -> DownloadOutcome:
    """Download one resolved item; never retry restricted URLs or follow redirects.

    ``dest`` is a directory, not an output filename. When no client is supplied,
    a short-lived client is opened for this transfer using the requested
    backend (httpx by default, curl_cffi when ``impersonate`` is set).
    """
    try:
        _check_media(media)
        filename = media.filename(
            template=template, username=username, date_iso=date_iso,
            subcategory=subcategory,
        )
    except (TransferBlocked, ValueError):
        return DownloadOutcome(None, DownloadStatus.BLOCKED)
    root = Path(dest)
    subfolder = _split_subfolder(media, root, subcategory=subcategory)
    target_dir = root / subfolder if subfolder else root
    out = target_dir / filename
    if out.is_symlink():
        return DownloadOutcome(None, DownloadStatus.BLOCKED)
    ledger: DownloadLedger | None = None
    if archive:
        ledger = DownloadLedger(ledger_path_for(archive_root if archive_root is not None else root))
        try:
            ledger._safe_target(out)
            previously_saved = ledger.existing(media.post_id, media.index)
        except (ArchiveError, OSError):
            return DownloadOutcome(None, DownloadStatus.BLOCKED)
        if previously_saved is not None and not overwrite:
            return DownloadOutcome(previously_saved, DownloadStatus.SKIPPED)
    if out.exists() and not overwrite:
        if not out.is_file():
            return DownloadOutcome(None, DownloadStatus.BLOCKED)
        if ledger is not None and adopt_existing:
            try:
                ledger.record(media.post_id, media.index, out)
            except ArchiveError:
                # File exists but the opt-in ledger did not persist.
                return DownloadOutcome(out, DownloadStatus.ARCHIVE_ERROR)
        return DownloadOutcome(
            out, DownloadStatus.ADOPTED if adopt_existing else DownloadStatus.SKIPPED
        )
    use_limiter = limiter if limiter is not None else _default_download_limiter
    if rate_limit and use_limiter.enabled:
        use_limiter.wait()
    if rate_limit and pacer is not None:
        pacer.wait()
    owned_client = client is None
    if client is None:
        client = build_client(
            impersonate=impersonate,
            timeout=30.0,
            total_timeout=900.0,
        )

    def before_retry() -> None:
        if rate_limit and use_limiter.enabled:
            use_limiter.wait()
        if rate_limit and pacer is not None:
            pacer.wait()

    try:
        written = transfer_media(
            media, out, client=client, stop_on_restriction=stop_on_restriction,
            overwrite=overwrite, max_bytes=max_bytes,
            before_retry=before_retry,
        )
    except SiteRestriction:
        raise
    except (TransferBlocked, ValueError):
        return DownloadOutcome(None, DownloadStatus.BLOCKED)
    except (httpx.HTTPError, OSError):
        return DownloadOutcome(None, DownloadStatus.FAILED)
    finally:
        if rate_limit and pacer is not None:
            pacer.note_external_activity()
        if owned_client:
            client.close()
    if written and rate_limit and use_limiter.enabled:
        use_limiter.increment()
    if ledger is not None and written:
        try:
            ledger.record(media.post_id, media.index, out)
        except ArchiveError:
            # Media was downloaded but the opt-in ledger did not persist.
            return DownloadOutcome(out, DownloadStatus.ARCHIVE_ERROR)
    return DownloadOutcome(
        out, DownloadStatus.DOWNLOADED if written else DownloadStatus.SKIPPED
    )


def download_profile_pic(username: str, dest: str | Path, **kwargs: object) -> DownloadOutcome:
    """Download only after an authorized caller supplies a verified avatar Media.

    Use Twitscraper.download_profile_pic() for browser-based lookup.
    """
    raise NotImplementedError(
        "use Twitscraper.download_profile_pic() with authorized X cookies"
    )


def download_banner(username: str, dest: str | Path, **kwargs: object) -> DownloadOutcome:
    raise NotImplementedError("live X banner downloads are not implemented yet")
