"""Bounded streaming transfer of an already resolved X CDN media URL."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import httpx

from twitstractormf._internal.download.urls import is_valid_media_url
from twitstractormf.models import Media
from twitstractormf.safety import SiteRestriction

_IMAGE_MIME = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "gif": "image/gif",
}


class TransferBlocked(Exception):
    """The response or input cannot safely be used as a media file."""


def _check_media(media: Media) -> str:
    if media.type == "video":
        expected = "video/mp4" if media.ext == "mp4" else None
    else:
        expected = _IMAGE_MIME.get(media.ext)
    if expected is None or not is_valid_media_url(media.url, video=media.type == "video"):
        raise TransferBlocked("unverified media URL or extension")
    return expected


def transfer_media(
    media: Media,
    out: Path,
    *,
    client: httpx.Client | None = None,
    stop_on_restriction: bool = False,
    overwrite: bool = False,
    max_bytes: int = 512 * 1024 * 1024,
) -> bool:
    """Stream atomically; return False if an existing final file was preserved.

    Redirects are never followed (even when an injected client enables them).
    A unique temporary file prevents parallel writes from sharing a `.part`.
    No exceptions include response URLs or headers; callers must not print
    exception payloads from third-party clients.
    """
    expected = _check_media(media)
    if max_bytes < 1:
        raise ValueError("max_bytes must be positive")
    if out.is_symlink():
        raise TransferBlocked("output is a symlink")
    if out.exists() and not overwrite:
        return False

    owned = client is None
    if client is None:
        client = httpx.Client(timeout=30.0, trust_env=False)
    temporary: Path | None = None
    try:
        with client.stream("GET", media.url, follow_redirects=False) as response:
            if response.status_code in (401, 403, 429):
                if stop_on_restriction:
                    raise SiteRestriction("X media access was restricted")
                raise TransferBlocked("X media access was restricted")
            if response.is_redirect or response.status_code != 200:
                raise TransferBlocked("X media response was not successful")
            mime = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            if mime != expected:
                raise TransferBlocked("X media response has unexpected content type")
            length = response.headers.get("content-length")
            if length and length.isdecimal() and int(length) > max_bytes:
                raise TransferBlocked("X media response exceeds size limit")
            out.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="wb", prefix=f".{out.name}.", suffix=".part",
                dir=out.parent, delete=False,
            ) as stream:
                temporary = Path(stream.name)
                size = 0
                for chunk in response.iter_bytes(chunk_size=64 * 1024):
                    size += len(chunk)
                    if size > max_bytes:
                        raise TransferBlocked("X media response exceeds size limit")
                    stream.write(chunk)
            if size == 0 or (length and length.isdecimal() and size != int(length)):
                raise TransferBlocked("X media response is incomplete")
        if out.is_symlink():
            raise TransferBlocked("output became a symlink")
        if overwrite:
            temporary.replace(out)
        else:
            try:
                # Do not overwrite a file created concurrently by another job.
                os.link(temporary, out)
            except FileExistsError:
                return False
        return True
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        if owned:
            client.close()
