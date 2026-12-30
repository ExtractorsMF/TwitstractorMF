"""TLS impersonation backend: validation plus real local curl_cffi traffic."""

from __future__ import annotations

import http.server
import threading
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

import twitstractormf._internal.download.transfer as transfer
from twitstractormf import Media
from twitstractormf._backend import (
    CurlClient,
    known_impersonate_targets,
    validate_impersonate_target,
)
from twitstractormf.api import TwitsAPI
from twitstractormf.auth import load_cookies_dict
from twitstractormf.cli import app
from twitstractormf.client import Twitscraper
from twitstractormf.downloader import DownloadStatus, download_media


def test_invalid_impersonate_target_fails_before_network(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(
        Twitscraper, "get_posts", lambda *args, **kwargs: pytest.fail("network")
    )
    result = CliRunner().invoke(
        app,
        [
            "@demo", "--impersonate", "not-a-browser", "--cookies",
            str(tmp_path / "missing.txt"), "--dest", str(tmp_path / "dl"),
        ],
    )
    assert result.exit_code == 1
    assert "unknown --impersonate target" in result.stderr
    assert not (tmp_path / "dl").exists()
    with pytest.raises(ValueError, match="unknown --impersonate target"):
        Twitscraper(impersonate="not-a-browser")
    with pytest.raises(ValueError, match="unknown --impersonate target"):
        TwitsAPI(impersonate="not-a-browser")


def test_known_targets_empty_without_extra(monkeypatch):
    real_import = __import__

    def blocked(name, *args, **kwargs):
        if name.startswith("curl_cffi"):
            raise ImportError("synthetic missing extra")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr("builtins.__import__", blocked)
    assert known_impersonate_targets() == set()
    with pytest.raises(ValueError, match="antibot"):
        validate_impersonate_target("chrome")


@pytest.fixture
def curl_cffi_installed():
    return pytest.importorskip("curl_cffi", reason="requires the [antibot] extra")


def test_backend_validation_and_construction(curl_cffi_installed):
    targets = known_impersonate_targets()
    assert {"chrome", "firefox", "safari", "edge"}.issubset(targets)
    validate_impersonate_target("chrome")
    with pytest.raises(ValueError, match="unknown impersonation target"):
        CurlClient(impersonate="definitely-not-a-browser")
    with CurlClient(impersonate="chrome") as client:
        assert client.impersonate == "chrome"
        assert type(client._session).__name__ == "Session"


def test_curl_client_assigns_cookies_and_headers(curl_cffi_installed):
    jar = load_cookies_dict({"auth_token": "synthetic", "ct0": "csrf"})
    with CurlClient(
        impersonate="chrome", cookies=jar, headers={"X-Test": "1"}
    ) as client:
        assert client._session.cookies.get("auth_token") == "synthetic"
        assert client._session.headers.get("X-Test") == "1"


class _PayloadHandler(http.server.BaseHTTPRequestHandler):
    payload = b"synthetic-video-payload" * 1024
    seen_headers: list[dict[str, str]] = []

    def do_GET(self):  # noqa: N802
        type(self).seen_headers.append(
            {
                **{key.lower(): value for key, value in self.headers.items()},
                "_path": self.path,
            }
        )
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/video.mp4")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Content-Length", str(len(self.payload)))
        self.end_headers()
        self.wfile.write(self.payload)

    def log_message(self, *_args):
        pass


@pytest.fixture
def local_server():
    _PayloadHandler.seen_headers = []

    class Handler(_PayloadHandler):
        pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server, f"http://127.0.0.1:{server.server_address[1]}", Handler
    finally:
        server.shutdown()
        server.server_close()


def _video_media(url: str) -> Media:
    return Media(
        id="clip", post_id="clip", index=1, type="video", url=url, ext="mp4"
    )


def test_curl_stream_bridges_bytes_and_never_follows_redirects(
    curl_cffi_installed, local_server
):
    _server, base, handler = local_server
    with CurlClient(impersonate="chrome") as client:
        with client.stream("GET", f"{base}/video.mp4") as response:
            assert response.status_code == 200
            assert b"".join(response.iter_bytes()) == handler.payload
        with client.stream(
            "GET", f"{base}/redirect", follow_redirects=False
        ) as response:
            assert response.status_code == 302
            assert response.is_redirect is True
    assert [entry["_path"] for entry in handler.seen_headers] == [
        "/video.mp4", "/redirect",
    ]


def test_download_uses_curl_impersonation_without_session_cookies(
    curl_cffi_installed, local_server, monkeypatch, tmp_path: Path
):
    _server, base, handler = local_server
    monkeypatch.setattr(transfer, "is_valid_media_url", lambda *_args, **_kwargs: True)
    outcome = download_media(
        _video_media(f"{base}/video.mp4"),
        tmp_path,
        impersonate="chrome",
        rate_limit=False,
    )
    assert outcome.status is DownloadStatus.DOWNLOADED
    assert outcome.path is not None and outcome.path.read_bytes() == handler.payload
    assert all("cookie" not in entry for entry in handler.seen_headers)


def test_download_without_impersonation_still_uses_httpx(local_server, monkeypatch, tmp_path):
    _server, base, handler = local_server
    monkeypatch.setattr(transfer, "is_valid_media_url", lambda *_args, **_kwargs: True)
    created: list[object] = []
    real = httpx.Client

    def factory(**kwargs):
        client = real(**kwargs)
        created.append(client)
        return client

    monkeypatch.setattr(httpx, "Client", factory)
    outcome = download_media(
        _video_media(f"{base}/video.mp4"), tmp_path, rate_limit=False
    )
    assert outcome.status is DownloadStatus.DOWNLOADED
    assert outcome.path is not None and outcome.path.read_bytes() == handler.payload
    assert len(created) == 1 and isinstance(created[0], real)


def test_scraper_download_with_impersonation_sends_no_cookies_to_cdn(
    curl_cffi_installed, local_server, monkeypatch, tmp_path: Path
):
    _server, base, handler = local_server
    monkeypatch.setattr(transfer, "is_valid_media_url", lambda *_args, **_kwargs: True)
    with Twitscraper(
        cookies={"auth_token": "synthetic", "ct0": "csrf"},
        impersonate="chrome",
        rate_limit=False,
    ) as scraper:
        outcome = scraper.download(_video_media(f"{base}/video.mp4"), tmp_path)
    assert outcome.status is DownloadStatus.DOWNLOADED
    assert outcome.path is not None and outcome.path.read_bytes() == handler.payload
    assert all("cookie" not in entry for entry in handler.seen_headers)
