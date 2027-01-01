"""Small gallery-dl-style template renderer with safe single-component filenames."""

from __future__ import annotations

import re
from datetime import datetime

from twitstractormf.models import sanitize_filename

_TOKEN = re.compile(r"\{([A-Za-z_][A-Za-z_0-9]*)(?::([^}]+))?\}")


def render_filename(
    template: str,
    *,
    post_id: str,
    media_id: str,
    username: str,
    category: str = "twitter",
    subcategory: str = "posts",
    extension: str = "jpg",
    num: int = 1,
    date_iso: str | None = None,
    version: str = "",
    file_id: str = "",
) -> str:
    replacements = {
        "post_id": post_id,
        "media_id": media_id,
        "username": username,
        "category": category,
        "subcategory": subcategory,
        "extension": extension.lstrip("."),
        "ext": extension.lstrip("."),
        "version": version,
        "file_id": file_id,
    }

    def substitute(match: re.Match[str]) -> str:
        name, fmt = match.groups()
        if name == "num":
            if fmt and not re.fullmatch(r"0?\d+d", fmt):
                raise ValueError("unsupported numeric template format")
            return format(num, fmt) if fmt else str(num)
        if name == "date":
            if not date_iso:
                raise ValueError("date template requires a publication timestamp")
            try:
                return datetime.fromisoformat(date_iso.replace("Z", "+00:00")).strftime(
                    fmt or "%Y-%m-%d"
                )
            except ValueError as exc:
                raise ValueError("invalid publication timestamp") from exc
        if name not in replacements or fmt:
            raise ValueError(f"unsupported filename placeholder: {name}")
        return replacements[name]

    if "/" in template or "\\" in template:
        raise ValueError("filename template must be a single path component")
    result = _TOKEN.sub(substitute, template)
    if "{" in result or "}" in result:
        raise ValueError("unresolved filename placeholder")
    return sanitize_filename(result)


def render_directory(
    template_parts: list[str] | str,
    *,
    username: str,
    category: str = "twitter",
    subcategory: str = "posts",
    scrapmf_root: str = "default",
) -> str:
    """Render a relative layout; a downloader must still enforce containment under --dest."""
    template = "/".join(template_parts) if isinstance(template_parts, list) else template_parts
    values = {
        "username": sanitize_filename(username),
        "user": sanitize_filename(username),
        "category": sanitize_filename(category),
        "subcategory": sanitize_filename(subcategory),
        "scrapmf_root": sanitize_filename(scrapmf_root),
        "scarpmf_root": sanitize_filename(scrapmf_root),
    }

    def substitute(match: re.Match[str]) -> str:
        key, fmt = match.groups()
        if key not in values or fmt:
            raise ValueError(f"unsupported directory placeholder: {key}")
        return values[key]

    rendered = _TOKEN.sub(substitute, template)
    if (
        rendered.startswith("/")
        or "\\" in rendered
        or any(part in {".", "..", ""} for part in rendered.split("/"))
    ):
        raise ValueError("directory template must be relative and contained")
    return rendered
