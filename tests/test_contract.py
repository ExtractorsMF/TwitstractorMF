"""CLI and import contract; tests use synthetic payloads and never touch X."""

from importlib.metadata import version
from pathlib import Path

import pytest
from typer.testing import CliRunner

from twitstractormf import Media, Post, Profile, Twitscraper, __version__
from twitstractormf._internal.command.selection import parse_target, select_content
from twitstractormf.cli import app
from twitstractormf.models import sanitize_filename
from twitstractormf.safety import SiteRestriction


def test_public_exports_and_version():
    assert Twitscraper and Media and Post and Profile
    assert __version__ == version("twitstractormf")
    assert issubclass(SiteRestriction, BaseException)
    assert not issubclass(SiteRestriction, Exception)
    assert CliRunner().invoke(app, ["--version"]).stdout.strip() == (
        f"twitstractormf {__version__}"
    )


def test_help_has_common_flags_and_banner():
    result = CliRunner().invoke(
        app, ["--help"], env={"COLUMNS": "300", "NO_COLOR": "1", "TERM": "dumb"}
    )
    assert result.exit_code == 0
    output = result.stdout
    for flag in (
        "--cookies", "--cookies-from-browser", "--dest", "--limit", "--media-limit",
        "--include",
        "--exclude", "--photos-only", "--videos-only", "--profile", "--profile-pic-only",
        "--archive",
        "--get-urls", "--stop-on-restriction", "--impersonate", "--verbose",
    ):
        assert flag in output
    assert "banner" in output


def test_selection_precedence_and_target_validation():
    assert select_content(None, None, profile_pic_only=False) == (
        {"posts", "avatar", "banner"}, False
    )
    assert select_content(["posts,banner"], ["banner"], profile_pic_only=True) == (
        {"posts"}, True
    )
    assert select_content(None, None, profile=True, profile_pic_only=False) == (
        {"avatar", "banner"}, False
    )
    assert select_content(None, ["banner"], profile=True, profile_pic_only=False) == (
        {"avatar"}, False
    )
    assert select_content(None, ["avatar"], profile=True, profile_pic_only=False) == (
        {"banner"}, False
    )
    assert select_content(None, None, profile_pic_only=True) == ({"avatar"}, False)
    assert select_content(None, None, profile_pic_only=False, photos_only=True) == (
        {"posts"}, False
    )
    assert select_content(None, None, profile_pic_only=False, videos_only=True) == (
        {"posts"}, False
    )
    assert select_content(
        ["posts,profile"], None, profile_pic_only=False, photos_only=True
    ) == ({"posts", "avatar", "banner"}, True)
    assert select_content(["profile"], ["avatar"], profile_pic_only=False) == (
        {"banner"}, False
    )
    assert select_content(["banner"], None, profile=True, profile_pic_only=False) == (
        {"banner"}, True
    )
    assert parse_target("https://x.com/demo/media") == "demo"
    assert parse_target("@demo") == "demo"
    with pytest.raises(ValueError):
        parse_target("https://x.com.evil.test/demo")
    with pytest.raises(ValueError):
        parse_target("https://x.com/demo/status/123")
    with pytest.raises(ValueError):
        select_content(["posts"], ["posts"], profile_pic_only=False)
    with pytest.raises(ValueError, match="empty"):
        select_content(None, ["avatar,banner"], profile=True, profile_pic_only=False)
    with pytest.raises(ValueError, match="choose either"):
        select_content(None, None, profile=True, profile_pic_only=True)
    with pytest.raises(ValueError, match="shortcut"):
        select_content(None, None, profile=True, profile_pic_only=False, photos_only=True)
    with pytest.raises(ValueError, match="empty"):
        select_content(None, ["posts"], profile_pic_only=False, videos_only=True)


def test_posts_get_urls_is_a_dry_run_and_creates_no_destination(monkeypatch, tmp_path: Path):
    from twitstractormf.api import ScrapeReport
    from twitstractormf.client import Twitscraper

    cookies = tmp_path / "cookies.txt"
    cookies.write_text(".x.com\tTRUE\t/\tTRUE\t0\tauth_token\tsynthetic\n")
    post = Post(
        id="postA", permalink="https://x.com/demo/status/postA", username="demo",
        media=[Media(
            id="postA", post_id="postA", index=1, type="image",
            url="https://pbs.twimg.com/media/a.jpg", ext="jpg",
        )],
    )

    def fake_get_posts(self, username, *, limit=None, source=None):
        self.api.last_report = ScrapeReport(posts=1, media=1)
        return [post]

    monkeypatch.setattr(Twitscraper, "get_posts", fake_get_posts)
    monkeypatch.setattr(
        Twitscraper, "download", lambda *args, **kwargs: pytest.fail("download attempted")
    )
    result = CliRunner().invoke(
        app, [
            "--cookies", str(cookies), "--include", "posts", "--get-urls",
            "--directory-template", "{username}", "--dest", str(tmp_path / "dl"), "@demo",
        ]
    )
    assert result.exit_code == 0
    assert result.stdout.strip() == "https://pbs.twimg.com/media/a.jpg"
    assert "summary —" in result.stderr
    assert not (tmp_path / "dl").exists()


def test_media_naming_and_template_safety():
    media = Media(
        id="postA_2", post_id="postA", index=2, type="image",
        url="https://pbs.twimg.com/media/test.jpg", ext=".JPG", file_id="mediaX",
    )
    # Default post name: date + post_id + number (falls back when date is missing).
    assert media.filename() == "postA_02.jpg"
    assert media.filename(date_iso="2024-01-01T00:00:00+00:00") == "2024-01-01_postA_02.jpg"
    assert media.filename(
        template="{date:%Y-%m-%d}_{post_id}_{num:02d}_{file_id}.{extension}",
        date_iso="2024-01-01T00:00:00+00:00",
    ) == "2024-01-01_postA_02_mediaX.jpg"
    assert sanitize_filename("../unsafe") == "_unsafe"
