"""First-stage CLI and import contract. Live extraction is intentionally unavailable."""

from pathlib import Path

from typer.testing import CliRunner

from twitstractormf import Media, Post, Profile, Twitscraper, __version__
from twitstractormf._internal.command.selection import parse_target, select_content
from twitstractormf.cli import app
from twitstractormf.models import sanitize_filename
from twitstractormf.safety import SiteRestriction


def test_public_exports_and_version():
    assert Twitscraper and Media and Post and Profile
    assert __version__ == "0.1.0"
    assert issubclass(SiteRestriction, BaseException)
    assert not issubclass(SiteRestriction, Exception)
    assert CliRunner().invoke(app, ["--version"]).stdout.strip() == "twitstractormf 0.1.0"


def test_help_has_common_flags_and_banner():
    result = CliRunner().invoke(app, ["--help"])
    assert result.exit_code == 0
    for flag in (
        "--cookies", "--cookies-from-browser", "--dest", "--limit", "--include",
        "--exclude", "--photos-only", "--videos-only", "--profile", "--profile-pic-only",
        "--archive",
        "--get-urls", "--stop-on-restriction", "--impersonate", "--verbose",
    ):
        assert flag in result.stdout
    assert "banner" in result.stdout


def test_selection_precedence_and_target_validation():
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
    assert select_content(["profile"], ["avatar"], profile_pic_only=False) == (
        {"banner"}, False
    )
    assert select_content(["banner"], None, profile=True, profile_pic_only=False) == (
        {"banner"}, True
    )
    assert parse_target("https://x.com/demo/media") == "demo"
    assert parse_target("@demo") == "demo"
    import pytest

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


def test_unfinished_cli_fails_before_writing_or_reporting_urls(tmp_path: Path):
    result = CliRunner().invoke(
        app, ["--dest", str(tmp_path / "dl"), "--get-urls", "@demo"]
    )
    assert result.exit_code == 1
    assert result.stdout == ""
    assert "not available yet" in result.stderr
    assert not (tmp_path / "dl").exists()


def test_media_naming_and_template_safety():
    media = Media(
        id="postA_2", post_id="postA", index=2, type="image",
        url="https://pbs.twimg.com/media/test.jpg", ext=".JPG", file_id="mediaX",
    )
    assert media.filename() == "postA_2.jpg"
    assert media.filename(
        template="{date:%Y-%m-%d}_{post_id}_{num:02d}_{file_id}.{extension}",
        date_iso="2024-01-01T00:00:00+00:00",
    ) == "2024-01-01_postA_02_mediaX.jpg"
    assert sanitize_filename("../unsafe") == "_unsafe"
