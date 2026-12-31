"""小黑盒社区动态与游戏百科链接解析器。"""

from __future__ import annotations

import re
from typing import ClassVar
from urllib.parse import urlparse
from collections.abc import Mapping, Sequence

from .game import (
    GameContent,
    canonical_game_url,
    build_game_content_from_info,
)
from ..base import BaseParser, handle
from .emoji import (
    XiaoheiheEmojiEntry,
    build_emote_segments,
    extract_emote_tokens,
    load_xiaoheihe_emojis,
)
from .comment import comment_limit, decode_comments, extract_comment_texts
from .content import PostBlock, PostContent, build_post_content
from .request import XiaoheiheClient
from ...core.models import Platform, ContentItem, TextContent
from ...render.blocks import build_image_blocks
from ...render.models import (
    CardBlock,
    CodeBlock,
    TextBlock,
    ImageBlock,
    QuoteBlock,
    BadgeRowBlock,
    KeyValueBlock,
)
from ...core.exceptions import ParseException
from ...delivery.models import DeliveryPlan


class XiaoheiheParser(BaseParser):
    platform: ClassVar[Platform] = Platform(name="xiaoheihe", display_name="小黑盒")

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)
        self.headers: dict[str, str] = {
            "accept": "application/json, text/plain, */*",
            "referer": "https://www.xiaoheihe.cn/",
            "origin": "https://www.xiaoheihe.cn",
        }
        cookie = self.get_config_value("cookie")
        if cookie:
            self.headers["cookie"] = cookie
        self._client_proxy: str | None = None
        self.client = XiaoheiheClient(
            headers=self.headers,
            proxy=self.proxy,
            timeout=30,
            retries=2,
        )
        self._client_proxy = self.proxy

    def _sync_client_proxy(self) -> None:
        proxy = self.proxy
        if proxy == self._client_proxy:
            return
        client = XiaoheiheClient(
            headers=self.headers,
            proxy=proxy,
            timeout=30,
            retries=2,
        )
        self.client = client
        self._client_proxy = proxy

    async def close(self) -> None:
        await self.client.close()
        await super().close()

    @handle(
        "xiaoheihe.cn/app/bbs/link",
        r"xiaoheihe\.cn/app/bbs/link/(?P<link_id>[0-9a-z]+)",
    )
    @handle(
        "xiaoheihe.cn/bbs/post_share",
        r"xiaoheihe\.cn/bbs/post_share\?[A-Za-z0-9._%&+=/#@?;-]*link_id=(?P<link_id>[0-9a-z]+)",
    )
    @handle(
        "api.xiaoheihe.cn/v3/bbs/app/api/web/share",
        r"api\.xiaoheihe\.cn/v3/bbs/app/api/web/share\?[A-Za-z0-9._%&+=/#@?;-]*link_id=(?P<link_id>[0-9a-z]+)",
    )
    async def _parse_post(self, searched: re.Match[str]) -> Sequence[ContentItem]:
        self._sync_client_proxy()
        link_id = searched.groupdict().get("link_id") or ""
        result = await self.client.fetch_link_tree(link_id)
        raw_link = result.get("link")
        link = raw_link if isinstance(raw_link, dict) else {}
        if not link:
            raise ParseException("小黑盒帖子内容为空")
        content = build_post_content(link)
        return await self._finish_post(content, link_id, raw_comments=result.get("comments"))

    @handle(
        "xiaoheihe.cn/app/topic/game",
        r"xiaoheihe\.cn/app/topic/game/(?P<game_type>[a-z]+)/(?P<appid>[0-9a-z]+)",
    )
    @handle(
        "api.xiaoheihe.cn/game/share_game_detail",
        r"api\.xiaoheihe\.cn/game/share_game_detail\?[A-Za-z0-9._%&+=/#@?;-]*appid=(?P<appid>[0-9a-z]+)[A-Za-z0-9._%&+=/#@?;-]*game_type=(?P<game_type>[a-z]+)",
    )
    async def _parse_game(self, searched: re.Match[str]) -> DeliveryPlan:
        self._sync_client_proxy()
        groups = searched.groupdict()
        appid = (groups.get("appid") or "").strip()
        game_type = (groups.get("game_type") or "").strip().lower() or "pc"
        if not appid:
            raise ParseException("无效的小黑盒游戏 appid")
        url = canonical_game_url(appid, game_type)
        game = await self.client.fetch_game_info(appid)
        intro: dict[str, object] = {}
        steam_appid = _steam_appid(game, appid)
        if steam_appid:
            intro = await self.client.fetch_game_intro(steam_appid)
        videos: list[tuple[str, str | None]] = []
        content = build_game_content_from_info(game, appid, game_type, intro, videos)
        return await self._finish_game(content, url)

    async def _finish_post(
        self,
        content: PostContent,
        link_id: str,
        *,
        raw_comments: object = None,
    ) -> Sequence[ContentItem]:
        url = f"https://www.xiaoheihe.cn/app/bbs/link/{link_id}"
        contents: list[ContentItem] = []
        for kind, value, extra in content.segments:
            if kind == "text":
                contents.append(TextContent(value))
            elif kind == "live":
                contents.append(
                    self.create_live_photo_content(
                        extra,
                        value,
                        cover=None,
                        headers=self.headers,
                        proxy=self.proxy,
                    )
                )
            else:
                contents.extend(self.create_image_contents([value], headers=self.headers, proxy=self.proxy))
        if content.video_url:
            contents.append(self._video_content(content.video_url))
        cover = (
            content.video_cover
            or next(iter(content.image_urls), None)
            or (content.live_entries[0][1] if content.live_entries else None)
        )
        info: list[str] = []
        if content.image_urls:
            info.append(f"包含图片 {len(content.image_urls)} 张")
        if content.live_entries:
            info.append(f"实况图 {len(content.live_entries)} 张")
        if content.video_url:
            info.append("包含视频 1 条")
        author = self.create_author(
            content.author_name,
            avatar_url=content.author_avatar,
            description=content.author_description,
            uid=content.author_uid,
        )
        include_comments = self.config.get_bool("include_comments", True)
        limit = comment_limit(self.config.get_int("comment_limit", 5)) if include_comments else 0
        block_texts = [
            block.value
            for block in content.blocks
            if block.kind in ("text", "heading1", "heading2", "heading3", "quote")
        ]
        comment_texts = extract_comment_texts(raw_comments, limit=limit)
        tokens = extract_emote_tokens([*block_texts, *comment_texts])
        emoji_map = await load_xiaoheihe_emojis(tokens, proxy=self.proxy)
        emote_headers = {"referer": "https://www.xiaoheihe.cn/"}
        blocks = _build_post_card_blocks(
            content.blocks,
            limit=self.card_image_limit,
            emoji_map=emoji_map,
            emote_headers=emote_headers,
        )
        comments = decode_comments(
            raw_comments,
            limit=limit,
            emoji_map=emoji_map,
            media_headers=emote_headers,
        )
        card_text = (
            (content.body_text or content.description or "")
            if content.video_url
            else ("" if blocks else (content.body_text or content.description or ""))
        )
        await self.send_info(
            title=content.title or "",
            card_type="video" if content.video_url else "common",
            author=author,
            cover_url=cover,
            text=card_text,
            url=url,
            extra_info=" · ".join(info) if info else None,
            metrics=tuple(content.metrics),
            blocks=blocks,
            comments=comments,
        )
        return self.result(contents)

    async def _finish_game(self, content: GameContent, url: str) -> DeliveryPlan:
        contents: list[ContentItem] = []
        contents.extend(self.create_image_contents(content.image_urls, headers=self.headers, proxy=self.proxy))
        for video_url, cover in content.video_urls:
            contents.append(self._video_content(video_url))
        if content.description:
            contents.append(TextContent(content.description))
        info: list[str] = []
        if content.image_urls:
            info.append(f"游戏图片 {len(content.image_urls)} 张")
        if content.video_urls:
            info.append(f"游戏视频 {len(content.video_urls)} 条")

        blocks: list[CardBlock] = []
        if content.badges:
            blocks.append(BadgeRowBlock(badges=content.badges))
        if content.specs:
            blocks.append(KeyValueBlock(entries=content.specs, title="游戏参数"))
        if content.about:
            blocks.append(TextBlock(content.about))
        blocks.extend(build_image_blocks(content.image_urls, limit=self.card_image_limit))

        card = self.build_card(
            title=content.title,
            card_type="common",
            author=None,
            cover_url=next(iter(content.image_urls), None),
            text="" if blocks else (content.description or ""),
            url=url,
            extra_info=" · ".join(info) if info else None,
            blocks=tuple(blocks),
        )
        return self.plan(card=card, items=contents)

    def _video_content(self, url: str) -> ContentItem:
        path = (urlparse(url).path or "").lower()
        if path.endswith(".m3u8"):

            async def load_video():
                return await self.downloader.download_with_ytdlp(url, proxy=self.proxy)

            from ...core.models import VideoContent

            return VideoContent(None, load_video)
        return self.create_video_content(
            url,
            headers=self.headers,
            proxy=self.proxy,
        )


