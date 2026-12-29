"""One-response diagnostic: stdin JSON, no timeline requests or saved payloads.

Optional CDN download is limited to one image; temporary by default, or
preserved only when an explicit destination is supplied.
The caller must obtain the response with an authorized, bounded navigation.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

from twitstractormf._internal.parsing.verified_photo import parse_verified_photo_page
from twitstractormf.downloader import DownloadStatus, download_media
from twitstractormf.safety import SiteRestriction


def inspect(
    payload: dict[str, Any],
    username: str,
    *,
    download_one: bool = False,
    dest: Path | None = None,
) -> dict[str, Any]:
    if dest is not None and not download_one:
        raise ValueError("destination requires --download-one")
    result: dict[str, Any] = {"ownerValidated": False, "downloadStatus": "not_attempted"}
    if payload.get("errors"):
        result["restricted"] = True
        return result
    try:
        page = parse_verified_photo_page(payload, username=username)
    except ValueError:
        return result
    result["ownerValidated"] = True
    images = [media for post in page.posts for media in post.media if media.type == "image"]
    result.update(
        parsedPosts=len(page.posts),
        imageCandidates=len(images),
        unresolvedCount=len(page.unresolved),
        coverage="partial_first_page",
    )
    if download_one and images:
        def transfer(directory: Path) -> None:
            outcome = download_media(
                images[0], directory, stop_on_restriction=True, max_bytes=20 * 1024 * 1024
            )
            result["downloadStatus"] = outcome.status.value
            if outcome.status is DownloadStatus.DOWNLOADED and outcome.path:
                signatures = {
                    "jpg": b"\xff\xd8",
                    "jpeg": b"\xff\xd8",
                    "png": b"\x89PNG\r\n\x1a\n",
                    "webp": b"RIFF",
                    "gif": b"GIF8",
                }
                with outcome.path.open("rb") as stream:
                    header = stream.read(12)
                valid = header.startswith(signatures[images[0].ext])
                result["signatureMatches"] = valid
                if not valid:
                    outcome.path.unlink()
                    result["downloadStatus"] = "failed"
                else:
                    result["bytes"] = outcome.path.stat().st_size
                    result["saved"] = dest is not None

        if dest is None:
            with tempfile.TemporaryDirectory(
                prefix="twitstractormf-probe-", dir="/tmp/opencode"
            ) as temporary:
                transfer(Path(temporary))
        else:
            transfer(dest)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("username")
    parser.add_argument("--download-one", action="store_true")
    parser.add_argument("--dest", type=Path, help="Keep the verified image in this directory")
    args = parser.parse_args()
    if args.dest is not None and not args.download_one:
        parser.error("--dest requires --download-one")
    try:
        payload = json.load(sys.stdin)
        if not isinstance(payload, dict):
            raise ValueError("not a JSON object")
        result = inspect(payload, args.username, download_one=args.download_one, dest=args.dest)
    except SiteRestriction:
        result = {"restricted": True, "downloadStatus": "aborted"}
    except Exception as exc:
        # Never print raw third-party errors: they can contain signed media URLs.
        result = {"errorType": type(exc).__name__, "downloadStatus": "aborted"}
    print(json.dumps(result))


if __name__ == "__main__":
    main()
