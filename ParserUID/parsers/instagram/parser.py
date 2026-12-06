"""Instagram 帖子、Reels 与视频链接解析器。"""

from __future__ import annotations

import re
import asyncio
import hashlib
from typing import ClassVar
from pathlib import Path
from collections.abc import Sequence

from gsuid_core.logger import logger

from ..base import BaseParser, handle
from .media import (
    InstagramPost,
    InstagramMedia,
    InstagramTarget,
    build_post,
    parse_target,
)
from .client import InstagramClient, AsyncCurlClientLike
from .models import InstagramProduct
from ..config import ParserItemConfig
from ...core.config import MAX_CARD_IMAGE_BLOCKS
from ...core.models import Platform, ContentItem, VideoContent
from ...media.ffmpeg import FFmpegUnavailable, merge_av
from ...render.blocks import build_image_blocks
from ...render.models import Metric, ImageBlock
from ...core.exceptions import ParseException, DownloadException
from ...core.text_utils import format_num


class InstagramParser(BaseParser):
    platform: ClassVar[Platform] = Platform(
        name="instagram",
        display_name="Instagram",
    )

    def __init__(self, config: ParserItemConfig | None = None) -> None:
        super().__init__(config)
        self._ig_client = InstagramClient()

    @property
    def media_headers(self) -> dict[str, str]:
        return {
            "Origin": "https://www.instagram.com",
            "Referer": "https://www.instagram.com/",
        }

    @property
    def ig_headers(self) -> dict[str, str]:
        headers = self.media_headers
        cookie = self.get_config_value("cookie").strip()
        if cookie:
            headers["Cookie"] = cookie
        return headers

    @handle(
        "instagram.com/p/",
        r"(?<![A-Za-z0-9.-])https?://(?:www\.)?instagram\.com/p/(?P<code>[A-Za-z0-9_-]+)",
    )
    @handle(
        "instagram.com/reel",
        r"(?<![A-Za-z0-9.-])https?://(?:www\.)?instagram\.com/reels?/(?P<code>[A-Za-z0-9_-]+)",
    )
    @handle(
        "instagram.com/tv/",
        r"(?<![A-Za-z0-9.-])https?://(?:www\.)?instagram\.com/tv/(?P<code>[A-Za-z0-9_-]+)",
    )
    @handle(
        "instagram.com/share/",
        r"(?<![A-Za-z0-9.-])https?://(?:www\.)?instagram\.com/share/(?:(?:p|reels?|tv)/)?(?P<code>[A-Za-z0-9_-]+)",
    )
    @handle(
        "instagr.am/",
        r"(?<![A-Za-z0-9.-])https?://(?:www\.)?instagr\.am/(?:p|reels?|tv)/(?P<code>[A-Za-z0-9_-]+)",
    )
    async def _parse(self, searched: re.Match[str]) -> Sequence[ContentItem]:
        try:
            target = parse_target(searched.group(0))
        except ValueError as exc:
            raise ParseException(str(exc)) from exc

        if target.kind == "share":
            target = await self._resolve_share(target)

        product = await self._fetch_product(target)
        post = build_post(
            target,
            product,
            video_quality=self.get_config_value("video_quality", "auto"),
        )
        await self._send_description(post)

        contents = self._build_contents(post)
        if not contents:
            raise ParseException("Instagram 作品没有可发送的媒体")
        return self.result(contents)

    async def _resolve_share(self, target: InstagramTarget) -> InstagramTarget:
        final_url = await self.get_final_url(target.url, headers=self.ig_headers)
        try:
            resolved = parse_target(final_url)
        except ValueError as exc:
            raise ParseException("Instagram 分享链接无法解析") from exc
        if resolved.kind == "share":
            raise ParseException("Instagram 分享链接未跳转到作品页")
        return resolved

    async def _fetch_product(self, target: InstagramTarget) -> InstagramProduct:
        raw_session = await self.get_curl_client("chrome")
        if not isinstance(raw_session, AsyncCurlClientLike):
            raise ParseException("Instagram HTTP 会话初始化异常")
        return await self._ig_client.fetch_product(
            raw_session,
            target,
            cookie=self.get_config_value("cookie").strip(),
        )

    @staticmethod
    def _build_metrics(post: InstagramPost) -> tuple[Metric, ...]:
        items: list[Metric] = []
        if post.view_count is not None and post.view_count > 0:
            items.append(Metric(label="播放", value=format_num(post.view_count)))
        if post.like_count is not None:
            items.append(Metric(label="点赞", value=format_num(post.like_count)))
        if post.comment_count is not None:
            items.append(Metric(label="评论", value=format_num(post.comment_count)))
        return tuple(items)

    async def _send_description(self, post: InstagramPost) -> None:
        author = None
        if post.author:
            author = self.create_author(
                post.author,
                avatar_url=post.author_avatar,
                avatar_headers=self.media_headers,
                uid=post.author_id,
            )
        metrics = self._build_metrics(post)
        if post.is_video_post:
            video = next(item for item in post.medias if item.kind == "video")
            await self.send_info(
                title=post.title or "Instagram 视频",
                card_type="video",
                author=author,
                cover_url=post.cover,
                cover_headers=self.media_headers,
                video_duration=f"{int(video.duration)}秒" if video.duration > 0 else None,
                text=post.text or "",
                url=post.target.url,
                timestamp=post.timestamp,
                metrics=metrics,
            )
            return
        video_count = sum(item.kind == "video" for item in post.medias)
        await self.send_info(
            title=post.title or ("Instagram 图文" if video_count == 0 else "Instagram 图文实况"),
            card_type="common",
            author=author,
            cover_url=post.cover,
            cover_headers=self.media_headers,
            text=post.text or "",
            url=post.target.url,
            timestamp=post.timestamp,
            metrics=metrics,
            blocks=self._image_blocks(post),
        )

    def _build_contents(self, post: InstagramPost) -> list[ContentItem]:
        return self._media_contents(post)

    def _image_blocks(self, post: InstagramPost) -> tuple[ImageBlock, ...]:
        """轮播图文按原顺序进入卡片，视频条目不参与图文卡片。"""
        urls = [media.url for media in post.medias if media.kind == "image" and media.url]
        return build_image_blocks(urls, limit=MAX_CARD_IMAGE_BLOCKS)

    def _media_contents(self, post: InstagramPost) -> list[ContentItem]:
        contents: list[ContentItem] = []
        for media in post.medias:
            if media.kind == "video":

                async def _load_video(item: InstagramMedia = media) -> Path:
                    return await self._download_video(item)

                contents.append(
                    VideoContent(
                        None,
                        _load_video,
                        duration=media.duration,
                    )
                )
                continue
            contents.extend(self.create_image_contents([media.url], headers=self.media_headers, proxy=self.proxy))
        return contents

    async def _download_video(self, media: InstagramMedia) -> Path:
        """优先合并 DASH 音视频轨，失败时降级到渐进式 MP4 直链。"""
        headers = self.media_headers
        if media.audio_url is not None:
            try:
                video_path, audio_path = await asyncio.gather(
                    self.downloader.download_video(
                        media.url,
                        headers=headers,
                        proxy=self.proxy,
                    ),
                    self.downloader.download_audio(
                        media.audio_url,
                        headers=headers,
                        proxy=self.proxy,
                    ),
                )
                digest = hashlib.sha256(f"{media.url}|{media.audio_url}".encode()).hexdigest()[:16]
                output_path = self.downloader.cache_dir / f"instagram_{digest}.mp4"
                return await merge_av(
                    video_path=video_path,
                    audio_path=audio_path,
                    output_path=output_path,
                )
            except (DownloadException, FFmpegUnavailable, RuntimeError, OSError) as exc:
                logger.warning(f"[Parser·Instagram] DASH 音视频下载或合并失败 | error_type={type(exc).__name__}")
                if media.fallback_url is None:
                    raise ParseException("Instagram 视频下载失败") from exc
                try:
                    return await self.downloader.download_video(
                        media.fallback_url,
                        headers=headers,
                        proxy=self.proxy,
                    )
                except DownloadException as fallback_exc:
                    logger.warning(f"[Parser·Instagram] 降级视频下载失败 | error_type={type(fallback_exc).__name__}")
                    raise ParseException("Instagram 视频下载失败") from fallback_exc

        fallback_urls = [media.fallback_url] if media.fallback_url is not None else None
        try:
            return await self.downloader.download_video(
                media.url,
                headers=headers,
                proxy=self.proxy,
                fallback_urls=fallback_urls,
            )
        except DownloadException as exc:
            logger.warning(f"[Parser·Instagram] 视频下载失败 | error_type={type(exc).__name__}")
            raise ParseException("Instagram 视频下载失败") from exc
