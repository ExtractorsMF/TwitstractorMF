"""Bounded streaming transfer of an already resolved X CDN media URL."""

from __future__ import annotations

import os
import random
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

import httpx

from twitstractormf._backend import CurlClient, is_transient_error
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
_DEFAULT_ATTEMPTS = 3
_DEFAULT_BACKOFF_S = 1.0
_MAX_RETRY_AFTER_S = 300.0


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


def _retry_after_seconds(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        seconds = float(value.strip())
    except ValueError:
        return None
    if seconds <= 0 or seconds != seconds or seconds == float("inf"):
        return None
    return min(seconds, _MAX_RETRY_AFTER_S)


def _backoff_delay(attempt: int, base_s: float) -> float:
    delay = base_s * (2**attempt)
    return max(0.0, delay * random.uniform(0.8, 1.2))


def transfer_media(
    media: Media,
    out: Path,
    *,
    client: httpx.Client | CurlClient | None = None,
    stop_on_restriction: bool = False,
    overwrite: bool = False,
    max_bytes: int = 512 * 1024 * 1024,
    attempts: int = _DEFAULT_ATTEMPTS,
    backoff_base_s: float = _DEFAULT_BACKOFF_S,
    sleep: Callable[[float], None] | None = None,
    before_retry: Callable[[], None] | None = None,
) -> bool:
    """Stream atomically; return False if an existing final file was preserved.

    Redirects are never followed (even when an injected client enables them).
    Only transient 5xx responses and network transport errors are retried, with
    bounded exponential backoff/jitter; 401/403/429 restrictions and other 4xx
    failures stop immediately. A unique temporary file prevents parallel writes
    from sharing a `.part`, and partial files are removed between attempts. No
    exceptions include response URLs or headers; callers must not print
    exception payloads from third-party clients.
    """
    expected = _check_media(media)
    if max_bytes < 1:
        raise ValueError("max_bytes must be positive")
    if isinstance(attempts, bool) or not isinstance(attempts, int) or attempts < 1:
        raise ValueError("attempts must be a positive integer")
    if backoff_base_s < 0:
        raise ValueError("backoff base must be nonnegative")
    if out.is_symlink():
        raise TransferBlocked("output is a symlink")
    if out.exists() and not overwrite:
        return False

    sleeper = sleep if sleep is not None else (lambda seconds: time.sleep(seconds))
    owned = client is None
    if client is None:
        client = httpx.Client(timeout=30.0, trust_env=False)
    try:
        for attempt in range(attempts):
            if attempt and before_retry is not None:
                before_retry()
            temporary: Path | None = None
            transient_status = False
            retry_after: float | None = None
            try:
                with client.stream(
                    "GET", media.url, follow_redirects=False
                ) as response:
                    if response.status_code in (401, 403, 429):
                        if stop_on_restriction:
                            raise SiteRestriction("X media access was restricted")
                        raise TransferBlocked("X media access was restricted")
                    if 500 <= response.status_code < 600:
                        transient_status = True
                        retry_after = _retry_after_seconds(
                            response.headers.get("retry-after")
                        )
                    elif response.is_redirect or response.status_code != 200:
                        raise TransferBlocked("X media response was not successful")
                    else:
                        mime = (
                            response.headers.get("content-type", "")
                            .split(";", 1)[0].strip().lower()
                        )
                        if mime != expected:
                            raise TransferBlocked(
                                "X media response has unexpected content type"
                            )
                        length = response.headers.get("content-length")
                        if length and length.isdecimal() and int(length) > max_bytes:
                            raise TransferBlocked(
                                "X media response exceeds size limit"
                            )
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
                                    raise TransferBlocked(
                                        "X media response exceeds size limit"
                                    )
                                stream.write(chunk)
                        if size == 0 or (
                            length and length.isdecimal() and size != int(length)
                        ):
                            raise TransferBlocked("X media response is incomplete")
                if transient_status:
                    if attempt + 1 >= attempts:
                        raise TransferBlocked("X media response was not successful")
                    delay = (
                        retry_after
                        if retry_after is not None
                        else _backoff_delay(attempt, backoff_base_s)
                    )
                    sleeper(delay)
                    continue
                if temporary is None:
                    raise TransferBlocked("X media temporary file was not created")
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
            except (httpx.HTTPError, OSError) as exc:
                if not is_transient_error(exc) or attempt + 1 >= attempts:
                    raise
                sleeper(_backoff_delay(attempt, backoff_base_s))
                continue
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
        raise TransferBlocked("X media response was not successful")
    finally:
        if owned:
            client.close()
