"""Offline download behavior: HTTP is supplied by an in-memory MockTransport."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from twitstractormf.downloader import DownloadStatus, download_media
from twitstractormf.models import Media
from twitstractormf.safety import SiteRestriction


def _media(*, video: bool = False, url: str | None = None) -> Media:
    return Media(
        id="post_1", post_id="post", index=1,
        type="video" if video else "image",
        url=url or (
            "https://video.twimg.com/clip.mp4" if video
            else "https://pbs.twimg.com/media/a.jpg"
        ),
        ext="mp4" if video else "jpg",
    )


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)


def test_atomic_download_and_repeated_file_policy(tmp_path: Path):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=b"photo")

    with _client(handler) as client:
        first = download_media(_media(), tmp_path / "photos", client=client)
        assert first.status is DownloadStatus.DOWNLOADED
        assert first.path is not None and first.path.read_bytes() == b"photo"
        assert client.is_closed is False
        assert list((tmp_path / "photos").glob("*.part")) == []
        assert download_media(_media(), tmp_path / "photos", client=client).status is (
            DownloadStatus.ADOPTED
        )
        assert download_media(
            _media(), tmp_path / "photos", client=client, adopt_existing=False
        ).status is DownloadStatus.SKIPPED
        assert len(calls) == 1
        assert download_media(
            _media(), tmp_path / "photos", client=client, overwrite=True
        ).status is DownloadStatus.DOWNLOADED
        assert len(calls) == 2


@pytest.mark.parametrize(
    ("url", "video"),
    [
        ("http://pbs.twimg.com/media/a.jpg", False),
        ("https://pbs.twimg.com.evil.test/a.jpg", False),
        ("https://pbs.twimg.com:444/media/a.jpg", False),
        ("https://video.twimg.com/clip.mp4", False),
        ("https://pbs.twimg.com/thumb.jpg", True),
        ("https://video.twimg.com/clip.mp4#fragment", True),
    ],
)
def test_invalid_url_blocks_without_network_or_file(tmp_path: Path, url: str, video: bool):
    def unexpected(request: httpx.Request) -> httpx.Response:
        raise AssertionError("should not request unverified URL")

    with _client(unexpected) as client:
        result = download_media(_media(video=video, url=url), tmp_path / "output", client=client)
    assert result.status is DownloadStatus.BLOCKED
    assert not (tmp_path / "output").exists()


@pytest.mark.parametrize(
    ("status", "mime"),
    [(302, "video/mp4"), (200, "text/html"), (200, "image/jpeg"), (403, "video/mp4")],
)
def test_unusable_response_does_not_write_video(
    tmp_path: Path, status: int, mime: str
):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status,
            headers={"content-type": mime, "location": "https://video.twimg.com/other.mp4"},
            content=b"not playable",
        )

    with _client(handler) as client:
        outcome = download_media(_media(video=True), tmp_path, client=client)
    assert outcome.status is DownloadStatus.BLOCKED
    assert list(tmp_path.iterdir()) == []


def test_restriction_stops_without_fallback_or_retry(tmp_path: Path):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(429, content=b"rate limited")

    with _client(handler) as client, pytest.raises(SiteRestriction):
        download_media(
            _media(video=True), tmp_path, client=client, stop_on_restriction=True
        )
    assert len(calls) == 1
    assert list(tmp_path.iterdir()) == []


def test_partial_stream_is_removed_and_existing_final_preserved(tmp_path: Path):
    output = tmp_path / "post_1.jpg"
    output.write_bytes(b"previous")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, headers={"content-type": "image/jpeg", "content-length": "10"},
            content=b"short",
        )

    with _client(handler) as client:
        result = download_media(_media(), tmp_path, overwrite=True, client=client)
    assert result.status is DownloadStatus.BLOCKED
    assert output.read_bytes() == b"previous"
    assert list(tmp_path.iterdir()) == [output]


def test_size_limit_removes_temp_file(tmp_path: Path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, headers={"content-type": "image/jpeg"}, content=b"larger-than-limit"
        )

    with _client(handler) as client:
        result = download_media(_media(), tmp_path, client=client, max_bytes=3)
    assert result.status is DownloadStatus.BLOCKED
    assert list(tmp_path.iterdir()) == []


def test_invalid_media_cannot_adopt_existing_file(tmp_path: Path):
    (tmp_path / "post_1.jpg").write_bytes(b"existing")
    result = download_media(
        _media(url="https://pbs.twimg.com.attacker.test/a.jpg"), tmp_path
    )
    assert result.status is DownloadStatus.BLOCKED


def test_video_mp4_and_symlink_or_template_escape(tmp_path: Path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "video/mp4"}, content=b"mp4")

    with _client(handler) as client:
        assert download_media(_media(video=True), tmp_path, client=client).status is (
            DownloadStatus.DOWNLOADED
        )
        assert download_media(
            _media(), tmp_path, template="../escape.jpg", client=client
        ).status is DownloadStatus.BLOCKED
        other = tmp_path / "other"
        other.write_bytes(b"outside")
        (tmp_path / "post_1.jpg").symlink_to(other)
        assert download_media(_media(), tmp_path, client=client).status is (
            DownloadStatus.BLOCKED
        )
        assert other.read_bytes() == b"outside"
