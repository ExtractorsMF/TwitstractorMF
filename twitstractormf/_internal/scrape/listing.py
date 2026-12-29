"""Live GraphQL discovery and transport are intentionally not available yet."""

from __future__ import annotations

from twitstractormf.models import Post, Profile


def list_posts(username: str, *, limit: int | None = None) -> list[Post]:
    raise NotImplementedError(
        "live X listing is not implemented; unresolved mixed videos need a verified MP4 source"
    )


def fetch_profile(username: str) -> Profile:
    raise NotImplementedError("live X profile lookup is not implemented")
