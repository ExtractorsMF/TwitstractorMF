"""Archive tests use synthetic IDs and a memory-backed HTTP transport."""

from __future__ import annotations

import json
from pathlib import Path

import httpx

from twitstractormf.archive import ArchiveError, DownloadLedger, ledger_path_for
from twitstractormf.client import Twitscraper
from twitstractormf.downloader import DownloadOutcome, DownloadStatus, download_media
from twitstractormf.models import Media


def _media(*, index: int = 1) -> Media:
    return Media(
        id=f"post_{index}", post_id="post", index=index, type="image",
        ext="jpg", url="https://pbs.twimg.com/media/synthetic.jpg",
    )


def test_opt_in_and_filename_changes_keep_one_download(tmp_path: Path):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=b"image")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        default = download_media(_media(), tmp_path / "photos", client=client)
        assert default.status is DownloadStatus.DOWNLOADED
        assert not ledger_path_for(tmp_path).exists()
        # One common ledger under the root, not in each media subdirectory.
        first = download_media(
            _media(), tmp_path / "photos", archive=True, archive_root=tmp_path,
            client=client, adopt_existing=True,
        )
        assert first.status is DownloadStatus.ADOPTED
        assert ledger_path_for(tmp_path).is_file()
        second = download_media(
            _media(), tmp_path / "videos", archive=True, archive_root=tmp_path,
            client=client, template="{post_id}_{num:02d}.jpg",
        )
        assert second.status is DownloadStatus.SKIPPED
        assert second.path == default.path
        assert len(calls) == 1
    assert len(ledger_path_for(tmp_path).read_text().splitlines()) == 1
    record = json.loads(ledger_path_for(tmp_path).read_text().splitlines()[0])
    assert (record["post_id"], record["index"], record["path"]) == (
        "post", 1, "photos/post_01.jpg"
    )


def test_different_carousel_index_and_deleted_file(tmp_path: Path):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=b"ok")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        first = download_media(_media(), tmp_path, archive=True, client=client)
        assert first.path is not None
        second = download_media(_media(index=2), tmp_path, archive=True, client=client)
        assert second.status is DownloadStatus.DOWNLOADED
        assert len(calls) == 2
        first.path.unlink()
        third = download_media(_media(), tmp_path, archive=True, client=client)
        assert third.status is DownloadStatus.DOWNLOADED
        assert len(calls) == 3
    ledger = DownloadLedger(ledger_path_for(tmp_path))
    assert ledger.existing("post", 1) == first.path
    assert ledger.existing("post", 2) == second.path


def test_archive_blocks_symlink_and_escape_before_network(tmp_path: Path):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=b"ok")

    (tmp_path / ".archive").symlink_to(tmp_path / "elsewhere")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = download_media(_media(), tmp_path, archive=True, client=client)
        assert result.status is DownloadStatus.BLOCKED
        outside = tmp_path.parent / "outside-output"
        assert download_media(
            _media(), outside, archive=True, archive_root=tmp_path, client=client
        ).status is DownloadStatus.BLOCKED
    assert not calls


def test_malformed_lines_never_certify_downloads(tmp_path: Path):
    file = ledger_path_for(tmp_path)
    file.parent.mkdir()
    file.write_text(
        '{"post_id":"post","index":1,"path":"../../outside"}\n'
        '{"post_id":"post","index":2,"path":"photos/a.jpg"}\n'
        "garbage\n",
        encoding="utf-8",
    )
    ledger = DownloadLedger(file)
    assert ledger.existing("post", 1) is None
    assert ledger.existing("post", 2) is None


def test_scraper_uses_archive_and_safe_mode_defaults(tmp_path: Path):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=b"ok")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with Twitscraper(archive=True, stop_on_restriction=True) as scraper:
            result = scraper.download(_media(), tmp_path, client=client)
        assert result.status is DownloadStatus.DOWNLOADED
        assert ledger_path_for(tmp_path).exists()

def test_archive_error_when_downloaded_file_cannot_be_recorded(tmp_path: Path, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=b"image")

    def fail_record(self, post_id: str, index: int, path: str | Path) -> None:
        raise ArchiveError("cannot write archive ledger")

    monkeypatch.setattr(DownloadLedger, "record", fail_record)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        outcome = download_media(_media(), tmp_path, archive=True, client=client)

    assert outcome.status is DownloadStatus.ARCHIVE_ERROR
    assert outcome.path is not None
    assert outcome.path.is_file()


def test_archive_error_when_adopted_file_cannot_be_recorded(tmp_path: Path, monkeypatch):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=b"image")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        first = download_media(_media(), tmp_path, client=client)
        assert first.status is DownloadStatus.DOWNLOADED
        assert first.path is not None

        def fail_record(self, post_id: str, index: int, path: str | Path) -> None:
            raise ArchiveError("cannot write archive ledger")

        monkeypatch.setattr(DownloadLedger, "record", fail_record)
        outcome = download_media(
            _media(), tmp_path, archive=True, adopt_existing=True, client=client
        )

    assert outcome.status is DownloadStatus.ARCHIVE_ERROR
    assert outcome.path == first.path
    assert outcome.path.is_file()
    assert len(calls) == 1

def test_run_profile_counts_archive_error_as_consecutive_failure(tmp_path: Path, monkeypatch):
    from twitstractormf._internal.command.run import RunOptions, _run_profile
    from twitstractormf._internal.scrape.report import ScrapeReport

    options = RunOptions(
        username="user",
        selected=frozenset({"avatar", "banner"}),
        profile_pic_only=False,
        cookies=None,
        cookies_from_browser=None,
        dest=tmp_path,
        limit=None,
        media_limit=None,
        max_pages=None,
        photos_only=False,
        videos_only=False,
        filename_template=None,
        directory_template=None,
        overwrite=False,
        archive=True,
        adopt_existing=True,
        get_urls=False,
        cooldown_ms=0,
        batch_cooldown_ms=0,
        rps=1.0,
        rate_limit=False,
        impersonate=None,
        stop_on_restriction=False,
        verbose=False,
    )
    avatar = Media(
        id="user_1_profile", post_id="user_1_profile", index=1, type="image",
        url="https://pbs.twimg.com/profile_images/1/photo.jpg", ext="jpg",
    )
    banner = Media(
        id="user_1_banner", post_id="user_1_banner", index=1, type="image",
        url="https://pbs.twimg.com/profile_banners/1/2/1500x500", ext="jpg",
    )
    scraper = Twitscraper(cookies={"auth_token": "synthetic"})
    monkeypatch.setattr(
        scraper,
        "get_profile",
        lambda *a, **k: type("P", (), {
            "profile_pic_media": avatar,
            "banner_media": banner,
        })(),
    )
    monkeypatch.setattr(
        scraper,
        "download",
        lambda *a, **k: DownloadOutcome(tmp_path / "x.jpg", DownloadStatus.ARCHIVE_ERROR),
    )
    report = ScrapeReport()
    _run_profile(scraper, options, report, remaining=None)
    assert report.failed == 2
    assert report.stop_reason == "consecutive media failures"
