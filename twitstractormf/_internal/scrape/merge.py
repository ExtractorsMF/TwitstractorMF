"""Reconcile parsed photo/video pages without guessing missing media URLs.

The photo timeline can describe a mixed carousel but omit the video's variants.
Only an independently parsed, author-verified media item with the SAME tweet ID
and platform media ID may fill that gap. Different posts or media IDs never match.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from twitstractormf._internal.parsing.timeline import TimelinePage, UnresolvedMedia
from twitstractormf.models import Post


@dataclass
class MergedTimeline:
    posts: list[Post] = field(default_factory=list)
    unresolved: list[UnresolvedMedia] = field(default_factory=list)


def merge_timeline_pages(
    photo_pages: list[TimelinePage], video_pages: list[TimelinePage]
) -> MergedTimeline:
    """Union posts by tweet ID and media by platform ID, preserving carousel slots."""
    ordered: dict[str, Post] = {}
    missing: dict[tuple[str, int, str], UnresolvedMedia] = {}

    for page in [*photo_pages, *video_pages]:
        for item in page.unresolved:
            missing[(item.post_id, item.index, item.media_id)] = item

        for post in page.posts:
            if post.id not in ordered:
                ordered[post.id] = post.model_copy(deep=True)
                continue

            merged = ordered[post.id]
            for candidate in post.media:
                if candidate.file_id and any(
                    current.file_id == candidate.file_id for current in merged.media
                ):
                    continue

                slot = next(
                    (
                        item.index for item in missing.values()
                        if item.post_id == post.id
                        and item.media_id
                        and item.media_id == candidate.file_id
                        and (
                            (item.reason == "no_mp4_variant" and candidate.type == "video")
                            or (item.reason != "no_mp4_variant" and candidate.type == "image")
                        )
                    ),
                    candidate.index,
                )
                if slot == candidate.index and any(
                    item.post_id == post.id
                    and item.index == slot
                    and item.media_id
                    and item.media_id != candidate.file_id
                    for item in missing.values()
                ):
                    # Two different platform IDs claim one carousel slot. The
                    # candidate cannot silently replace the unresolved original.
                    continue
                if any(current.index == slot for current in merged.media):
                    missing[(post.id, slot, candidate.file_id)] = UnresolvedMedia(
                        post.id, slot, candidate.file_id, "media_index_conflict"
                    )
                    continue
                # A video-only source may label its only item post_id rather than
                # post_id_1. The photo source owns carousel order and naming.
                multi = bool(merged.media) or any(
                    item.post_id == post.id and item.media_id == candidate.file_id
                    and item.index != candidate.index
                    for item in missing.values()
                )
                stable_id = f"{post.id}_{slot}" if multi else candidate.id
                merged.media.append(candidate.model_copy(update={"id": stable_id, "index": slot}))

    for post in ordered.values():
        post.media.sort(key=lambda media: media.index)
        if len(post.media) > 1:
            post.media = [
                media.model_copy(update={"id": f"{post.id}_{media.index}"})
                for media in post.media
            ]

    unresolved: list[UnresolvedMedia] = []
    for item in missing.values():
        existing = ordered.get(item.post_id)
        if existing is not None and any(
            item.media_id
            and media.file_id == item.media_id
            and media.index == item.index
            and item.reason != "media_index_conflict"
            for media in existing.media
        ):
            continue
        unresolved.append(item)
    return MergedTimeline(posts=list(ordered.values()), unresolved=unresolved)
