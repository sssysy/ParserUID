"""Instagram 多媒体数据结构、链接归一化与作品媒体构造。"""

from __future__ import annotations

from typing import Literal
from dataclasses import dataclass
from urllib.parse import urlparse
from collections.abc import Sequence

from .models import (
    DashStream,
    InstagramUser,
    InstagramProduct,
    InstagramCarouselItem,
    InstagramVideoVersion,
    InstagramImageVersions,
    trusted_media_url,
    parse_dash_manifest,
)
from ...core.exceptions import ParseException


@dataclass(frozen=True, slots=True)
class InstagramTarget:
    url: str
    shortcode: str
    kind: str


@dataclass(frozen=True, slots=True)
class InstagramMedia:
    kind: Literal["image", "video"]
    url: str
    audio_url: str | None = None
    fallback_url: str | None = None
    cover: str | None = None
    duration: float = 0.0


@dataclass(frozen=True, slots=True)
class InstagramPost:
    target: InstagramTarget
    title: str | None
    author: str | None
    author_id: str | None
    author_avatar: str | None
    text: str | None
    timestamp: int | None
    cover: str | None
    medias: tuple[InstagramMedia, ...]
    view_count: int | None = None
    like_count: int | None = None
    comment_count: int | None = None

    @property
    def is_video_post(self) -> bool:
        """只有全部条目都是视频时才使用视频卡片版式。"""
        return bool(self.medias) and all(item.kind == "video" for item in self.medias)


def parse_target(matched: str) -> InstagramTarget:
    raw = matched.strip()
    if not raw.lower().startswith(("http://", "https://")):
        raw = f"https://{raw}"
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower()
    parts = [part for part in parsed.path.split("/") if part]
    if host not in {"instagram.com", "www.instagram.com", "instagr.am"}:
        raise ValueError("非 Instagram 域名")
    if len(parts) < 2 or parts[0] not in {"p", "reel", "reels", "tv", "share"}:
        raise ValueError("Instagram 链接缺少作品路径")
    kind = parts[0]
    shortcode_index = 1
    if kind == "share":
        if len(parts) >= 3 and parts[1] in {"p", "reel", "reels", "tv"}:
            kind = "reel" if parts[1] == "reels" else parts[1]
            shortcode_index = 2
    shortcode = parts[shortcode_index].strip()
    if not shortcode or not all(char.isascii() and (char.isalnum() or char in "_-") for char in shortcode):
        raise ValueError("Instagram 链接缺少有效作品 ID")
    canonical_kind = "reel" if kind == "reels" else kind
    return InstagramTarget(
        url=f"https://www.instagram.com/{canonical_kind}/{shortcode}/",
        shortcode=shortcode,
        kind=canonical_kind,
    )


def parse_quality_height(quality: str | None) -> int | None:
    """将清晰度配置（如 1080p / auto）转为目标最大高度。"""
    value = (quality or "auto").strip().lower()
    if value == "auto":
        return None
    height = value.removesuffix("p")
    return int(height) if height.isdigit() and int(height) > 0 else None


def pick_image_url(
    versions: InstagramImageVersions | None,
    *,
    fallback_urls: Sequence[str] = (),
) -> str | None:
    """从候选图列表中选取分辨率最高的可信图片地址。"""
    best_url: str | None = None
    best_key = (-1, -1)
    if versions is not None:
        for index, candidate in enumerate(versions.candidates):
            if not trusted_media_url(candidate.url):
                continue
            key = (candidate.width * candidate.height, -index)
            if key > best_key:
                best_key = key
                best_url = candidate.url
    if best_url is not None:
        return best_url
    for url in fallback_urls:
        if trusted_media_url(url):
            return url
    return None


def pick_dash_video(streams: Sequence[DashStream], quality: str | None) -> DashStream | None:
    """按清晰度上限选取最合适的 DASH 视频轨。"""
    if not streams:
        return None
    max_height = parse_quality_height(quality)
    candidates = list(streams)
    if max_height is not None:
        within_limit = [stream for stream in candidates if stream.height > 0 and stream.height <= max_height]
        if within_limit:
            candidates = within_limit
    return max(candidates, key=lambda stream: (stream.height, stream.bandwidth, stream.width))


def pick_dash_audio(streams: Sequence[DashStream]) -> DashStream | None:
    """选取码率最高的 DASH 音轨。"""
    if not streams:
        return None
    return max(streams, key=lambda stream: stream.bandwidth)