def _build_post_card_blocks(
    blocks: Sequence[PostBlock],
    *,
    limit: int,
    emoji_map: Mapping[str, XiaoheiheEmojiEntry],
    emote_headers: Mapping[str, str],
) -> tuple[CardBlock, ...]:
    result: list[CardBlock] = []
    images = 0
    for block in blocks:
        if block.kind == "text":
            result.append(
                TextBlock(
                    block.value,
                    segments=build_emote_segments(block.value, emoji_map, headers=emote_headers),
                )
            )
        elif block.kind in ("heading1", "heading2", "heading3"):
            result.append(
                TextBlock(
                    block.value,
                    style=block.kind,
                    segments=build_emote_segments(block.value, emoji_map, headers=emote_headers),
                )
            )
        elif block.kind == "quote":
            result.append(
                QuoteBlock(
                    text=block.value,
                    segments=build_emote_segments(block.value, emoji_map, headers=emote_headers),
                )
            )
        elif block.kind == "code":
            result.append(CodeBlock(code=block.value))
        elif block.kind in ("image", "live"):
            if 0 < limit <= images:
                continue
            images += 1
            caption = block.extra or None if block.kind == "image" else None
            result.append(ImageBlock(url=block.value, caption=caption))
    return tuple(result)


def _steam_appid(game: dict[str, object], fallback: str) -> int | None:
    try:
        return int(str(game.get("steam_appid") or fallback))
    except (TypeError, ValueError):
        return None
