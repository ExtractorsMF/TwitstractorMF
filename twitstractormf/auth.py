"""Local Netscape cookie loading; never log values or place cookies in fixtures."""

from __future__ import annotations

import time
from http.cookiejar import Cookie, CookieJar
from pathlib import Path
from typing import Any

from twitstractormf._internal.cookies.librewolf import BrowserCookieError, load_librewolf

_ALLOWED_DOMAINS = ("x.com", "twitter.com")
# Brave variants live in separate config roots; browser_cookie3's brave()
# shortcut only reads the default Brave-Browser profile.
_BRAVE_VARIANT_DIRS: dict[str, tuple[str, ...]] = {
    "brave-origin": ("Brave-Origin",),
    "brave-origin-beta": ("Brave-Origin-Beta",),
    "brave-origin-nightly": ("Brave-Origin-Nightly",),
    "brave-beta": ("Brave-Browser-Beta", "Brave-Beta"),
    "brave-nightly": ("Brave-Browser-Nightly",),
}
SUPPORTED_BROWSERS = frozenset(
    {
        "librewolf",
        "brave",
        "brave-browser",
        "brave-origin",
        "brave-origin-beta",
        "brave-origin-nightly",
        "brave-beta",
        "brave-nightly",
        "chrome",
        "chromium",
        "edge",
        "firefox",
        "opera",
        "vivaldi",
    }
)


def _load_brave_profile(
    profile_dirs: tuple[str, ...], domain: str, browser_cookie3: Any
) -> Any:
    """Read cookies from an explicit Brave profile root (Origin/Beta/Nightly)."""
    base = Path.home() / ".config" / "BraveSoftware"
    cookie_file: Path | None = None
    profile_root: Path | None = None
    for name in profile_dirs:
        root = base / name
        for candidate in (root / "Default" / "Cookies", root / "Cookies"):
            if candidate.is_file():
                cookie_file = candidate
                profile_root = root
                break
        if cookie_file is not None:
            break
    if cookie_file is None or profile_root is None:
        expected = base / profile_dirs[0] / "Default" / "Cookies"
        raise BrowserCookieError(
            f"no Brave profile at {expected}. "
            f"Is '{profile_dirs[0]}' installed, or is this a non-Linux layout?"
        )
    return browser_cookie3.Brave(
        str(cookie_file),
        domain_name=domain,
        key_file=str(profile_root / "Local State"),
    ).load()


def _brave_variant(profile_dirs: tuple[str, ...], browser_cookie3: Any) -> Any:
    def loader(*, domain_name: str) -> Any:
        return _load_brave_profile(profile_dirs, domain_name, browser_cookie3)

    return loader


def _is_x_host(host: str) -> bool:
    return any(
        host == allowed or host.endswith("." + allowed) for allowed in _ALLOWED_DOMAINS
    )


def _x_scoped_copy(cookie: Cookie) -> Cookie:
    """Copy an X-owned cookie so the x.com API can send it too."""
    return Cookie(
        version=0, name=cookie.name, value=cookie.value, port=None,
        port_specified=False, domain=".x.com", domain_specified=True,
        domain_initial_dot=True, path=cookie.path or "/", path_specified=True,
        secure=True, expires=cookie.expires, discard=cookie.discard,
        comment=None, comment_url=None,
        rest={"HttpOnly": "true"} if cookie.has_nonstandard_attr("HttpOnly") else {},
        rfc2109=False,
    )


def _canonicalize_x_cookies(jar: CookieJar) -> CookieJar:
    """Mirror twitter.com sessions onto x.com without forwarding to CDNs.

    A browser session may live only on ``.twitter.com``. X's GraphQL endpoint
    and browser flow use ``x.com``, so missing names get an x.com-scoped copy.
    Existing x.com values always win; non-X domains are dropped.
    """
    normalized = CookieJar()
    x_names: set[str] = set()
    twitter: list[Cookie] = []
    for cookie in jar:
        host = cookie.domain.lstrip(".").lower()
        if host == "x.com" or host.endswith(".x.com"):
            normalized.set_cookie(cookie)
            if host == "x.com":
                x_names.add(cookie.name)
        elif host == "twitter.com" or host.endswith(".twitter.com"):
            twitter.append(cookie)
    for cookie in twitter:
        if cookie.name in x_names:
            continue
        normalized.set_cookie(_x_scoped_copy(cookie))
        x_names.add(cookie.name)
    return normalized