def pick_progressive_video(versions: Sequence[InstagramVideoVersion], quality: str | None) -> str | None:
    """从渐进式 video_versions 中选取可信 MP4 直链。"""
    valid = [item for item in versions if trusted_media_url(item.url)]
    if not valid:
        return None
    max_height = parse_quality_height(quality)
    if max_height is not None:
        within_limit = [item for item in valid if item.height is not None and 0 < item.height <= max_height]
        if within_limit:
            valid = within_limit
    selected = max(valid, key=lambda item: ((item.height or 0), (item.width or 0)))
    return selected.url


def pick_author_avatar(user: InstagramUser | None) -> str | None:
    """优先取标准 profile_pic_url，缺失时回退 profile_image_uri。"""
    if user is None:
        return None
    for candidate in (user.profile_pic_url, user.profile_image_uri):
        if trusted_media_url(candidate):
            return candidate
    return None


def build_post(
    target: InstagramTarget,
    product: InstagramProduct,
    *,
    video_quality: str = "auto",
) -> InstagramPost:
    """将 Instagram 原始作品结构转换为标准 InstagramPost。"""
    items: Sequence[InstagramCarouselItem | InstagramProduct] = (
        product.carousel_media if product.carousel_media else (product,)
    )
    medias: list[InstagramMedia] = []
    for item in items:
        media = _build_media(item, video_quality=video_quality)
        if media is not None:
            medias.append(media)

    if not medias:
        raise ParseException("Instagram 作品没有可发送的媒体")

    user = product.user
    author = _clean_text(user.username if user else "") or _clean_text(user.full_name if user else "")
    author_id = _id_text(user.pk if user else None) or _id_text(user.id if user else None)
    text = _clean_text(product.caption.text if product.caption else "")
    title = author or text or _clean_text(product.title)
    cover = next(
        (item.cover for item in medias if item.kind == "video" and item.cover),
        None,
    ) or next(
        (item.url for item in medias if item.kind == "image"),
        None,
    )

    view_count: int | None = None
    like_count: int | None = None
    if not product.like_and_view_counts_disabled:
        for candidate in (product.view_count, product.play_count, product.ig_play_count):
            if candidate is not None and candidate > 0:
                view_count = candidate
                break
        if product.like_count is not None and product.like_count >= 0:
            like_count = product.like_count

    comment_count = product.comment_count if product.comment_count is not None and product.comment_count >= 0 else None

    return InstagramPost(
        target=target,
        title=title,
        author=author,
        author_id=author_id,
        author_avatar=pick_author_avatar(user),
        text=text,
        timestamp=product.taken_at if product.taken_at and product.taken_at > 0 else None,
        cover=cover,
        medias=tuple(medias),
        view_count=view_count,
        like_count=like_count,
        comment_count=comment_count,
    )


def _build_media(
    item: InstagramCarouselItem | InstagramProduct,
    *,
    video_quality: str,
) -> InstagramMedia | None:
    dash = parse_dash_manifest(item.video_dash_manifest)
    dash_video = pick_dash_video(dash.video_streams, video_quality)
    dash_audio = None if item.has_audio is False else pick_dash_audio(dash.audio_streams)
    progressive = pick_progressive_video(item.video_versions, video_quality)
    cover = pick_image_url(
        item.image_versions2,
        fallback_urls=(item.display_url, item.display_uri),
    )
    duration = item.video_duration if item.video_duration and item.video_duration > 0 else dash.duration

    if dash_video is not None and (dash_audio is not None or item.has_audio is False or progressive is None):
        return InstagramMedia(
            kind="video",
            url=dash_video.url,
            audio_url=dash_audio.url if dash_audio is not None else None,
            fallback_url=progressive,
            cover=cover,
            duration=duration,
        )
    if progressive is not None:
        return InstagramMedia(
            kind="video",
            url=progressive,
            fallback_url=dash_video.url if dash_video is not None else None,
            cover=cover,
            duration=duration,
        )
    if cover is not None:
        return InstagramMedia(kind="image", url=cover)
    return None


def _clean_text(value: str | None) -> str | None:
    if not value:
        return None
    cleaned = value.strip()
    return cleaned or None


def _id_text(value: str | int | None) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip()
    return cleaned or None
