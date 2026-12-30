"""Regression: Brave variants load their own profile, not the default shortcut."""

from __future__ import annotations

import http.cookiejar
import sys
from types import SimpleNamespace
from unittest import mock

import pytest

from twitstractormf._internal.cookies.librewolf import BrowserCookieError
from twitstractormf.auth import load_from_browser


class _FakeBrave:
    def __init__(self) -> None:
        self.read_files: list[str] = []
        self.domains: list[str] = []

    @staticmethod
    def _make_jar(domain_name: str = "") -> http.cookiejar.CookieJar:
        jar = http.cookiejar.CookieJar()
        jar.set_cookie(
            http.cookiejar.Cookie(
                0, "auth_token", f"v-{domain_name}", None, False,
                ".x.com", True, True, "/", True, True, None, False,
                None, None, None, {},
            )
        )
        jar.set_cookie(
            http.cookiejar.Cookie(
                0, "ct0", "csrf", None, False,
                ".x.com", True, True, "/", True, True, None, False,
                None, None, None, {},
            )
        )
        return jar

    def brave(self, *, domain_name: str = ""):
        self.read_files.append("SHORTCUT")
        self.domains.append(domain_name)
        return self._make_jar(domain_name)

    def Brave(self, cookie_file=None, domain_name="", key_file=None):  # noqa: N802
        def _load():
            self.read_files.append(cookie_file or "")
            self.domains.append(domain_name)
            return self._make_jar(domain_name)

        return SimpleNamespace(load=_load)


@pytest.fixture
def fake_browser_cookie3(tmp_path, monkeypatch):
    for sub in ("Brave-Browser", "Brave-Origin", "Brave-Origin-Beta", "Brave-Origin-Nightly"):
        default = tmp_path / ".config" / "BraveSoftware" / sub / "Default"
        default.mkdir(parents=True)
        (default / "Cookies").write_bytes(b"")
        (tmp_path / ".config" / "BraveSoftware" / sub / "Local State").write_text("{}")
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    fake = _FakeBrave()
    monkeypatch.setitem(sys.modules, "browser_cookie3", fake)
    return fake


def test_brave_shortcut_reads_default_profile(fake_browser_cookie3):
    jar = load_from_browser("brave")
    assert {cookie.name for cookie in jar} == {"auth_token", "ct0"}
    assert fake_browser_cookie3.read_files[:2] == ["SHORTCUT", "SHORTCUT"]
    assert fake_browser_cookie3.domains == ["x.com", "twitter.com"]


@pytest.mark.parametrize(
    ("variant", "profile_dir"),
    [
        ("brave-origin", "Brave-Origin"),
        ("brave-origin-beta", "Brave-Origin-Beta"),
        ("brave-origin-nightly", "Brave-Origin-Nightly"),
    ],
)
def test_brave_variants_use_explicit_paths(fake_browser_cookie3, variant, profile_dir):
    load_from_browser(variant)
    assert fake_browser_cookie3.read_files
    for path in fake_browser_cookie3.read_files:
        assert "SHORTCUT" not in path
        assert path.endswith(f"BraveSoftware/{profile_dir}/Default/Cookies")


def test_brave_and_origin_are_different_sources(fake_browser_cookie3):
    load_from_browser("brave")
    load_from_browser("brave-origin")
    assert fake_browser_cookie3.read_files[:2] == ["SHORTCUT", "SHORTCUT"]
    assert all("Brave-Origin" in path for path in fake_browser_cookie3.read_files[2:])


def test_brave_browser_alias_matches_brave(fake_browser_cookie3):
    load_from_browser("brave-browser")
    assert set(fake_browser_cookie3.read_files) == {"SHORTCUT"}


def test_missing_brave_profile_raises_clear_error(tmp_path, monkeypatch):
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    monkeypatch.setitem(sys.modules, "browser_cookie3", mock.Mock())
    with pytest.raises(BrowserCookieError) as exc:
        load_from_browser("brave-origin")
    assert "Brave-Origin" in str(exc.value)
    assert "Cookies" in str(exc.value)


def test_case_insensitive_variant(fake_browser_cookie3):
    load_from_browser("BRAVE-ORIGIN")
    assert any("Brave-Origin" in path for path in fake_browser_cookie3.read_files)


def test_unsupported_browser_lists_supported():
    with pytest.raises(BrowserCookieError) as exc:
        load_from_browser("netscape")
    message = str(exc.value)
    for expected in ("brave-origin", "chrome", "librewolf"):
        assert expected in message
