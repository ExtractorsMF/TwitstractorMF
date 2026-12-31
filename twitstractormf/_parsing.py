"""Compatibility import surface for pure timeline parsing."""

from twitstractormf._internal.parsing.timeline import (
    TimelinePage,
    UnresolvedMedia,
    parse_timeline_page,
)

__all__ = ["TimelinePage", "UnresolvedMedia", "parse_timeline_page"]
