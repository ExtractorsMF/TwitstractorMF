"""Regression: avatar and banner always land in a single profile/ directory."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from twitstractormf._internal.download.paths import _split_subfolder
from twitstractormf._internal.scrape.avatar import avatar_media, banner_media
from twitstractormf.archive import DownloadLedger, ledger_path_for
from twitstractormf.downloader import DownloadStatus, download_media
from twitstractormf.models import Media

AVATAR = "https://pbs.twimg.com/profile_images/123/avatar_200x200.jpg"
BANNER = "https://pbs.twimg.com/profile_banners/42/987/600x200"


def _client() -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, headers={"content-type": "image/jpeg"}, content=b"\xff\xd8fake"
        )

    return httpx.Client(transport=httpx.MockTransport(handler))


def _post() -> Media:
    return Media(
        id="post_1", post_id="post", index=1, type="image",
        ext="jpg", url="https://pbs.twimg.com/media/a.jpg",
    )


@pytest.mark.parametrize(
    "media",
    [avatar_media(AVATAR, "demo"), banner_media(BANNER, "demo", "image/jpeg")],
)
def test_profile_assets_go_to_profile_unless_already_there(media: Media):
    assert _split_subfolder(media, Path("/dl")) == "profile"
    assert _split_subfolder(media, Path("/dl/profile")) is None
    assert _split_subfolder(_post(), Path("/dl")) == "photos"
    assert _split_subfolder(_post(), Path("/dl/photos")) is None
    video = _post().model_copy(update={"type": "video", "ext": "mp4"})
    assert _split_subfolder(video, Path("/dl")) == "videos"
    assert _split_subfolder(video, Path("/dl/videos")) is None


def test_plain_dest_downloads_avatar_and_banner_into_profile(tmp_path: Path):
    with _client() as client:
        avatar = download_media(avatar_media(AVATAR, "demo"), tmp_path, client=client)
        banner = download_media(
            banner_media(BANNER, "demo", "image/jpeg"), tmp_path, client=client
        )
    assert avatar.path == tmp_path / "profile" / "demo_123.jpg"
    assert banner.path == tmp_path / "profile" / "demo_banner_987.jpg"
    assert avatar.status is DownloadStatus.DOWNLOADED
    assert banner.status is DownloadStatus.DOWNLOADED


def test_existing_profile_dest_is_not_nested_twice(tmp_path: Path):
    dest = tmp_path / "profile"
    with _client() as client:
        avatar = download_media(avatar_media(AVATAR, "demo"), dest, client=client)
        banner = download_media(
            banner_media(BANNER, "demo", "image/jpeg"), dest, client=client
        )
    assert avatar.path == dest / "demo_123.jpg"
    assert banner.path == dest / "demo_banner_987.jpg"
    assert not (dest / "profile").exists()


def test_facade_profile_downloads_use_profile_folder(monkeypatch, tmp_path: Path):
    from twitstractormf.client import Twitscraper

    monkeypatch.setattr(
        "twitstractormf._internal.scrape.listing.discover_profile",
        lambda username, jar, *, avatar, banner, **kwargs: (
            avatar_media(AVATAR, username) if avatar else None,
            banner_media(BANNER, username, "image/jpeg") if banner else None,
        ),
    )
    scraper = Twitscraper(cookies={"auth_token": "synthetic"})
    with _client() as client:
        avatar = scraper.download_profile_pic("demo", tmp_path, client=client)
        banner = scraper.download_banner("demo", tmp_path, client=client)
    assert avatar.path == tmp_path / "profile" / "demo_123.jpg"
    assert banner.path == tmp_path / "profile" / "demo_banner_987.jpg"


def test_archive_ledger_stays_under_dest_root(tmp_path: Path):
    with _client() as client:
        avatar = download_media(
            avatar_media(AVATAR, "demo"), tmp_path, client=client, archive=True
        )
        banner = download_media(
            banner_media(BANNER, "demo", "image/jpeg"), tmp_path,
            client=client, archive=True,
        )
    assert avatar.path is not None and banner.path is not None
    assert avatar.path.parent == tmp_path / "profile"
    assert banner.path.parent == tmp_path / "profile"
    assert ledger_path_for(tmp_path).is_file()
    assert not (tmp_path / "profile" / ".archive").exists()
    ledger = DownloadLedger(ledger_path_for(tmp_path))
    assert ledger.existing("demo_123", 1) == avatar.path
    assert ledger.existing("demo_banner_987", 1) == banner.path
