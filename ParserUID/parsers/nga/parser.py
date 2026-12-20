"""NGA 社区帖子与楼层内容解析器。"""

from __future__ import annotations

import io
import re
import uuid
import asyncio
import hashlib
from typing import ClassVar, Protocol, runtime_checkable
from pathlib import Path
from urllib.parse import urlparse, urlsplit
from collections.abc import Mapping, Sequence

import aiofiles
import aiofiles.os
import aiofiles.ospath
from PIL import Image, UnidentifiedImageError
from curl_cffi.requests.exceptions import RequestException

from gsuid_core.logger import logger

from ..base import BaseParser, handle
from .content import PostBlock, parse_post_html
from .request import NgaRequest
from ...core.config import parser_config
from ...core.models import Platform, ContentItem, TextContent, ImageContent
from ...render.models import (
    CardBlock,
    CodeBlock,
    TextBlock,
    ImageBlock,
    QuoteBlock,
    TableBlock,
)
from ...core.exceptions import (
    ParseException,
    DownloadException,
    FileSizeLimitException,
)
from ...core.text_utils import format_size_bytes
from ...media.downloader import DEFAULT_IMAGE_MAX_BYTES

_IMAGE_SIGNATURES = (
    b"\x89PNG\r\n\x1a\n",
    b"\xff\xd8\xff",
    b"GIF87a",
    b"GIF89a",
    b"RIFF",
    b"BM",
)


@runtime_checkable
class _CurlResponseLike(Protocol):
    status_code: int
    content: bytes
    headers: Mapping[str, str]


@runtime_checkable
class _AsyncCurlClientLike(Protocol):
    async def get(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        allow_redirects: bool = True,
        timeout: float = 30.0,
    ) -> _CurlResponseLike: ...


def _validate_image_url(url: str) -> str:
    candidate = url.strip()
    try:
        parsed = urlsplit(candidate)
        _ = parsed.port
    except ValueError as exc:
        raise DownloadException("下载地址无效") from exc
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise DownloadException("下载地址协议或主机无效")
    return candidate


def _verify_image_bytes(data: bytes) -> None:
    if not data:
        raise DownloadException("下载得到 0 字节文件")
    if len(data) > DEFAULT_IMAGE_MAX_BYTES:
        limit_text = format_size_bytes(DEFAULT_IMAGE_MAX_BYTES)
        raise FileSizeLimitException(f"文件大小超出限制（上限 {limit_text}）")
    if not any(data.startswith(sig) for sig in _IMAGE_SIGNATURES):
        raise DownloadException("文件签名不是有效图片")
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.verify()
    except (UnidentifiedImageError, OSError) as exc:
        raise DownloadException("无法识别的图片文件") from exc


