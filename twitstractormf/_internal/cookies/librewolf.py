"""Read LibreWolf's own SQLite profile without copying its cookies to disk."""

from __future__ import annotations

import configparser
import sqlite3
import time
from contextlib import closing
from http.cookiejar import Cookie, CookieJar
from pathlib import Path


class BrowserCookieError(ValueError):
    """Browser profile is unavailable or could not be read safely."""


def _profile_root(root: Path) -> Path:
    candidates = [root / "profiles.ini", *root.glob("*/profiles.ini")]
    found = [candidate for candidate in candidates if candidate.is_file()]
    if len(found) != 1:
        raise BrowserCookieError("LibreWolf profile configuration not found or ambiguous")
    return found[0].parent


def _cookie_db(root: Path) -> Path:
    location = _profile_root(root)
    config = configparser.ConfigParser()
    try:
        config.read(location / "profiles.ini", encoding="utf-8")
        profiles = [section for section in config.sections() if section.startswith("Profile")]
        candidates: list[tuple[bool, Path]] = []
        for name in profiles:
            section = config[name]
            raw_path = section["Path"]
            profile = (
                (location / raw_path) if section.get("IsRelative", "1") == "1"
                else Path(raw_path)
            ).resolve()
            if not profile.is_relative_to(location.resolve()):
                raise BrowserCookieError("LibreWolf profile path is outside its configuration")
            database = profile / "cookies.sqlite"
            if database.is_file() and not database.is_symlink():
                candidates.append((section.get("Default") == "1", database))
        preferred = [database for default, database in candidates if default]
        if len(preferred) == 1:
            return preferred[0]
        if len(candidates) == 1:
            return candidates[0][1]
        if not candidates:
            raise BrowserCookieError("LibreWolf cookie database was not found")
        raise BrowserCookieError("LibreWolf cookie profile is ambiguous")
    except (KeyError, OSError, configparser.Error) as exc:
        raise BrowserCookieError("LibreWolf profile configuration is invalid") from exc


def load_librewolf(root: Path | None = None) -> CookieJar:
    """Load X cookies from the default profile, without exporting or logging them."""
    if root is None:
        root = Path.home() / ".config" / "librewolf"
    database = _cookie_db(root.expanduser())
    jar = CookieJar()
    try:
        # Read-only SQLite handles the browser's WAL without copying credentials.
        with closing(
            sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=2)
        ) as connection:
            connection.execute("PRAGMA query_only=ON")
            rows = connection.execute(
                "SELECT host, path, isSecure, expiry, name, value, isHttpOnly "
                "FROM moz_cookies WHERE host IN ('x.com', '.x.com', 'twitter.com', '.twitter.com') "
                "OR host LIKE '%.x.com' OR host LIKE '%.twitter.com'"
            )
            for domain, path, secure, expiry, name, value, http_only in rows:
                hostname = str(domain).lstrip(".").lower()
                if not any(
                    hostname == base or hostname.endswith("." + base)
                    for base in ("x.com", "twitter.com")
                ):
                    continue
                if not name or not value or (expiry and expiry <= time.time()):
                    continue
                jar.set_cookie(
                    Cookie(
                        version=0, name=name, value=value, port=None, port_specified=False,
                        domain=domain, domain_specified=True,
                        domain_initial_dot=domain.startswith("."),
                        path=path or "/", path_specified=True, secure=bool(secure),
                        expires=int(expiry) if expiry else None, discard=not expiry,
                        comment=None, comment_url=None,
                        rest={"HttpOnly": "true"} if http_only else {},
                        rfc2109=False,
                    )
                )
    except sqlite3.OperationalError as exc:
        if getattr(exc, "sqlite_errorname", None) == "SQLITE_BUSY":
            raise BrowserCookieError(
                "LibreWolf cookie database is busy; close LibreWolf or use a Netscape export"
            ) from exc
        raise BrowserCookieError(
            "LibreWolf cookies could not be read; use --cookies with a Netscape export"
        ) from exc
    except (OSError, sqlite3.Error, TypeError, ValueError) as exc:
        raise BrowserCookieError(
            "LibreWolf cookies could not be read; use --cookies with a Netscape export"
        ) from exc
    return jar
