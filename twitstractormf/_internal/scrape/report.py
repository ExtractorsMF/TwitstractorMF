"""Coverage and outcome accounting, independent of presentation."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class ScrapeReport:
    posts: int = 0
    media: int = 0
    pages_fetched: int = 0
    excluded: int = 0
    unresolved: int = 0
    truncated: bool = False
    stop_reason: str = ""
    api_error: str = ""
    downloaded: int = 0
    skipped: int = 0
    failed: int = 0
    filtered: int = 0
    profile_pic: bool = False
    banner: bool = False