class NGAParser(BaseParser):
    platform: ClassVar[Platform] = Platform(name="nga", display_name="NGA")

    @property
    def nga_headers(self) -> dict[str, str]:
        return {
            "Accept": ("text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8"),
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Referer": "https://bbs.nga.cn/",
            "Upgrade-Insecure-Requests": "1",
        }

    @property
    def nga_image_headers(self) -> dict[str, str]:
        return {
            "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Referer": "https://bbs.nga.cn/",
        }

    def _image_cache_path(self, url: str) -> Path:
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()
        suffix = Path(urlparse(url).path).suffix.lower() or ".bin"
        return self.downloader.cache_dir / f"{digest}{suffix}"

    async def _download_image(self, url: str) -> Path:
        """使用 Chrome TLS 指纹拉取 NGA 图片，绕过图床 EdgeOne WAF 567 拦截。"""
        safe_url = _validate_image_url(url)
        target = self._image_cache_path(safe_url)
        if await aiofiles.ospath.isfile(target):
            cached_size = await aiofiles.ospath.getsize(target)
            if cached_size > DEFAULT_IMAGE_MAX_BYTES:
                limit_text = format_size_bytes(DEFAULT_IMAGE_MAX_BYTES)
                raise FileSizeLimitException(f"文件大小超出限制（上限 {limit_text}）")
            if cached_size > 0:
                return target

        client = await self.get_curl_client("chrome")
        if not isinstance(client, _AsyncCurlClientLike):
            raise DownloadException("NGA 图片下载会话初始化异常")

        host = urlparse(safe_url).hostname or "unknown"
        try:
            response = await client.get(
                safe_url,
                headers=self.nga_image_headers,
                allow_redirects=True,
                timeout=30.0,
            )
        except (RequestException, TimeoutError) as exc:
            logger.warning(f"[Parser·NGA] 图片请求失败 | host={host} | error_type={type(exc).__name__}")
            raise DownloadException("NGA 图片下载失败") from exc

        if response.status_code >= 400:
            logger.warning(f"[Parser·NGA] 图片响应异常 | host={host} | status={response.status_code}")
            raise DownloadException(f"HTTP 错误 {response.status_code}")

        data = response.content
        _verify_image_bytes(data)

        await aiofiles.os.makedirs(self.downloader.temp_dir, exist_ok=True)
        await aiofiles.os.makedirs(target.parent, exist_ok=True)
        temporary = self.downloader.temp_dir / f".{target.name}.{uuid.uuid4().hex}.part"
        try:
            async with aiofiles.open(temporary, "wb") as handle:
                await handle.write(data)
            await aiofiles.os.replace(temporary, target)
        finally:
            if await aiofiles.ospath.isfile(temporary):
                await aiofiles.os.unlink(temporary)
        return target

    def _build_image_contents(self, urls: Sequence[str]) -> list[ImageContent]:
        results: list[ImageContent] = []
        for target_url in urls:
            current_url = target_url

            async def _load_img(url: str = current_url) -> Path:
                return await self._download_image(url)

            results.append(self.create_image_content(loader=_load_img))
        return results

    async def _prepare_card_images(self, image_urls: Sequence[str]) -> dict[str, Path]:
        limit = self.card_image_limit
        selected: list[str] = []
        seen: set[str] = set()
        for url in image_urls:
            if not url or url in seen:
                continue
            if 0 < limit <= len(selected):
                break
            seen.add(url)
            selected.append(url)
        if not selected:
            return {}

        semaphore = asyncio.Semaphore(4)

        async def _fetch(url: str) -> tuple[str, Path | None]:
            async with semaphore:
                try:
                    return url, await self._download_image(url)
                except (DownloadException, ParseException, OSError) as exc:
                    host = urlparse(url).hostname or "unknown"
                    logger.warning(f"[Parser·NGA] 预览图预取失败 | host={host} | error_type={type(exc).__name__}")
                    return url, None

        results = await asyncio.gather(*(_fetch(url) for url in selected))
        return {url: path for url, path in results if path is not None}

    def _build_card_blocks_from_local(
        self,
        post_blocks: Sequence[PostBlock],
        local_images: Mapping[str, Path],
        *,
        allow_remote_images: bool = False,
    ) -> tuple[CardBlock, ...]:
        blocks: list[CardBlock] = []
        pending_texts: list[str] = []
        images = 0
        limit = self.card_image_limit

        def flush_text() -> None:
            if pending_texts:
                blocks.append(TextBlock("\n".join(pending_texts)))
                pending_texts.clear()

        for block in post_blocks:
            if block.kind == "text":
                if block.value:
                    pending_texts.append(block.value)
                continue
            if block.kind in ("heading1", "heading2", "heading3"):
                if block.value:
                    flush_text()
                    blocks.append(TextBlock(block.value, style=block.kind))
                continue
            if block.kind == "quote":
                if block.value or block.extra:
                    flush_text()
                    blocks.append(QuoteBlock(text=block.value, label=block.extra, tone=block.tone))
                continue
            if block.kind == "code":
                if block.value:
                    flush_text()
                    blocks.append(CodeBlock(code=block.value, language=block.extra))
                continue
            if block.kind == "table":
                if block.headers or block.rows:
                    flush_text()
                    blocks.append(
                        TableBlock(
                            headers=block.headers,
                            rows=block.rows,
                            truncated_rows=block.truncated_rows,
                        )
                    )
                continue
            if block.kind == "image":
                if not block.value or (0 < limit <= images):
                    continue
                images += 1
                caption = block.extra or None
                if block.value in local_images:
                    flush_text()
                    blocks.append(ImageBlock(path=local_images[block.value], caption=caption))
                elif allow_remote_images:
                    flush_text()
                    blocks.append(ImageBlock(url=block.value, caption=caption))

        flush_text()
        return tuple(blocks)

    async def _get_nga_request(self) -> NgaRequest:
        client = await self.get_client()
        cookie = self.get_config_value("cookie")
        return NgaRequest(
            client=client,
            cookie=cookie,
            headers=self.nga_headers,
            timeout=30,
            retries=2,
        )

    @handle(
        "bbs.nga.cn/read.php",
        r"bbs\.nga\.cn/read\.php\?(?P<query>[^\s#]+)",
    )
    @handle(
        "nga.178.com/read.php",
        r"nga\.178\.com/read\.php\?(?P<query>[^\s#]+)",
    )
    @handle(
        "ngabbs.com/read.php",
        r"ngabbs\.com/read\.php\?(?P<query>[^\s#]+)",
    )
    async def _parse_post(self, searched: re.Match[str]) -> Sequence[ContentItem]:
        source_url = f"https://{searched.group(0)}"
        req = await self._get_nga_request()
        tid, pid = req.parse_identifiers(source_url)
        url = req.canonical_url(tid, pid)
        response = await req.get(url)
        post = parse_post_html(response.text, page_url=url, pid=pid)
        if not post.blocks and not post.segments and not post.title:
            raise ParseException("NGA 页面未找到正文内容")

        contents: list[ContentItem] = []
        image_urls = post.image_urls or [value for kind, value in post.segments if kind == "image"]
        for kind, value in post.segments:
            if kind == "image":
                contents.extend(self._build_image_contents([value]))
            else:
                contents.append(TextContent(value))

        author = (
            self.create_author(
                post.author,
                uid=post.author_uid,
            )
            if post.author
            else None
        )
        info_parts: list[str] = []
        if post.floor_label:
            info_parts.append(post.floor_label)
        if image_urls:
            info_parts.append(f"包含图片 {len(image_urls)} 张")
        extra_info = " · ".join(info_parts) if info_parts else None

        should_prepare_card = bool(parser_config.get_config("send_render_preview").data)
        local_images = await self._prepare_card_images(image_urls) if should_prepare_card else {}
        cover_path = local_images[image_urls[0]] if image_urls and image_urls[0] in local_images else None
        blocks = self._build_card_blocks_from_local(
            post.blocks,
            local_images,
            allow_remote_images=not should_prepare_card,
        )

        await self.send_info(
            title=post.title or "NGA 帖子",
            card_type="common",
            author=author,
            cover=cover_path,
            text="",
            url=url,
            extra_info=extra_info,
            blocks=blocks,
        )
        return self.result(contents)
