from __future__ import annotations

import pytest

from twitstractormf._backend import chromium_executable_path, chromium_user_agent


def test_browser_user_agent_matches_launched_major_version():
    assert "Chrome/159.0.0.0" in chromium_user_agent("159.2.3.4")
    with pytest.raises(ValueError, match="version"):
        chromium_user_agent("not-a-browser-version")


def test_chromium_executable_path_prefers_env(monkeypatch):
    monkeypatch.setenv("CHROMIUM_PATH", "/tmp/brave")
    monkeypatch.setenv("BRAVE_PATH", "/tmp/other")
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/should-not-be-used")
    assert chromium_executable_path() == "/tmp/brave"


def test_chromium_executable_path_falls_back_to_system_browser(monkeypatch):
    monkeypatch.delenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH", raising=False)
    monkeypatch.delenv("CHROMIUM_PATH", raising=False)
    monkeypatch.delenv("BRAVE_PATH", raising=False)

    def fake_which(name: str) -> str | None:
        if name == "brave-browser":
            return "/usr/bin/brave-browser"
        return None

    monkeypatch.setattr("shutil.which", fake_which)
    assert chromium_executable_path() == "/usr/bin/brave-browser"


def test_chromium_executable_path_returns_none_when_missing(monkeypatch):
    monkeypatch.delenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH", raising=False)
    monkeypatch.delenv("CHROMIUM_PATH", raising=False)
    monkeypatch.delenv("BRAVE_PATH", raising=False)
    monkeypatch.setattr("shutil.which", lambda name: None)
    assert chromium_executable_path() is None
