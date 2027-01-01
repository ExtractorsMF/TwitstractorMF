"""Resolve CLI directory templates without escaping the destination root."""

from __future__ import annotations

from pathlib import Path

from twitstractormf.template import render_directory


def render_dest(
    base: Path,
    template: str | None,
    *,
    username: str,
    subcategory: str,
) -> Path:
    """Render a per-media destination directory under ``base``."""
    if not template:
        return base
    relative = render_directory(
        template,
        username=username,
        category="twitter",
        subcategory=subcategory,
    )
    dest = base / relative
    if not dest.resolve().is_relative_to(base.resolve()):
        raise ValueError("--directory-template resolves outside --dest")
    return dest


def validate_directory_template(base: Path, template: str | None, username: str) -> None:
    # Validate before cookies/browser/network so a broken template cannot waste
    # an authenticated page visit.
    for subcategory in ("posts", "photos", "videos", "profile"):
        render_dest(base, template, username=username, subcategory=subcategory)
