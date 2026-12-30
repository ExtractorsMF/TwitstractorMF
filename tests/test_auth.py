"""Use synthetic cookie values only; never copy an actual browser export."""

from __future__ import annotations

import time

import httpx

from twitstractormf.auth import load_cookies_dict, load_netscape_cookies


def test_netscape_cookie_expiry_milliseconds_and_domain_isolation(tmp_path):
    future_ms = int((time.time() + 86400) * 1000)
    past_ms = int((time.time() - 86400) * 1000)
    file = tmp_path / "synthetic-cookies.txt"
    file.write_text(
        "# Netscape HTTP Cookie File\n"
        f"#HttpOnly_.x.com\tTRUE\t/\tTRUE\t{future_ms}\tauth_test\tfixture\n"
        f".x.com\tTRUE\t/\tTRUE\t{past_ms}\texpired\tfixture\n"
        f".example.com\tTRUE\t/\tTRUE\t{future_ms}\tother\tfixture\n",
        encoding="utf-8",
    )
    jar = load_netscape_cookies(file)
    items = list(jar)
    assert len(items) == 1
    assert items[0].name == "auth_test"
    assert items[0].expires is not None
    assert items[0].expires < future_ms


def test_twitter_only_session_is_mirrored_to_x_for_api_not_cdn(tmp_path):
    file = tmp_path / "twitter-cookies.txt"
    file.write_text(
        "# Netscape HTTP Cookie File\n"
        ".twitter.com\tTRUE\t/\tTRUE\t0\tauth_token\tfixture\n"
        ".twitter.com\tTRUE\t/\tTRUE\t0\tct0\tfixture-csrf\n"
        ".notx.com\tTRUE\t/\tTRUE\t0\tother\tignore\n",
        encoding="utf-8",
    )
    jar = load_netscape_cookies(file)
    x_cookies = {
        cookie.name: cookie.value
        for cookie in jar
        if cookie.domain.lstrip(".").lower() == "x.com"
    }
    assert x_cookies == {"auth_token": "fixture", "ct0": "fixture-csrf"}
    captured: list[tuple[str, str]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        captured.append((request.url.host, request.headers.get("cookie", "")))
        return httpx.Response(200)

    with httpx.Client(cookies=jar, transport=httpx.MockTransport(handle)) as client:
        client.get("https://api.x.com/graphql/synthetic")
        client.get("https://pbs.twimg.com/media/a.jpg")
    by_host = dict(captured)
    assert "auth_token=fixture" in by_host["api.x.com"]
    assert "ct0=fixture-csrf" in by_host["api.x.com"]
    assert "auth_token" not in by_host["pbs.twimg.com"]
    assert "ct0" not in by_host["pbs.twimg.com"]


def test_mapping_cookies_are_not_sent_to_twimg_cdn():
    jar = load_cookies_dict({"auth_token": "synthetic-only"})
    captured: list[tuple[str, bool]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        captured.append((request.url.host, "auth_token=" in request.headers.get("cookie", "")))
        return httpx.Response(200)

    with httpx.Client(cookies=jar, transport=httpx.MockTransport(handle)) as client:
        client.get("https://x.com/")
        client.get("https://pbs.twimg.com/media/a.jpg")
        client.get("https://video.twimg.com/clip.mp4")
    assert captured == [
        ("x.com", True), ("pbs.twimg.com", False), ("video.twimg.com", False)
    ]
