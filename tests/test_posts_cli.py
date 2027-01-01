"""Post CLI/API downloads: synthetic posts, mocked HTTP, no live X traffic."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from twitstractormf._internal.command.run import RunOptions, execute_scrape
from twitstractormf._internal.scrape.avatar import avatar_media, banner_media
from twitstractormf.api import ScrapeReport
from twitstractormf.archive import ledger_path_for
from twitstractormf.cli import app
from twitstractormf.client import Twitscraper
from twitstractormf.downloader import DownloadOutcome, DownloadStatus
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
    def fake_get_posts(self, username, *, limit=None, source=None):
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
        str(dest / "photos" / "postA_01.jpg"),
        str(dest / "videos" / "postA_02.mp4"),
    ]
    assert (dest / "photos" / "postA_01.jpg").is_file()
    assert (dest / "videos" / "postA_02.mp4").is_file()
    assert "summary — posts: 1 | media: 2 | downloaded: 2" in result.stderr
    assert len(calls) == 2
    assert not ledger_path_for(dest).exists()


def test_cli_omits_max_pages_by_default(monkeypatch, tmp_path: Path):
    captured = {}

    def fake_execute(options):
        captured["max_pages"] = options.max_pages

    monkeypatch.setattr("twitstractormf.cli.execute_scrape", fake_execute)
    result = CliRunner().invoke(
        app, ["demo", "--cookies", str(_cookies(tmp_path)), "--dest", str(tmp_path / "dl")]
    )
    assert result.exit_code == 0, result.stderr
    assert captured["max_pages"] is None


def test_cli_passes_explicit_max_pages(monkeypatch, tmp_path: Path):
    captured = {}

    def fake_execute(options):
        captured["max_pages"] = options.max_pages

    monkeypatch.setattr("twitstractormf.cli.execute_scrape", fake_execute)
    result = CliRunner().invoke(
        app, [
            "demo", "--cookies", str(_cookies(tmp_path)),
            "--dest", str(tmp_path / "dl"), "--max-pages", "2",
        ]
    )
    assert result.exit_code == 0, result.stderr
    assert captured["max_pages"] == 2


def test_cli_rejects_out_of_range_max_pages(tmp_path: Path):
    result = CliRunner().invoke(
        app, [
            "demo", "--cookies", str(_cookies(tmp_path)),
            "--dest", str(tmp_path / "dl"), "--max-pages", "6",
        ]
    )
    assert result.exit_code != 0
    assert "max-pages" in result.stderr.lower()


def test_execute_scrape_uses_max_safe_budget_when_max_pages_omitted(monkeypatch, tmp_path: Path):
    captured = {}

    class FakeScraper:
        def __init__(self, **kwargs):
            captured["max_pages_per_source"] = kwargs.get("max_pages_per_source")
            self.api = type("A", (), {"last_report": ScrapeReport()})()

        @property
        def last_report(self):
            return self.api.last_report

        def get_posts(self, *args, **kwargs):
            self.api.last_report = ScrapeReport()
            return []

        def get_profile(self, *args, **kwargs):
            return Profile(username="demo")

        def download(self, *args, **kwargs):
            return DownloadOutcome(None, DownloadStatus.SKIPPED)

        def close(self):
            return None

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

    monkeypatch.setattr("twitstractormf._internal.command.run.Twitscraper", FakeScraper)
    options = RunOptions(
        username="demo",
        selected=frozenset({"posts"}),
        profile_pic_only=False,
        cookies=_cookies(tmp_path),
        cookies_from_browser=None,
        dest=tmp_path / "dl",
        limit=None,
        media_limit=None,
        max_pages=None,
        photos_only=False,
        videos_only=False,
        filename_template=None,
        directory_template=None,
        overwrite=False,
        archive=False,
        adopt_existing=True,
        get_urls=True,
        cooldown_ms=0,
        batch_cooldown_ms=0,
        rps=0.25,
        rate_limit=False,
        impersonate=None,
        stop_on_restriction=False,
        verbose=False,
    )
    execute_scrape(options)
    assert captured["max_pages_per_source"] == 5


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
    [("--photos-only", "photos", "postA_01.jpg"), ("--videos-only", "videos", "postA_02.mp4")],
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


@pytest.mark.parametrize(
    ("flag", "folder", "filename"),
    [("--photos-only", "photos", "postA_01.jpg"), ("--videos-only", "videos", "postA_02.mp4")],
)
def test_media_only_shortcuts_do_not_fetch_implicit_profile(
    monkeypatch, tmp_path: Path, flag: str, folder: str, filename: str,
):
    calls: list[str] = []
    _mock_http(monkeypatch, calls)
    _fake_posts(monkeypatch, [_mixed_post()])
    monkeypatch.setattr(
        Twitscraper, "get_profile", lambda *args, **kwargs: pytest.fail("profile fetched")
    )
    dest = tmp_path / "dl"
    result = CliRunner().invoke(
        app, [
            "demo", flag, "--cookies", str(_cookies(tmp_path)),
            "--dest", str(dest), "--no-rate-limit",
        ]
    )
    assert result.exit_code == 0, result.stderr
    assert result.stdout.splitlines() == [str(dest / folder / filename)]
    assert not (dest / "profile").exists()
    assert len(calls) == 1


def test_media_limit_one_selects_one_photo_from_three_photo_carousel(
    monkeypatch, tmp_path: Path,
):
    calls: list[str] = []
    _mock_http(monkeypatch, calls)
    _fake_posts(monkeypatch, [Post(
        id="postA", permalink="https://x.com/demo/status/postA", username="demo",
        media=[
            _image("postA", 1, "m1").model_copy(update={"id": "postA_1"}),
            _image("postA", 2, "m2"),
            _image("postA", 3, "m3"),
        ],
    )])
    monkeypatch.setattr(
        Twitscraper, "get_profile", lambda *args, **kwargs: pytest.fail("profile fetched")
    )
    dest = tmp_path / "dl"
    base = [
        "demo", "--photos-only", "--limit", "1", "--media-limit", "1",
        "--cookies", str(_cookies(tmp_path)), "--dest", str(dest), "--no-rate-limit",
    ]
    result = CliRunner().invoke(app, base)
    assert result.exit_code == 0, result.stderr
    assert result.stdout.splitlines() == [str(dest / "photos" / "postA_01.jpg")]
    assert sorted(path.name for path in (dest / "photos").iterdir()) == ["postA_01.jpg"]
    assert len(calls) == 1
    assert "posts: 1 | media: 3 | downloaded: 1" in result.stderr

    dry_dest = tmp_path / "dry"
    dry = CliRunner().invoke(
        app, [*base[:-3], "--dest", str(dry_dest), "--get-urls"]
    )
    assert dry.exit_code == 0, dry.stderr
    assert dry.stdout.splitlines() == ["https://pbs.twimg.com/media/a.jpg"]
    assert not dry_dest.exists()


def test_video_post_limit_applies_after_eligible_post_filter(monkeypatch, tmp_path: Path):
    calls: list[str] = []
    _mock_http(monkeypatch, calls)
    posts = [
        Post(
            id="photoA", permalink="https://x.com/demo/status/photoA",
            username="demo", media=[_image("photoA")],
        ),
        _mixed_post(),
    ]

    def fake_get_posts(self, username, *, limit=None, source=None):
        assert source == "video"
        selected = posts[:limit]
        self.api.last_report = ScrapeReport(
            posts=len(selected), media=sum(len(post.media) for post in selected),
            pages_fetched=2,
        )
        return selected

    monkeypatch.setattr(Twitscraper, "get_posts", fake_get_posts)
    monkeypatch.setattr(
        Twitscraper, "get_profile", lambda *args, **kwargs: pytest.fail("profile fetched")
    )
    dest = tmp_path / "dl"
    result = CliRunner().invoke(
        app, [
            "demo", "--videos-only", "--limit", "1",
            "--cookies", str(_cookies(tmp_path)), "--dest", str(dest),
            "--no-rate-limit",
        ]
    )
    assert result.exit_code == 0, result.stderr
    assert result.stdout.splitlines() == [str(dest / "videos" / "postA_02.mp4")]
    assert "posts: 1 | media: 2 | downloaded: 1" in result.stderr
    assert len(calls) == 1


def test_media_limit_skips_profile_discovery_after_post_budget(
    monkeypatch, tmp_path: Path,
):
    calls: list[str] = []
    _mock_http(monkeypatch, calls)
    _fake_posts(monkeypatch, [_mixed_post()])
    monkeypatch.setattr(
        Twitscraper, "get_profile", lambda *args, **kwargs: pytest.fail("profile fetched")
    )
    result = CliRunner().invoke(
        app, [
            "demo", "--include", "posts,profile", "--media-limit", "1",
            "--cookies", str(_cookies(tmp_path)),
            "--dest", str(tmp_path / "dl"), "--no-rate-limit",
        ]
    )
    assert result.exit_code == 0, result.stderr
    assert len(result.stdout.splitlines()) == 1
    assert len(calls) == 1


def test_existing_first_media_still_consumes_media_limit(monkeypatch, tmp_path: Path):
    calls: list[str] = []
    _mock_http(monkeypatch, calls)
    _fake_posts(monkeypatch, [Post(
        id="postA", permalink="https://x.com/demo/status/postA", username="demo",
        media=[
            _image("postA", 1, "m1").model_copy(update={"id": "postA_1"}),
            _image("postA", 2, "m2"),
        ],
    )])
    dest = tmp_path / "dl"
    first = dest / "photos" / "postA_01.jpg"
    first.parent.mkdir(parents=True)
    first.write_bytes(b"existing")
    result = CliRunner().invoke(
        app, [
            "demo", "--photos-only", "--media-limit", "1",
            "--cookies", str(_cookies(tmp_path)), "--dest", str(dest),
            "--no-rate-limit",
        ]
    )
    assert result.exit_code == 0, result.stderr
    assert result.stdout.splitlines() == [str(first)]
    assert not (dest / "photos" / "postA_02.jpg").exists()
    assert "downloaded: 0 | skipped: 1" in result.stderr
    assert calls == []


def test_invalid_media_limit_fails_before_network(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(
        Twitscraper, "get_posts", lambda *args, **kwargs: pytest.fail("network")
    )
    result = CliRunner().invoke(
        app, [
            "demo", "--photos-only", "--media-limit", "0",
            "--cookies", str(_cookies(tmp_path)), "--dest", str(tmp_path / "dl"),
        ]
    )
    assert result.exit_code == 1
    assert "--media-limit must be positive" in result.stderr
    assert not (tmp_path / "dl").exists()


def test_two_consecutive_media_failures_stop_before_more_requests_or_profile(
    monkeypatch, tmp_path: Path,
):
    _fake_posts(monkeypatch, [Post(
        id="postA", permalink="https://x.com/demo/status/postA", username="demo",
        media=[_image("postA", i, f"m{i}") for i in range(1, 5)],
    )])
    calls: list[int] = []

    def fake_download(self, media, dest, **kwargs):
        calls.append(media.index)
        return DownloadOutcome(None, DownloadStatus.BLOCKED)

    monkeypatch.setattr(Twitscraper, "download", fake_download)
    monkeypatch.setattr(
        Twitscraper, "get_profile", lambda *args, **kwargs: pytest.fail("profile fetched")
    )
    result = CliRunner().invoke(
        app, [
            "demo", "--include", "posts,profile",
            "--cookies", str(_cookies(tmp_path)), "--dest", str(tmp_path / "dl"),
        ]
    )
    assert result.exit_code == 1
    assert calls == [1, 2]
    assert "failed: 2" in result.stderr
    assert "consecutive media failures" in result.stderr


def test_success_resets_consecutive_failure_counter(monkeypatch, tmp_path: Path):
    _fake_posts(monkeypatch, [Post(
        id="postA", permalink="https://x.com/demo/status/postA", username="demo",
        media=[_image("postA", i, f"m{i}") for i in range(1, 5)],
    )])
    calls: list[int] = []

    def fake_download(self, media, dest, **kwargs):
        calls.append(media.index)
        if media.index == 2:
            return DownloadOutcome(tmp_path / "good.jpg", DownloadStatus.DOWNLOADED)
        return DownloadOutcome(None, DownloadStatus.FAILED)

    monkeypatch.setattr(Twitscraper, "download", fake_download)
    result = CliRunner().invoke(
        app, [
            "demo", "--photos-only",
            "--cookies", str(_cookies(tmp_path)), "--dest", str(tmp_path / "dl"),
        ]
    )
    assert result.exit_code == 1
    assert calls == [1, 2, 3, 4]
    assert "failed: 3" in result.stderr
    assert "consecutive media failures" in result.stderr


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
        str(dest / "photos" / "postC_01.jpg"),
        str(dest / "profile" / "demo_123.jpg"),
        str(dest / "profile" / "demo_banner_987.jpg"),
    ]
    assert "posts: 1 | media: 3 | downloaded: 3" in result.stderr
    assert "profile pic: 1 | banner: 1" in result.stderr
    assert len(calls) == 3
    filtered_dest = tmp_path / "filtered"
    filtered = CliRunner().invoke(
        app, [
            "demo", "--include", "posts,profile", "--photos-only",
            "--media-limit", "2", "--get-urls",
            "--cookies", str(_cookies(tmp_path)), "--dest", str(filtered_dest),
        ]
    )
    assert filtered.exit_code == 0, filtered.stderr
    assert "--include controls content scope" in filtered.stderr
    assert filtered.stdout.splitlines() == [
        "https://pbs.twimg.com/media/a.jpg", AVATAR,
    ]
    assert not filtered_dest.exists()

    avatar_only = CliRunner().invoke(
        app, [
            "demo", "--profile", "--media-limit", "1", "--get-urls",
            "--cookies", str(_cookies(tmp_path)), "--dest", str(filtered_dest),
        ]
    )
    assert avatar_only.exit_code == 0, avatar_only.stderr
    assert avatar_only.stdout.splitlines() == [AVATAR]
    assert not filtered_dest.exists()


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


def test_cli_preserves_partial_results_but_exits_on_listing_failure(
    monkeypatch, tmp_path: Path
):
    def fake_get_posts(self, username, *, limit=None, source=None):
        self.api.last_report = ScrapeReport(
            posts=1, media=1, pages_fetched=1, truncated=True,
            api_error="XRequestError", stop_reason="request_or_schema_error",
        )
        return [Post(
            id="postA", permalink="https://x.com/demo/status/postA",
            username="demo", media=[_image()],
        )]

    monkeypatch.setattr(Twitscraper, "get_posts", fake_get_posts)
    dest = tmp_path / "dl"
    result = CliRunner().invoke(
        app, [
            "demo", "--include", "posts", "--get-urls",
            "--cookies", str(_cookies(tmp_path)), "--dest", str(dest),
        ]
    )
    assert result.exit_code == 1
    assert result.stdout.splitlines() == ["https://pbs.twimg.com/media/a.jpg"]
    assert "summary — posts: 1" in result.stderr
    assert "partial results" in result.stderr
    assert "X timeline listing failed" in result.stderr
    assert not dest.exists()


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
        tmp_path / "photos" / "postD_01.jpg",
        tmp_path / "videos" / "postD_02.mp4",
    ]


def test_download_many_reuses_single_client(tmp_path: Path, monkeypatch):
    builds: list[object] = []

    def handler(request: httpx.Request) -> httpx.Response:
        mime = "video/mp4" if request.url.path.endswith(".mp4") else "image/jpeg"
        return httpx.Response(200, headers={"content-type": mime}, content=b"data")

    real_client = httpx.Client

    def factory(**kwargs):
        client = real_client(transport=httpx.MockTransport(handler))
        builds.append(client)
        return client

    monkeypatch.setattr("twitstractormf.client.httpx.Client", factory)
    with Twitscraper(cookies={"auth_token": "synthetic"}) as scraper:
        outcomes = scraper.download_many([_image("postR"), _video("postR")], tmp_path)

    assert [outcome.status for outcome in outcomes] == [
        DownloadStatus.DOWNLOADED,
        DownloadStatus.DOWNLOADED,
    ]
    assert len(builds) == 1
