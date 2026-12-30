"""Synthetic browser profiles only: no access to personal browser databases."""

from __future__ import annotations

import copy
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from twitstractormf._internal.cookies.librewolf import BrowserCookieError, load_librewolf
from twitstractormf.auth import load_cookies_dict, load_from_browser
from twitstractormf.cli import app


def _synthetic_profile(root: Path) -> Path:
    base = root / "librewolf"
    profile = base / "sample.default"
    profile.mkdir(parents=True)
    (base / "profiles.ini").write_text(
        "[Profile0]\nName=sample\nIsRelative=1\nPath=sample.default\nDefault=1\n",
        encoding="utf-8",
    )
    database = profile / "cookies.sqlite"
    with sqlite3.connect(database) as connection:
        connection.execute(
            "CREATE TABLE moz_cookies "
            "(host TEXT, path TEXT, isSecure INTEGER, expiry INTEGER, "
            "name TEXT, value TEXT, isHttpOnly INTEGER)"
        )
        connection.executemany(
            "INSERT INTO moz_cookies VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (".x.com", "/", 1, 2200000000, "auth_token", "synthetic", 1),
                ("api.x.com", "/", 1, 2200000000, "ct0", "test", 0),
                (".notx.com", "/", 1, 2200000000, "other", "ignore", 0),
                (".x.com", "/", 1, 1, "old", "expired", 0),
            ],
        )
    return database


def test_librewolf_profile_is_read_only_filtered_and_not_copied(tmp_path: Path):
    database = _synthetic_profile(tmp_path)
    jar = load_librewolf(tmp_path)
    assert sorted(cookie.name for cookie in jar) == ["auth_token", "ct0"]
    assert database.exists()
    assert sorted(path.name for path in tmp_path.rglob("*.sqlite")) == ["cookies.sqlite"]
    assert not any(tmp_path.rglob("*.part"))


def test_missing_or_escaped_profile_fails_without_cookie_values(tmp_path: Path):
    with pytest.raises(BrowserCookieError, match="configuration"):
        load_librewolf(tmp_path)
    _synthetic_profile(tmp_path)
    (tmp_path / "librewolf" / "profiles.ini").write_text(
        "[Profile0]\nIsRelative=1\nPath=../../outside\nDefault=1\n",
        encoding="utf-8",
    )
    with pytest.raises(BrowserCookieError, match="outside"):
        load_librewolf(tmp_path)


def test_only_profile_with_cookies_is_used_when_default_has_no_database(tmp_path: Path):
    _synthetic_profile(tmp_path)
    (tmp_path / "librewolf" / "profiles.ini").write_text(
        "[Profile0]\nIsRelative=1\nPath=sample.default\n"
        "[Profile1]\nIsRelative=1\nPath=empty.default\nDefault=1\n",
        encoding="utf-8",
    )
    assert any(cookie.name == "auth_token" for cookie in load_librewolf(tmp_path))


def test_multiple_cookie_profiles_without_default_fail_ambiguously(tmp_path: Path):
    _synthetic_profile(tmp_path)
    other = tmp_path / "librewolf" / "other.default"
    other.mkdir()
    (other / "cookies.sqlite").write_bytes(b"fixture")
    (tmp_path / "librewolf" / "profiles.ini").write_text(
        "[Profile0]\nIsRelative=1\nPath=sample.default\n"
        "[Profile1]\nIsRelative=1\nPath=other.default\n",
        encoding="utf-8",
    )
    with pytest.raises(BrowserCookieError, match="ambiguous"):
        load_librewolf(tmp_path)


def test_other_browser_optional_loader_filters_unrelated_domains(monkeypatch):
    jar = load_cookies_dict({"auth_token": "synthetic"})
    foreign = copy.copy(next(iter(jar)))
    foreign.domain = ".notx.com"
    foreign.name = "other"
    jar.set_cookie(foreign)
    monkeypatch.setitem(
        sys.modules, "browser_cookie3",
        SimpleNamespace(firefox=lambda *, domain_name: jar),
    )
    imported = load_from_browser("firefox")
    assert [cookie.name for cookie in imported] == ["auth_token"]
    with pytest.raises(BrowserCookieError, match="unsupported"):
        load_from_browser("unknown")


def test_other_browser_merges_twitter_session_for_x_api(monkeypatch):
    x_jar = load_cookies_dict({"ct0": "synthetic-csrf"})
    twitter_jar = load_cookies_dict({"auth_token": "synthetic-auth"})
    twitter_cookie = next(iter(twitter_jar))
    twitter_cookie.domain = ".twitter.com"
    seen_domains: list[str] = []

    def loader(*, domain_name: str):
        seen_domains.append(domain_name)
        return x_jar if domain_name == "x.com" else twitter_jar

    monkeypatch.setitem(
        sys.modules, "browser_cookie3",
        SimpleNamespace(firefox=loader),
    )
    imported = load_from_browser("firefox")
    assert sorted(seen_domains) == ["twitter.com", "x.com"]
    x_cookies = {
        cookie.name: cookie.value
        for cookie in imported
        if cookie.domain.lstrip(".").lower() == "x.com"
    }
    assert x_cookies == {"auth_token": "synthetic-auth", "ct0": "synthetic-csrf"}


def test_browser_without_signed_in_session_is_rejected(monkeypatch):
    monkeypatch.setattr(
        "twitstractormf.auth.load_librewolf",
        lambda: load_cookies_dict({"ct0": "synthetic"}),
    )
    with pytest.raises(BrowserCookieError, match="no signed-in X session"):
        load_from_browser("librewolf")


def test_cli_preserves_common_browser_flag_without_reading_session(monkeypatch):
    received = []
    monkeypatch.setattr(
        "twitstractormf.cli.execute_scrape", lambda options: received.append(options)
    )
    result = CliRunner().invoke(app, ["--cookies-from-browser", "librewolf", "@sample"])
    assert result.exit_code == 0
    assert len(received) == 1
    assert received[0].cookies_from_browser == "librewolf"
    assert received[0].cookies is None


def test_cli_rejects_conflicting_cookie_sources(tmp_path: Path):
    source = tmp_path / "cookies.txt"
    source.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    result = CliRunner().invoke(
        app, ["--cookies", str(source), "--cookies-from-browser", "librewolf", "@sample"]
    )
    assert result.exit_code == 1
    assert "choose either --cookies or --cookies-from-browser" in result.stderr
