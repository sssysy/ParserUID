"""X 多媒体内容提取与卡片内容生成。"""

from __future__ import annotations

from collections.abc import Callable

from .models import XMedia, XTweet
from ...core.models import ContentItem, TextContent
from ...delivery.models import DeliveryEntry


def media_content(
    media: XMedia,
    *,
    create_image: Callable[[str], ContentItem],
    create_video: Callable[..., ContentItem],
    create_dynamic: Callable[[str], ContentItem | DeliveryEntry],
) -> ContentItem | DeliveryEntry | None:
    if media.kind == "photo":
        return create_image(media.source_url)
    if media.kind == "animated_gif":
        if media.best_variant is None:
            return create_image(media.source_url) if media.source_url else None
        return create_dynamic(media.best_variant.url)
    best = media.best_variant
    if best is None:
        return None
    fallbacks = tuple(
        item.url
        for item in sorted(media.mp4_variants, key=lambda item: item.bitrate, reverse=True)
        if item.url != best.url
    )
    return create_video(
        best.url,
        cover_url=media.cover_url or None,
        duration=media.duration,
        fallback_urls=fallbacks,
    )


def tweet_contents(
    tweet: XTweet,
    *,
    create_image: Callable[[str], ContentItem],
    create_video: Callable[..., ContentItem],
    create_dynamic: Callable[[str], ContentItem | DeliveryEntry],
    create_graphic: Callable[[str], ContentItem],
    translation: str = "",
) -> list[ContentItem | DeliveryEntry]:
    contents: list[ContentItem | DeliveryEntry] = []
    if tweet.article_cover_url:
        contents.append(create_graphic(tweet.article_cover_url))
    if tweet.article_blocks:
        pending_text: list[str] = []

        def flush_text() -> None:
            if not pending_text:
                return
            contents.append(TextContent("\n\n".join(pending_text)))
            pending_text.clear()

        for block in tweet.article_blocks:
            if block.kind == "media":
                if block.media is None:
                    continue
                item = media_content(
                    block.media,
                    create_image=create_image,
                    create_video=create_video,
                    create_dynamic=create_dynamic,
                )
                if item is not None:
                    flush_text()
                    contents.append(item)
            elif block.text:
                pending_text.append(block.text)
        flush_text()
    elif translation:
        contents.append(TextContent(f"Grok 翻译：\n{translation}"))
    elif tweet.text:
        contents.append(TextContent(tweet.text))
    for media in tweet.media:
        item = media_content(
            media,
            create_image=create_image,
            create_video=create_video,
            create_dynamic=create_dynamic,
        )
        if item is not None:
            contents.append(item)
    return contents


def description_contents(tweet: XTweet, *, translation: str = "") -> list[str]:
    """收集卡片显示的文本段落；有译文时仅展示译文。"""
    if translation:
        return [f"Grok 翻译：\n{translation}"]
    lines: list[str] = []
    if tweet.article_blocks:
        for block in tweet.article_blocks:
            if block.kind != "media" and block.text:
                lines.append(block.text)
    elif tweet.text:
        lines.append(tweet.text)
    return lines


def first_image_url(tweet: XTweet) -> str:
    if tweet.article_cover_url:
        return tweet.article_cover_url
    for media in tweet.media:
        if media.kind == "photo" and media.source_url:
            return media.source_url
    return ""


def first_cover_url(tweet: XTweet) -> str:
    """卡片优先使用静态封面或图片。"""
    for media in tweet.media:
        if media.kind == "photo" and media.source_url:
            return media.source_url
    for media in tweet.media:
        if media.cover_url:
            return media.cover_url
    return tweet.article_cover_url
