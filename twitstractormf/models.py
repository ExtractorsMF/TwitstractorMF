"""Stable, network-independent models shared by the library and CLI."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator

MediaType = Literal["image", "video"]


def sanitize_filename(value: str) -> str:
    """Reduce untrusted text to one harmless filename component."""
    safe = re.sub(r'[\/\\?*|<>:"\x00-\x1f\x7f]', "_", value).strip(" .")
    safe = re.sub(r"_+", "_", safe)
    return safe if safe not in {"", ".", ".."} else "_"


class Media(BaseModel):
    id: str
    post_id: str
    index: int = Field(ge=1)
    type: MediaType
    url: str
    ext: str
    width: int | None = None
    height: int | None = None
    file_id: str = ""
    fallback_urls: list[str] = Field(default_factory=list)

    @field_validator("ext")
    @classmethod
    def normalize_ext(cls, value: str) -> str:
        return value.lower().lstrip(".")

    def filename(
        self,
        *,
        prefix: str | None = None,
        template: str | None = None,
        username: str | None = None,
        category: str = "twitter",
        subcategory: str = "posts",
        date_iso: str | None = None,
        version: str | None = None,
        file_id: str | None = None,
    ) -> str:
        """Render either a family-compatible template or stable post-based filename."""
        if template:
            from twitstractormf.template import render_filename

            return render_filename(
                template,
                post_id=self.post_id,
                media_id=file_id or self.file_id or self.id,
                username=username or self.post_id,
                category=category,
                subcategory=subcategory,
                extension=self.ext,
                num=self.index,
                date_iso=date_iso,
                version=version or "",
                file_id=file_id or self.file_id,
            )
        is_profile = (
            subcategory == "profile"
            or self.id.endswith("_profile")
            or self.url.startswith("https://pbs.twimg.com/profile_images/")
            or self.url.startswith("https://pbs.twimg.com/profile_banners/")
        )
        if is_profile:
            return f"{sanitize_filename(self.id)}.{self.ext}"
        from twitstractormf.template import render_filename

        default_template = (
            "{date:%Y-%m-%d}_{post_id}_{num:02d}.{extension}"
            if date_iso
            else "{post_id}_{num:02d}.{extension}"
        )
        return render_filename(
            default_template,
            post_id=self.post_id,
            media_id=file_id or self.file_id or self.id,
            username=username or self.post_id,
            category=category,
            subcategory=subcategory,
            extension=self.ext,
            num=self.index,
            date_iso=date_iso,
            version=version or "",
            file_id=file_id or self.file_id,
        )


class Post(BaseModel):
    id: str
    permalink: str
    username: str
    caption: str | None = None
    datetime_iso: str | None = None
    datetime_display: str | None = None
    like_count: int = 0
    reply_count: int = 0
    media: list[Media] = Field(default_factory=list)

    @property
    def is_carousel(self) -> bool:
        return len(self.media) > 1

    def primary_media(self) -> Media | None:
        return self.media[0] if self.media else None


class Profile(BaseModel):
    username: str
    user_id: str | None = None
    profile_pic_url: str | None = None
    profile_pic_media: Media | None = None
    banner_url: str | None = None
    banner_media: Media | None = None
