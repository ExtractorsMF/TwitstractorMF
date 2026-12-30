"""Post CLI/API downloads: synthetic posts, mocked HTTP, no live X traffic."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from twitstractormf._internal.scrape.avatar import avatar_media, banner_media
from twitstractormf.api import ScrapeReport
from twitstractormf.archive import ledger_path_for
from twitstractormf.cli import app
from twitstractormf.client import Twitscraper
from twitstractormf.downloader import DownloadStatus
from twitstractormf.models import Media, Post, Profile

AVATAR = "https://pbs.twimg.com/profile_images/123/avatar_200x200.jpg"
BANNER = "https://pbs.twimg.com/profile_banners/42/987/600x200"


def _cookies(tmp_path: Path) -> Path:
    path = tmp_path / "cookies.txt"
    path.write_text(".x.com\tTRUE\t/\tTRUE\t0\tauth_token\tsynthetic\n", encoding="utf-8")
    return path


def _image(post_id: str = "postA", index: int = 1, media_id: str = "m1") -> Media:
    return Media(
        id=post_id if index == 1 else f"{post_id}_{index}",
        post_id=post_id,
        index=index,
        type="image",
        url="https://pbs.twimg.com/media/a.jpg",
        ext="jpg",
        file_id=media_id,
    )


def _video(post_id: str = "postA", index: int = 2, media_id: str = "m2") -> Media:
    return Media(
        id=f"{post_id}_{index}",
        post_id=post_id,
        index=index,
        type="video",
        url="https://video.twimg.com/v.mp4",
        ext="mp4",
        file_id=media_id,
    )


def _mixed_post(
    post_id: str = "postA", *, date_iso: str | None = None
) -> Post:
    return Post(
        id=post_id,
        permalink=f"https://x.com/demo/status/{post_id}",
        username="demo",
        datetime_iso=date_iso,
        media=[_image(post_id), _video(post_id)],
    )


def _mock_http(monkeypatch, calls: list[str]) -> None:
    real_client = httpx.Client

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.path.endswith(".mp4"):
            return httpx.Response(
                200, headers={"content-type": "video/mp4"}, content=b"synthetic-mp4"
            )
        return httpx.Response(
            200, headers={"content-type": "image/jpeg"}, content=b"\xff\xd8synthetic"
        )

    def factory(**kwargs):
        return real_client(transport=httpx.MockTransport(handler))

    monkeypatch.setattr("twitstractormf.client.httpx.Client", factory)


def _fake_posts(monkeypatch, posts: list[Post]) -> None:
    def fake_get_posts(self, username, *, limit=None):
        self.api.last_report = ScrapeReport(
            posts=len(posts),
            media=sum(len(post.media) for post in posts),
            pages_fetched=2,
        )
        return posts

    monkeypatch.setattr(Twitscraper, "get_posts", fake_get_posts)


def test_cli_downloads_posts_into_photos_and_videos(monkeypatch, tmp_path: Path):
    calls: list[str] = []
    _mock_http(monkeypatch, calls)
    _fake_posts(monkeypatch, [_mixed_post()])
    dest = tmp_path / "dl"
    result = CliRunner().invoke(
        app, [
            "demo", "--include", "posts", "--cookies", str(_cookies(tmp_path)),
            "--dest", str(dest), "--no-rate-limit",
        ]
    )
    assert result.exit_code == 0, result.stderr
    assert result.stdout.splitlines() == [
        str(dest / "photos" / "postA.jpg"),
        str(dest / "videos" / "postA_2.mp4"),
    ]
    assert (dest / "photos" / "postA.jpg").is_file()
    assert (dest / "videos" / "postA_2.mp4").is_file()
    assert "summary — posts: 1 | media: 2 | downloaded: 2" in result.stderr
    assert len(calls) == 2
    assert not ledger_path_for(dest).exists()


def test_cli_archive_template_and_directory_subcategory(monkeypatch, tmp_path: Path):
    calls: list[str] = []
    _mock_http(monkeypatch, calls)
    _fake_posts(monkeypatch, [_mixed_post("postB", date_iso="2024-01-02T03:04:05+00:00")])
    dest = tmp_path / "dl"
    base = [
        "demo", "--include", "posts", "--cookies", str(_cookies(tmp_path)),
        "--dest", str(dest), "--no-rate-limit", "--archive",
        "--directory-template", "{scrapmf_root}/{category}/{username}/{subcategory}",
    ]
    first = CliRunner().invoke(
        app, [*base, "--filename-template", "{date:%Y-%m-%d}_{post_id}_{num:02d}.{extension}"]
    )
    assert first.exit_code == 0, first.stderr
    photo = dest / "default" / "twitter" / "demo" / "photos" / "2024-01-02_postB_01.jpg"
    video = dest / "default" / "twitter" / "demo" / "videos" / "2024-01-02_postB_02.mp4"
    assert first.stdout.splitlines() == [str(photo), str(video)]
    assert photo.is_file() and video.is_file()
    assert not (photo.parent / "photos").exists()
    assert ledger_path_for(dest).is_file()
    assert not (dest / "default" / ".archive").exists()
    assert len(calls) == 2

    second = CliRunner().invoke(
        app, [*base, "--filename-template", "renamed_{post_id}_{num}.{extension}"]
    )
    assert second.exit_code == 0, second.stderr
    assert second.stdout.splitlines() == [str(photo), str(video)]
    assert "downloaded: 0 | skipped: 2" in second.stderr
    assert len(calls) == 2


@pytest.mark.parametrize(
    ("flag", "folder", "filename"),
    [("--photos-only", "photos", "postA.jpg"), ("--videos-only", "videos", "postA_2.mp4")],
)
def test_cli_media_type_filters_skip_unselected_media(
    monkeypatch, tmp_path: Path, flag: str, folder: str, filename: str
):
    calls: list[str] = []
    _mock_http(monkeypatch, calls)
    _fake_posts(monkeypatch, [_mixed_post()])
    dest = tmp_path / "dl"
    result = CliRunner().invoke(
        app, [
            "demo", "--include", "posts", flag, "--cookies", str(_cookies(tmp_path)),
            "--dest", str(dest), "--no-rate-limit",
        ]
    )
    assert result.exit_code == 0, result.stderr
    assert result.stdout.splitlines() == [str(dest / folder / filename)]
    assert (dest / folder / filename).is_file()
    assert len(calls) == 1
    assert "filtered: 1" in result.stderr


def test_cli_rejects_contradictory_media_filters_before_network(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(Twitscraper, "get_posts", lambda *args, **kwargs: pytest.fail("network"))
    result = CliRunner().invoke(
        app, [
            "demo", "--photos-only", "--videos-only", "--cookies", str(_cookies(tmp_path)),
            "--dest", str(tmp_path / "dl"),
        ]
    )
    assert result.exit_code == 1
    assert "choose either --photos-only or --videos-only" in result.stderr
    assert not (tmp_path / "dl").exists()


def test_cli_posts_get_urls_filters_without_download_or_directories(
    monkeypatch, tmp_path: Path
):
    _fake_posts(monkeypatch, [_mixed_post()])
    monkeypatch.setattr(
        Twitscraper, "download", lambda *args, **kwargs: pytest.fail("download attempted")
    )
    dest = tmp_path / "dl"
    result = CliRunner().invoke(
        app, [
            "demo", "--include", "posts", "--get-urls", "--photos-only",
            "--cookies", str(_cookies(tmp_path)), "--dest", str(dest),
            "--directory-template", "{scrapmf_root}/{category}/{username}/{subcategory}",
        ]
    )
    assert result.exit_code == 0, result.stderr
    assert result.stdout.splitlines() == ["https://pbs.twimg.com/media/a.jpg"]
    assert "filtered: 1" in result.stderr
    assert not dest.exists()


def test_cli_posts_page_captured_before_profile_report_overwrites_it(
    monkeypatch, tmp_path: Path
):
    calls: list[str] = []
    _mock_http(monkeypatch, calls)
    _fake_posts(monkeypatch, [Post(
        id="postC", permalink="https://x.com/demo/status/postC", username="demo",
        media=[_image("postC")],
    )])

    def fake_profile(self, username, *, include_avatar=True, include_banner=True):
        self.api.last_report = ScrapeReport(profile_pic=True, banner=True)
        avatar = avatar_media(AVATAR, username) if include_avatar else None
        banner = banner_media(BANNER, username, "image/jpeg") if include_banner else None
        return Profile(
            username=username,
            profile_pic_url=avatar.url if avatar else None,
            profile_pic_media=avatar,
            banner_url=banner.url if banner else None,
            banner_media=banner,
        )

    monkeypatch.setattr(Twitscraper, "get_profile", fake_profile)
    dest = tmp_path / "dl"
    result = CliRunner().invoke(
        app, [
            "demo", "--include", "posts,profile", "--cookies", str(_cookies(tmp_path)),
            "--dest", str(dest), "--no-rate-limit",
        ]
    )
    assert result.exit_code == 0, result.stderr
    assert result.stdout.splitlines() == [
        str(dest / "photos" / "postC.jpg"),
        str(dest / "profile" / "demo_123.jpg"),
        str(dest / "profile" / "demo_banner_987.jpg"),
    ]
    assert "posts: 1 | media: 3 | downloaded: 3" in result.stderr
    assert "profile pic: 1 | banner: 1" in result.stderr
    assert len(calls) == 3


def test_cli_verbose_progress_goes_to_stderr_only(monkeypatch, tmp_path: Path):
    _fake_posts(monkeypatch, [_mixed_post()])
    monkeypatch.setattr(
        Twitscraper, "download", lambda *args, **kwargs: pytest.fail("download attempted")
    )
    result = CliRunner().invoke(
        app, [
            "demo", "--include", "posts", "--get-urls", "--verbose",
            "--cookies", str(_cookies(tmp_path)), "--dest", str(tmp_path / "dl"),
        ]
    )
    assert result.exit_code == 0, result.stderr
    assert result.stdout.splitlines() == [
        "https://pbs.twimg.com/media/a.jpg", "https://video.twimg.com/v.mp4",
    ]
    assert "listing posts for @demo" in result.stderr
    assert "listed 1 post(s) across 2 page(s)" in result.stderr
    assert not (tmp_path / "dl").exists()


def test_scraper_download_uses_configured_limiter(monkeypatch, tmp_path: Path):
    calls: list[str] = []

    class RecordingLimiter:
        enabled = True

        def wait(self) -> None:
            calls.append("wait")

        def increment(self) -> None:
            calls.append("increment")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, headers={"content-type": "image/jpeg"}, content=b"\xff\xd8photo"
        )

    real_client = httpx.Client

    def factory(**kwargs):
        return real_client(transport=httpx.MockTransport(handler))

    monkeypatch.setattr("twitstractormf.client.httpx.Client", factory)
    scraper = Twitscraper(cookies={"auth_token": "synthetic"}, cooldown_ms=123)
    scraper.download_limiter = RecordingLimiter()  # type: ignore[assignment]
    outcome = scraper.download(_image("postE"), tmp_path)
    assert outcome.status is DownloadStatus.DOWNLOADED
    assert calls == ["wait", "increment"]
    assert scraper.api.rate_limit is not None


def test_download_many_separates_posts_without_network(tmp_path: Path):
    def handler(request: httpx.Request) -> httpx.Response:
        mime = "video/mp4" if request.url.path.endswith(".mp4") else "image/jpeg"
        return httpx.Response(200, headers={"content-type": mime}, content=b"data")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with Twitscraper(cookies={"auth_token": "synthetic"}) as scraper:
            outcomes = scraper.download_many(
                [_image("postD"), _video("postD")], tmp_path, client=client
            )
    assert [outcome.status for outcome in outcomes] == [
        DownloadStatus.DOWNLOADED, DownloadStatus.DOWNLOADED,
    ]
    assert [outcome.path for outcome in outcomes] == [
        tmp_path / "photos" / "postD.jpg",
        tmp_path / "videos" / "postD_2.mp4",
    ]
