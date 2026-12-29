"""Small, explicit allowlist for X media returned by the observed payloads."""

from __future__ import annotations

from urllib.parse import urlparse


def is_valid_media_url(url: str, *, video: bool = False) -> bool:
    try:
        parsed = urlparse(url)
        port = parsed.port
    except ValueError:
        return False
    if (
        parsed.scheme != "https"
        or parsed.username
        or parsed.password
        or port not in (None, 443)
        or not parsed.path.startswith("/")
        or parsed.fragment
    ):
        return False
    return (parsed.hostname or "").lower() == ("video.twimg.com" if video else "pbs.twimg.com")