def load_netscape_cookies(path: str | Path) -> CookieJar:
    source = Path(path).expanduser()
    jar = CookieJar()
    for line in source.read_text(encoding="utf-8").splitlines():
        if not line or (line.startswith("#") and not line.startswith("#HttpOnly_")):
            continue
        fields = line.split("\t")
        if len(fields) != 7:
            continue
        domain, _include_subdomains, cookie_path, secure, raw_expiry, name, value = fields
        http_only = domain.startswith("#HttpOnly_")
        domain = domain.removeprefix("#HttpOnly_")
        host = domain.lstrip(".").lower()
        if not _is_x_host(host):
            continue
        try:
            expiry = int(raw_expiry)
        except ValueError:
            continue
        # Some browser exports use milliseconds rather than Netscape's seconds.
        if expiry > 100_000_000_000:
            expiry //= 1000
        if expiry > 0 and expiry <= time.time():
            continue
        if not name or not value:
            continue
        jar.set_cookie(
            Cookie(
                version=0, name=name, value=value, port=None, port_specified=False,
                domain=domain, domain_specified=True, domain_initial_dot=domain.startswith("."),
                path=cookie_path or "/", path_specified=True, secure=secure.upper() == "TRUE",
                expires=expiry if expiry > 0 else None, discard=expiry <= 0,
                comment=None, comment_url=None,
                rest={"HttpOnly": "true"} if http_only else {},
                rfc2109=False,
            )
        )
    return _canonicalize_x_cookies(jar)


def load_cookies_dict(values: dict[str, str]) -> CookieJar:
    """Scope caller-provided X cookies to x.com, never the twimg.com CDN."""
    jar = CookieJar()
    for name, value in values.items():
        if not name or not value:
            continue
        jar.set_cookie(
            Cookie(
                version=0, name=name, value=value, port=None, port_specified=False,
                domain=".x.com", domain_specified=True, domain_initial_dot=True,
                path="/", path_specified=True, secure=True, expires=None, discard=False,
                comment=None, comment_url=None, rest={}, rfc2109=False,
            )
        )
    return jar


def load_from_browser(browser: str) -> CookieJar:
    """Load only X cookies; never write/export or log live session material."""
    browser = browser.lower()
    imported: list[Cookie]
    if browser == "librewolf":
        imported = list(load_librewolf())
    else:
        if browser not in SUPPORTED_BROWSERS:
            raise BrowserCookieError(
                "unsupported browser for --cookies-from-browser: "
                f"{browser} (use {', '.join(sorted(SUPPORTED_BROWSERS))})"
            )
        try:
            import browser_cookie3
        except ImportError as exc:
            raise BrowserCookieError(
                "browser-cookie3 is required; install twitstractormf[browser]"
            ) from exc
        if browser in {"brave", "brave-browser"}:
            brave = getattr(browser_cookie3, "brave", None)
            if not callable(brave):
                raise BrowserCookieError(
                    "browser cookies could not be read; use --cookies with a Netscape export"
                )
            loader = lambda *, domain_name: brave(domain_name=domain_name)  # noqa: E731
        elif browser in _BRAVE_VARIANT_DIRS:
            loader = _brave_variant(_BRAVE_VARIANT_DIRS[browser], browser_cookie3)
        else:
            shortcut = getattr(browser_cookie3, browser, None)
            if not callable(shortcut):
                raise BrowserCookieError(
                    "browser cookies could not be read; use --cookies with a Netscape export"
                )
            loader = lambda *, domain_name: shortcut(domain_name=domain_name)  # noqa: E731
        try:
            imported = list(loader(domain_name="x.com"))
        except BrowserCookieError:
            raise
        except Exception as exc:
            raise BrowserCookieError(
                "browser cookies could not be read; use --cookies with a Netscape export"
            ) from exc
        try:
            imported.extend(loader(domain_name="twitter.com"))
        except Exception:
            pass

    filtered = CookieJar()
    for cookie in imported:
        if _is_x_host(cookie.domain.lstrip(".").lower()):
            filtered.set_cookie(cookie)
    if not any(cookie.name == "auth_token" for cookie in filtered):
        raise BrowserCookieError(
            "no signed-in X session found in that browser; use --cookies with a Netscape export"
        )
    return _canonicalize_x_cookies(filtered)
