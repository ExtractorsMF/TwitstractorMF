"""Synthetic avatar DOM and CLI; never visit X in tests."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from typer.testing import CliRunner

from twitstractormf._internal.scrape.avatar import (
    _avatar_from_page,
    _profile_from_page,
    _verified_banner_content_type,
    avatar_media,
    banner_media,
)
from twitstractormf.archive import DownloadLedger, ledger_path_for
from twitstractormf.auth import load_cookies_dict
from twitstractormf.cli import app
from twitstractormf.client import Twitscraper
from twitstractormf.downloader import DownloadOutcome, DownloadStatus, download_media
from twitstractormf.models import Profile
from twitstractormf.safety import SiteRestriction

AVATAR = "https://pbs.twimg.com/profile_images/123/avatar_200x200.jpg"
BANNER = "https://pbs.twimg.com/profile_banners/42/987/600x200"


class FakeLink:
    def __init__(self, href: str, src: str):
        self.href = href
        self.src = src
        self.first = self

    def get_attribute(self, name: str) -> str | None:
        return {"href": self.href, "src": self.src}.get(name)

    def locator(self, selector: str) -> FakeLink:
        assert selector == "img"
        return self


class FakeLinks:
    def __init__(self, links: list[FakeLink]):
        self.links = links

    def count(self) -> int:
        return len(self.links)

    def nth(self, index: int) -> FakeLink:
        return self.links[index]


class FakePage:
    def __init__(
        self, src: str = AVATAR, *, restrict: bool = False,
        banner_url: str | None = None, banner_mime: str = "image/jpeg",
        banner_response_url: str | None = None,
        meta_image: str | None = None,
        html: str = "",
    ):
        self.url = "https://x.com/demo"
        self.callbacks = []
        self.routes = []
        self.closed = False
        self.link = FakeLink("/demo/photo", src)
        self.restrict = restrict
        self.banner_url = banner_url
        self.banner_mime = banner_mime
        self.banner_response_url = banner_response_url
        self.meta_image = meta_image
        self.html = html

    def on(self, event, callback):
        assert event == "response"
        self.callbacks.append(callback)

    def remove_listener(self, event, callback):
        self.callbacks.remove(callback)

    def route(self, pattern, callback):
        self.routes.append(callback)

    def goto(self, url, **kwargs):
        assert url == "https://x.com/demo"
        assert kwargs["wait_until"] == "domcontentloaded"
        if self.restrict:
            self.callbacks[0](SimpleNamespace(
                url="https://x.com/i/api/graphql/other", status=429,
            ))
        elif self.banner_url is not None:
            self.callbacks[0](SimpleNamespace(
                url=self.banner_response_url or self.banner_url, status=200,
                headers={"content-type": self.banner_mime},
            ))
        return SimpleNamespace(status=200)

    def wait_for_timeout(self, timeout):
        assert timeout <= 5000

    def wait_for_selector(self, selector, **kwargs):
        return None

    def content(self) -> str:
        return self.html

    def locator(self, selector):
        if selector == 'a[href$="/photo"]':
            return FakeLinks([self.link])
        if selector == 'a[href$="/header_photo"]':
            return FakeLinks(
                [FakeLink("/demo/header_photo", self.banner_url)]
                if self.banner_url is not None else []
            )
        if selector.startswith("meta["):
            return SimpleNamespace(
                first=SimpleNamespace(get_attribute=lambda name: self.meta_image)
            )
        raise AssertionError(f"unexpected selector: {selector}")

    def close(self):
        self.closed = True


def test_only_profile_anchor_on_pbs_can_supply_avatar():
    page = FakePage()
    media = _avatar_from_page(page, "demo")
    assert media.filename() == "demo_123.jpg"
    assert media.file_id == "123"
    assert media.post_id == "demo_123"
    assert media.url == AVATAR
    assert page.callbacks == []
    assert not page.closed
    for url in (
        "https://abs.twimg.com/sticky/default_profile_images/avatar.jpg",
        "https://pbs.twimg.com/media/not_avatar.jpg",
        "https://pbs.twimg.com.evil.test/profile_images/1/avatar.jpg",
        "https://pbs.twimg.com/profile_images/unknown/avatar.jpg",
        "https://pbs.twimg.com/profile_images/123/more/avatar.jpg",
    ):
        with pytest.raises(ValueError, match="avatar"):
            avatar_media(url, "demo")
    with pytest.raises(ValueError, match="avatar"):
        _avatar_from_page(FakePage("https://abs.twimg.com/sticky/default_profile_images/x.png"),
                          "demo")


def test_restriction_closes_page_and_cannot_return_avatar():
    page = FakePage(restrict=True)
    with pytest.raises(SiteRestriction):
        _avatar_from_page(page, "demo")
    assert page.closed
    assert page.callbacks == []


def test_mismatched_avatar_anchor_fails_closed():
    page = FakePage()
    page.link.href = "/other/photo"
    with pytest.raises(ValueError, match="avatar"):
        _avatar_from_page(page, "demo")


def test_avatar_falls_back_to_meta_image_when_photo_anchor_missing():
    page = FakePage()
    page.link.href = "/other/photo"  # no own /photo anchor
    page.meta_image = AVATAR
    avatar, banner = _profile_from_page(page, "demo", avatar=True, banner=False)
    assert avatar is not None
    assert avatar.filename() == "demo_123.jpg"
    assert avatar.url == AVATAR


def test_avatar_meta_fallback_rejects_non_avatar_url():
    page = FakePage()
    page.link.href = "/other/photo"
    page.meta_image = "https://pbs.twimg.com/media/not_avatar.jpg"
    with pytest.raises(ValueError, match="avatar"):
        _profile_from_page(page, "demo", avatar=True, banner=False)


def test_banner_falls_back_to_page_source_when_header_anchor_missing(monkeypatch):
    page = FakePage(html=(
        '<meta property="og:image" content="https://pbs.twimg.com/profile_images/123/avatar_200x200.jpg"/>'
        'https://pbs.twimg.com/profile_banners/42/987/600x200 600w, '
        'https://pbs.twimg.com/profile_banners/42/987/1500x500 1500w'
    ))
    # no banner anchor
    page.banner_url = None

    calls: list[str] = []

    def fake_verify(url: str) -> str | None:
        calls.append(url)
        if url == "https://pbs.twimg.com/profile_banners/42/987/1500x500":
            return "image/jpeg"
        return None

    monkeypatch.setattr(
        "twitstractormf._internal.scrape.avatar._verified_banner_content_type",
        fake_verify,
    )
    avatar, banner = _profile_from_page(page, "demo", avatar=False, banner=True)
    assert avatar is None
    assert banner is not None
    assert banner.filename() == "demo_banner_987.jpg"
    assert banner.url == "https://pbs.twimg.com/profile_banners/42/987/1500x500"
    assert calls == ["https://pbs.twimg.com/profile_banners/42/987/1500x500"]


def test_banner_fallback_ignores_unverified_candidate(monkeypatch):
    page = FakePage(html="https://pbs.twimg.com/profile_banners/42/987/1500x500")
    page.banner_url = None

    monkeypatch.setattr(
        "twitstractormf._internal.scrape.avatar._verified_banner_content_type",
        lambda url: None,
    )
    avatar, banner = _profile_from_page(page, "demo", avatar=False, banner=True)
    assert avatar is None
    assert banner is None


def test_banner_probe_stops_on_restriction_without_retry(monkeypatch):
    client = httpx.Client
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(429)

    monkeypatch.setattr(
        "twitstractormf._internal.scrape.avatar.httpx.Client",
        lambda **kwargs: client(transport=httpx.MockTransport(handler)),
    )
    with pytest.raises(SiteRestriction):
        _verified_banner_content_type(BANNER, stop_on_restriction=True)
    assert calls == [1]


def test_profile_browser_stops_on_cdn_restriction():
    class RestrictedMediaPage(FakePage):
        def goto(self, url, **kwargs):
            self.callbacks[0](SimpleNamespace(url=BANNER, status=429))
            return SimpleNamespace(status=200)

    page = RestrictedMediaPage()
    with pytest.raises(SiteRestriction):
        _profile_from_page(page, "demo", avatar=False, banner=True)
    assert page.closed


def test_banner_html_fallback_probes_at_most_two_candidates(monkeypatch):
    page = FakePage(html=" ".join(
        f"https://pbs.twimg.com/profile_banners/42/{number}/1500x500"
        for number in range(10)
    ))
    page.banner_url = None
    calls: list[str] = []

    def fake_verify(url: str) -> None:
        calls.append(url)
        return None

    monkeypatch.setattr(
        "twitstractormf._internal.scrape.avatar._verified_banner_content_type",
        fake_verify,
    )
    assert _profile_from_page(page, "demo", avatar=False, banner=True) == (None, None)
    assert len(calls) == 2


def test_banner_from_same_profile_page_has_version_and_observed_mime():
    page = FakePage(banner_url=BANNER)
    avatar, banner = _profile_from_page(page, "demo", avatar=True, banner=True)
    assert avatar is not None and avatar.filename() == "demo_123.jpg"
    assert banner is not None and banner.filename() == "demo_banner_987.jpg"
    assert banner.file_id == "987"
    assert banner.url == BANNER
    assert banner_media(BANNER, "demo", "image/png; charset=binary").filename() == (
        "demo_banner_987.png"
    )
    assert page.callbacks == []
    responsive = FakePage(
        banner_url=BANNER,
        banner_response_url="https://pbs.twimg.com/profile_banners/42/987/1500x500",
    )
    _, chosen = _profile_from_page(responsive, "demo", avatar=False, banner=True)
    assert chosen is not None and chosen.url.endswith("/1500x500")
    with pytest.raises(ValueError, match="banner"):
        _profile_from_page(
            FakePage(
                banner_url=BANNER,
                banner_response_url="https://pbs.twimg.com/profile_banners/42/988/1500x500",
            ),
            "demo", avatar=False, banner=True,
        )
    no_banner = FakePage()
    assert _profile_from_page(no_banner, "demo", avatar=False, banner=True) == (None, None)
    with pytest.raises(ValueError, match="banner"):
        _profile_from_page(
            FakePage(banner_url=BANNER, banner_mime="text/html"),
            "demo", avatar=False, banner=True,
        )
    for bad in (
        "https://pbs.twimg.com/profile_images/42/987/600x200",
        "https://pbs.twimg.com/profile_banners/42/invalid/600x200",
        "https://pbs.twimg.com/profile_banners/42/987/other",
        "https://pbs.twimg.com.evil.test/profile_banners/42/987/600x200",
    ):
        with pytest.raises(ValueError, match="banner"):
            banner_media(bad, "demo", "image/jpeg")
    with pytest.raises(ValueError, match="banner"):
        _profile_from_page(
            FakePage(banner_url="https://pbs.twimg.com/profile_banners/42/987/600x200",
                     banner_mime="application/json"),
            "demo", avatar=True, banner=True,
        )


def test_browser_cookies_are_scoped_and_request_budget_blocks_extra_media():
    from twitstractormf._internal.scrape.avatar import _browser_cookies

    cookies = _browser_cookies(
        load_cookies_dict({"auth_token": "synthetic-secret", "ct0": "synthetic-csrf"})
    )
    assert {item["domain"] for item in cookies} == {".x.com"}
    page = FakePage()
    _avatar_from_page(page, "demo")
    route = page.routes[0]

    class FakeRoute:
        def __init__(self, url, kind="image"):
            self.request = SimpleNamespace(url=url, resource_type=kind, method="GET")
            self.action = ""

        def abort(self):
            self.action = "aborted"

        def continue_(self):
            self.action = "allowed"

    thumbnail = FakeRoute("https://pbs.twimg.com/media/other.jpg")
    route(thumbnail)
    assert thumbnail.action == "aborted"
    mutation = FakeRoute("https://x.com/i/api/graphql/unsafe", "xhr")
    mutation.request.method = "POST"
    route(mutation)
    assert mutation.action == "aborted"
    for _ in range(10):
        avatar = FakeRoute(AVATAR)
        route(avatar)
        assert avatar.action == "allowed"
    eleventh = FakeRoute(AVATAR)
    route(eleventh)
    assert eleventh.action == "aborted"


def test_avatar_cli_download_and_url_dry_run(monkeypatch, tmp_path: Path):
    cookie_path = tmp_path / "cookies.txt"
    cookie_path.write_text(
        ".x.com\tTRUE\t/\tTRUE\t0\tauth_token\tsynthetic\n", encoding="utf-8"
    )
    calls = []

    def fake_download(self, media, dest, **kwargs):
        calls.append(("download", media.id, dest, kwargs))
        folder = dest if dest.name == "profile" else dest / "profile"
        return DownloadOutcome(folder / media.filename(), DownloadStatus.DOWNLOADED)

    def fake_profile(self, username, *, include_avatar=True, include_banner=True):
        calls.append(("profile", username, include_avatar, include_banner))
        avatar = avatar_media(AVATAR, username) if include_avatar else None
        banner = banner_media(BANNER, username, "image/jpeg") if include_banner else None
        return Profile(
            username=username,
            profile_pic_url=avatar.url if avatar else None,
            profile_pic_media=avatar,
            banner_url=banner.url if banner else None,
            banner_media=banner,
        )

    monkeypatch.setattr(Twitscraper, "download", fake_download)
    monkeypatch.setattr(Twitscraper, "get_profile", fake_profile)
    base = ["@demo", "--profile-pic-only", "--cookies", str(cookie_path),
            "--dest", str(tmp_path / "dl")]
    result = CliRunner().invoke(app, base)
    assert result.exit_code == 0
    assert result.stdout.strip() == str(tmp_path / "dl" / "profile" / "demo_123.jpg")
    assert "summary —" in result.stderr
    assert calls[0] == ("profile", "demo", True, False)
    calls.clear()
    urls = CliRunner().invoke(
        app, ["demo", "--include", "profile", "--cookies", str(cookie_path),
              "--dest", str(tmp_path / "dl"), "--get-urls"]
    )
    assert urls.exit_code == 0
    assert urls.stdout.splitlines() == [AVATAR, BANNER]
    assert calls == [("profile", "demo", True, True)]
    calls.clear()
    result = CliRunner().invoke(app, [*base, "--get-urls"])
    assert result.exit_code == 0
    assert result.stdout.strip() == AVATAR
    assert calls == [("profile", "demo", True, False)]
    assert not (tmp_path / "dl").exists()
    calls.clear()
    both = CliRunner().invoke(
        app, ["demo", "--include", "profile", "--cookies", str(cookie_path),
              "--dest", str(tmp_path / "dl")]
    )
    assert both.exit_code == 0
    assert both.stdout.splitlines() == [
        str(tmp_path / "dl" / "profile" / "demo_123.jpg"),
        str(tmp_path / "dl" / "profile" / "demo_banner_987.jpg"),
    ]
    assert calls[0] == ("profile", "demo", True, True)
    assert len([call for call in calls if call[0] == "profile"]) == 1
    calls.clear()
    only_banner = CliRunner().invoke(
        app, ["demo", "--include", "banner", "--cookies", str(cookie_path),
              "--dest", str(tmp_path / "dl")]
    )
    assert only_banner.exit_code == 0
    assert only_banner.stdout.strip().endswith("demo_banner_987.jpg")
    assert calls[0] == ("profile", "demo", False, True)
    calls.clear()
    excluded_banner = CliRunner().invoke(
        app, ["demo", "--include", "profile", "--exclude", "banner",
              "--cookies", str(cookie_path), "--dest", str(tmp_path / "dl")]
    )
    assert excluded_banner.exit_code == 0
    assert excluded_banner.stdout.strip().endswith("demo_123.jpg")
    assert calls[0] == ("profile", "demo", True, False)
    calls.clear()
    shortcut = CliRunner().invoke(
        app, ["demo", "--profile", "--cookies", str(cookie_path),
              "--dest", str(tmp_path / "dl")]
    )
    assert shortcut.exit_code == 0
    assert shortcut.stdout.splitlines() == both.stdout.splitlines()
    assert calls[0] == ("profile", "demo", True, True)
    assert len([call for call in calls if call[0] == "profile"]) == 1
    calls.clear()
    avatar_only = CliRunner().invoke(
        app, ["demo", "--profile", "--exclude", "banner",
              "--cookies", str(cookie_path), "--dest", str(tmp_path / "dl")]
    )
    assert avatar_only.exit_code == 0
    assert avatar_only.stdout.strip().endswith("demo_123.jpg")
    assert calls[0] == ("profile", "demo", True, False)
    calls.clear()
    banner_only = CliRunner().invoke(
        app, ["demo", "--profile", "--exclude", "avatar",
              "--cookies", str(cookie_path), "--dest", str(tmp_path / "dl")]
    )
    assert banner_only.exit_code == 0
    assert banner_only.stdout.strip().endswith("demo_banner_987.jpg")
    assert calls[0] == ("profile", "demo", False, True)
    calls.clear()
    included = CliRunner().invoke(
        app, ["demo", "--profile", "--include", "banner",
              "--cookies", str(cookie_path), "--dest", str(tmp_path / "dl")]
    )
    assert included.exit_code == 0
    assert included.stdout.strip().endswith("demo_banner_987.jpg")
    assert "takes precedence" in included.stderr
    assert calls[0] == ("profile", "demo", False, True)
    calls.clear()
    templated_root = tmp_path / "templated"
    templated = CliRunner().invoke(
        app, ["demo", "--profile", "--directory-template", "{username}",
              "--cookies", str(cookie_path), "--dest", str(templated_root)]
    )
    assert templated.exit_code == 0
    assert templated.stdout.splitlines() == [
        str(templated_root / "demo" / "profile" / "demo_123.jpg"),
        str(templated_root / "demo" / "profile" / "demo_banner_987.jpg"),
    ]
    calls.clear()
    scrapmf_root = tmp_path / "scrapmf"
    scrapmf = CliRunner().invoke(
        app, ["demo", "--profile", "--directory-template",
              "{scrapmf_root}/{category}/{username}/{subcategory}",
              "--cookies", str(cookie_path), "--dest", str(scrapmf_root)]
    )
    assert scrapmf.exit_code == 0
    assert scrapmf.stdout.splitlines() == [
        str(scrapmf_root / "default" / "twitter" / "demo" / "profile" / "demo_123.jpg"),
        str(
            scrapmf_root / "default" / "twitter" / "demo" / "profile"
            / "demo_banner_987.jpg"
        ),
    ]
    assert not (scrapmf_root / "default" / "twitter" / "demo" / "profile" / "profile").exists()


def test_banner_absent_warns_without_fabricating_a_download(monkeypatch, tmp_path: Path):
    cookie_path = tmp_path / "cookies.txt"
    cookie_path.write_text(
        ".x.com\tTRUE\t/\tTRUE\t0\tauth_token\tsynthetic\n", encoding="utf-8"
    )
    monkeypatch.setattr(
        Twitscraper, "get_profile",
        lambda self, username, **kwargs: Profile(username=username),
    )
    monkeypatch.setattr(
        Twitscraper, "download", lambda *args, **kwargs: pytest.fail("download attempted")
    )
    result = CliRunner().invoke(
        app, ["demo", "--include", "banner", "--cookies", str(cookie_path),
              "--dest", str(tmp_path / "dl")]
    )
    assert result.exit_code == 0
    assert result.stdout == ""
    assert "no banner" in result.stderr
    assert not (tmp_path / "dl").exists()


def test_banner_versions_download_separately_with_archive(tmp_path: Path):
    old = banner_media(BANNER, "demo", "image/jpeg")
    new = banner_media(
        "https://pbs.twimg.com/profile_banners/42/988/600x200", "demo", "image/jpeg"
    )
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(
            200, headers={"content-type": "image/jpeg"}, content=b"\xff\xd8synthetic"
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        first = download_media(old, tmp_path, client=client, archive=True)
        second = download_media(new, tmp_path, client=client, archive=True)
        again = download_media(old, tmp_path, client=client, archive=True)
    assert [first.status, second.status, again.status] == [
        DownloadStatus.DOWNLOADED, DownloadStatus.DOWNLOADED, DownloadStatus.SKIPPED,
    ]
    assert [path.name for path in (first.path, second.path) if path is not None] == [
        "demo_banner_987.jpg", "demo_banner_988.jpg",
    ]
    assert all(
        path is not None and path.parent == tmp_path / "profile"
        for path in (first.path, second.path)
    )
    assert len(calls) == 2
    ledger = DownloadLedger(ledger_path_for(tmp_path))
    assert ledger.existing(old.post_id, 1) == first.path
    assert ledger.existing(new.post_id, 1) == second.path


def test_avatar_cli_stops_on_restriction(monkeypatch, tmp_path: Path):
    def restricted(*args, **kwargs):
        raise SiteRestriction("synthetic secret URL must never appear")

    monkeypatch.setattr(Twitscraper, "get_profile", restricted)
    cookies = tmp_path / "cookies.txt"
    cookies.write_text(".x.com\tTRUE\t/\tTRUE\t0\tauth_token\tsynthetic\n")
    result = CliRunner().invoke(
        app, ["@demo", "--profile-pic-only", "--cookies", str(cookies),
              "--dest", str(tmp_path / "dl"), "--get-urls", "--stop-on-restriction"]
    )
    assert result.exit_code == 1
    assert result.stdout == ""
    assert "restricted" in result.stderr
    assert "synthetic secret" not in result.stderr
    assert not (tmp_path / "dl").exists()


def test_scraper_avatar_facade_needs_auth_and_uses_verified_media(monkeypatch, tmp_path: Path):
    scraper = Twitscraper(cookies={"auth_token": "synthetic"})
    observed = avatar_media(AVATAR, "demo")
    monkeypatch.setattr(
        "twitstractormf._internal.scrape.listing.discover_profile",
        lambda username, jar, *, avatar, banner, **kwargs: (
            observed if avatar else None,
            banner_media(BANNER, username, "image/jpeg") if banner else None,
        ),
    )
    calls = []

    def fake_download(self, media, dest, **kwargs):
        calls.append((media, dest, kwargs))
        return DownloadOutcome(tmp_path / media.filename(), DownloadStatus.DOWNLOADED)

    monkeypatch.setattr(Twitscraper, "download", fake_download)
    profile = scraper.get_profile("demo")
    assert profile.profile_pic_media == observed
    assert profile.banner_media is not None
    outcome = scraper.download_profile_pic("demo", tmp_path, filename_template="{username}_profile")
    assert outcome.status is DownloadStatus.DOWNLOADED
    assert calls[0][0] == observed
    assert calls[0][2]["template"] == "{username}_profile"
    assert calls[0][2]["subcategory"] == "profile"
    assert scraper.get_profile("demo").banner_media is not None
    banner_outcome = scraper.download_banner("demo", tmp_path)
    assert banner_outcome.status is DownloadStatus.DOWNLOADED
    assert banner_outcome.path is not None
    assert banner_outcome.path.name == "demo_banner_987.jpg"
    assert calls[1][0].file_id == "987"
    assert observed.filename(template="{username}_{file_id}.{extension}", username="demo") == (
        "demo_123.jpg"
    )
    with pytest.raises(ValueError, match="authorized"):
        Twitscraper().get_profile("demo")


def test_scraper_missing_banner_is_skipped_without_transfer(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(
        "twitstractormf._internal.scrape.listing.discover_profile",
        lambda username, jar, *, avatar, banner, **kwargs: (None, None),
    )
    monkeypatch.setattr(
        Twitscraper, "download", lambda *args, **kwargs: pytest.fail("unexpected transfer")
    )
    scraper = Twitscraper(cookies={"auth_token": "synthetic"})
    outcome = scraper.download_banner("demo", tmp_path)
    assert outcome.status is DownloadStatus.SKIPPED
    assert outcome.path is None
    assert not list(tmp_path.iterdir())


def test_new_avatar_version_keeps_old_file_and_archive_record(tmp_path: Path):
    old = avatar_media("https://pbs.twimg.com/profile_images/123/old_200x200.jpg", "demo")
    new = avatar_media("https://pbs.twimg.com/profile_images/456/new_200x200.jpg", "demo")
    assert old.id != new.id
    assert old.post_id != new.post_id
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=b"\xff\xd8fake")

    legacy = tmp_path / "demo_profile.jpg"
    legacy.write_bytes(b"legacy-avatar")
    DownloadLedger(ledger_path_for(tmp_path)).record("demo_profile", 1, legacy)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        first = download_media(old, tmp_path, client=client, archive=True)
        second = download_media(new, tmp_path, client=client, archive=True)
        again = download_media(old, tmp_path, client=client, archive=True)
    assert first.status is DownloadStatus.DOWNLOADED
    assert second.status is DownloadStatus.DOWNLOADED
    assert again.status is DownloadStatus.SKIPPED
    assert len(calls) == 2
    assert legacy.read_bytes() == b"legacy-avatar"
    assert (tmp_path / "profile" / "demo_123.jpg").is_file()
    assert (tmp_path / "profile" / "demo_456.jpg").is_file()
    assert not (tmp_path / "demo_123.jpg").exists()
    assert first.path == tmp_path / "profile" / "demo_123.jpg"
    assert ledger_path_for(tmp_path).is_file()
    ledger = DownloadLedger(ledger_path_for(tmp_path))
    assert ledger.existing("demo_profile", 1) == legacy
    assert ledger.existing("demo_123", 1) == first.path
    assert ledger.existing("demo_456", 1) == second.path


def test_invalid_selection_or_missing_cookies_fails_before_browser(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(Twitscraper, "get_profile", lambda *args: pytest.fail("browser used"))
    monkeypatch.setattr(Twitscraper, "get_posts", lambda *args: pytest.fail("browser used"))
    result = CliRunner().invoke(app, ["@demo", "--dest", str(tmp_path / "dl")])
    assert result.exit_code == 1
    assert "requires --cookies" in result.stderr
    assert not (tmp_path / "dl").exists()
    for args in (
        ["--profile", "--exclude", "avatar,banner"],
        ["--profile", "--exclude", "profile"],
        ["--profile", "--profile-pic-only"],
    ):
        invalid = CliRunner().invoke(app, ["demo", *args, "--dest", str(tmp_path)])
        assert invalid.exit_code == 1
        assert invalid.stdout == ""
        assert not list(tmp_path.iterdir())
