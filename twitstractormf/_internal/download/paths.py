"""Pure media subfolder rules; no filesystem side effects."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit

from twitstractormf.models import Media

CONTENT_DIRS = frozenset({"photos", "videos", "profile", "posts"})


def _is_profile_media(media: Media, subcategory: str) -> bool:
    if subcategory == "profile" or media.id.endswith("_profile"):
        return True
    path = urlsplit(media.url).path
    return path.startswith(("/profile_images/", "/profile_banners/"))


def _split_subfolder(
    media: Media, dest: Path, *, subcategory: str = "posts"
) -> str | None:
    """Respect a caller-chosen content directory; otherwise group by media type."""
    if _is_profile_media(media, subcategory):
        return None if dest.name == "profile" else "profile"
    if dest.name in CONTENT_DIRS:
        return None
    return "videos" if media.type == "video" else "photos"
