"""Interpret CLI targets and content selection without I/O."""

from __future__ import annotations

import re
from urllib.parse import urlparse

VALID_TYPES = frozenset({"posts", "profile", "avatar", "banner"})
_PROFILE_ASSETS = frozenset({"avatar", "banner"})
_HANDLE = re.compile(r"[A-Za-z0-9_]{1,15}\Z")


def parse_target(target: str) -> str:
    if target.startswith("@"):
        username = target[1:]
    elif "://" in target:
        url = urlparse(target)
        host = (url.hostname or "").lower()
        valid_hosts = {"x.com", "www.x.com", "twitter.com", "www.twitter.com"}
        if url.scheme != "https" or host not in valid_hosts:
            raise ValueError("target must be an HTTPS x.com/twitter.com profile URL")
        segments = url.path.strip("/").split("/")
        if len(segments) not in {1, 2} or (len(segments) == 2 and segments[1] != "media"):
            raise ValueError("only profile URLs are supported at present")
        username = segments[0]
    else:
        username = target
    if not _HANDLE.fullmatch(username):
        raise ValueError("target must be an @username or X profile URL")
    return username


def _tokens(values: list[str] | None) -> list[str]:
    return [part.lower() for value in values or [] for part in value.replace(",", " ").split()]


def select_content(
    include: list[str] | None,
    exclude: list[str] | None,
    *,
    profile_pic_only: bool,
    profile: bool = False,
    photos_only: bool = False,
    videos_only: bool = False,
) -> tuple[set[str], bool]:
    requested, rejected = _tokens(include), _tokens(exclude)
    for kind in requested + rejected:
        if kind not in VALID_TYPES:
            raise ValueError(
                f"unknown content type: {kind!r} (valid: avatar, banner, posts, profile)"
            )
    if photos_only and videos_only:
        raise ValueError("choose either --photos-only or --videos-only")
    precedence_warning = include is not None and (
        profile_pic_only or profile or photos_only or videos_only
    )
    if include is not None:
        selected = set(requested)
    elif profile and profile_pic_only:
        raise ValueError("choose either --profile or --profile-pic-only")
    elif (profile or profile_pic_only) and (photos_only or videos_only):
        raise ValueError("choose a profile-only or a post-media-only shortcut")
    elif profile:
        selected = {"profile"}
    elif profile_pic_only:
        selected = {"avatar"}
    elif photos_only or videos_only:
        selected = {"posts"}
    else:
        selected = set(VALID_TYPES)

    def expand(kinds: set[str]) -> set[str]:
        if "profile" not in kinds:
            return kinds
        return (kinds - {"profile"}) | set(_PROFILE_ASSETS)

    selected = expand(selected) - expand(set(rejected))
    if not selected:
        raise ValueError("content selection is empty after --exclude")
    return selected, precedence_warning
