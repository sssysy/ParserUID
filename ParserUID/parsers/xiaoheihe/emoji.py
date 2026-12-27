"""小黑盒官方表情列表动态拉取、运行期缓存与短码切分工具。"""

from __future__ import annotations

import re
import json
import time
import asyncio
from pathlib import Path
from dataclasses import dataclass
from collections.abc import Mapping, Sequence

import httpx
import aiofiles
import aiofiles.os

from gsuid_core.logger import logger

from .content import normalize_media_url
from ...core.paths import DOWNLOAD_CACHE_DIR
from ...render.models import (
    CommentSegment,
    CommentEmoteSize,
    CommentTextSegment,
    CommentEmoteSegment,
)

EMOJIS_API_URL = "https://api.xiaoheihe.cn/bbs/app/api/emojis/list"
EMOJIS_CACHE_PATH: Path = DOWNLOAD_CACHE_DIR / "xiaoheihe_emojis.json"
CACHE_TTL_SECONDS = 12 * 3600
REFRESH_COOLDOWN_SECONDS = 300
LARGE_GROUP_CODES = frozenset({"grandemoji", "bigemoji"})
_EMOTE_TOKEN_RE = re.compile(r"\[[a-z0-9]+_[^\[\]\n]{1,24}\]")


@dataclass(frozen=True, slots=True)
class XiaoheiheEmojiEntry:
    """单条小黑盒表情的图片地址与渲染尺寸。"""

    url: str
    size: CommentEmoteSize


@dataclass(slots=True)
class _EmojiCacheState:
    entries: dict[str, XiaoheiheEmojiEntry]
    version: str = ""
    fetched_at: float = 0.0
    last_attempt_at: float = 0.0
    loaded_from_disk: bool = False


_cache = _EmojiCacheState(entries={})
_cache_lock = asyncio.Lock()


def extract_emote_tokens(texts: Sequence[str]) -> set[str]:
    """从文本集合中提取形如 `[group_code]` 的候选表情短码。"""
    tokens: set[str] = set()
    for text in texts:
        if "[" not in text:
            continue
        tokens.update(_EMOTE_TOKEN_RE.findall(text))
    return tokens


def _group_size(group_code: str) -> CommentEmoteSize:
    return "large" if group_code in LARGE_GROUP_CODES else "small"


def parse_emojis_payload(payload: object) -> tuple[str, dict[str, XiaoheiheEmojiEntry]]:
    """解析小黑盒 emojis/list 接口响应为短码到图片地址的映射。"""
    if not isinstance(payload, dict) or payload.get("status") != "ok":
        return "", {}
    result = payload.get("result")
    if not isinstance(result, dict):
        return "", {}
    raw_version = result.get("emoji_version")
    version = raw_version.strip() if isinstance(raw_version, str) else ""
    groups = result.get("emoji_groups")
    if not isinstance(groups, list):
        return version, {}

    entries: dict[str, XiaoheiheEmojiEntry] = {}
    for group in groups:
        if not isinstance(group, dict):
            continue
        raw_group_code = group.get("group_code")
        group_code = raw_group_code.strip().lower() if isinstance(raw_group_code, str) else ""
        emojis = group.get("emojis")
        if not group_code or not isinstance(emojis, list):
            continue
        size = _group_size(group_code)
        for item in emojis:
            if not isinstance(item, dict):
                continue
            raw_code = item.get("code")
            raw_img = item.get("img")
            if not isinstance(raw_code, str) or not isinstance(raw_img, str):
                continue
            code = raw_code.strip()
            url = normalize_media_url(raw_img)
            if not code or not url:
                continue
            token = f"[{group_code}_{code}]"
            entries[token] = XiaoheiheEmojiEntry(url=url, size=size)
    return version, entries


def _parse_disk_cache(raw: str) -> tuple[str, float, dict[str, XiaoheiheEmojiEntry]]:
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return "", 0.0, {}
    if not isinstance(payload, dict):
        return "", 0.0, {}
    raw_version = payload.get("version")
    version = raw_version if isinstance(raw_version, str) else ""
    raw_fetched_at = payload.get("fetched_at")
    fetched_at = float(raw_fetched_at) if isinstance(raw_fetched_at, (int, float)) else 0.0
    raw_entries = payload.get("entries")
    if not isinstance(raw_entries, dict):
        return version, fetched_at, {}

    entries: dict[str, XiaoheiheEmojiEntry] = {}
    for token, item in raw_entries.items():
        if not isinstance(token, str) or not isinstance(item, dict):
            continue
        raw_url = item.get("url")
        raw_size = item.get("size")
        if not isinstance(raw_url, str):
            continue
        url = normalize_media_url(raw_url)
        if not url:
            continue
        size: CommentEmoteSize = "large" if raw_size == "large" else "small"
        entries[token] = XiaoheiheEmojiEntry(url=url, size=size)
    return version, fetched_at, entries


async def _load_disk_cache() -> None:
    if _cache.loaded_from_disk:
        return
    _cache.loaded_from_disk = True
    try:
        if not await aiofiles.os.path.isfile(EMOJIS_CACHE_PATH):
            return
        async with aiofiles.open(EMOJIS_CACHE_PATH, encoding="utf-8") as file:
            raw = await file.read()
    except OSError as exc:
        logger.warning(f"[Parser·小黑盒表情] 读取缓存失败 | err={type(exc).__name__}")
        return
    version, fetched_at, entries = _parse_disk_cache(raw)
    if entries:
        _cache.entries = entries
        _cache.version = version
        _cache.fetched_at = fetched_at


async def _save_disk_cache(version: str, fetched_at: float, entries: Mapping[str, XiaoheiheEmojiEntry]) -> None:
    data = {
        "version": version,
        "fetched_at": fetched_at,
        "entries": {token: {"url": entry.url, "size": entry.size} for token, entry in entries.items()},
    }
    encoded = json.dumps(data, ensure_ascii=False)
    tmp_path = EMOJIS_CACHE_PATH.with_suffix(".tmp")
    try:
        await aiofiles.os.makedirs(EMOJIS_CACHE_PATH.parent, exist_ok=True)
        async with aiofiles.open(tmp_path, "w", encoding="utf-8") as file:
            await file.write(encoded)
        await aiofiles.os.replace(tmp_path, EMOJIS_CACHE_PATH)
    except OSError as exc:
        logger.warning(f"[Parser·小黑盒表情] 写入缓存失败 | err={type(exc).__name__}")


async def _fetch_remote_emojis(proxy: str | None) -> tuple[str, dict[str, XiaoheiheEmojiEntry]]:
    params = {"os_type": "web", "app": "heybox", "version": "999.0.0"}
    headers = {
        "accept": "application/json, text/plain, */*",
        "referer": "https://www.xiaoheihe.cn/",
    }
    async with httpx.AsyncClient(proxy=proxy, timeout=15.0, follow_redirects=True) as client:
        response = await client.get(EMOJIS_API_URL, params=params, headers=headers)
        response.raise_for_status()
        payload: object = response.json()
    return parse_emojis_payload(payload)


def _needs_refresh(tokens: set[str], now: float) -> bool:
    if now - _cache.last_attempt_at < REFRESH_COOLDOWN_SECONDS:
        return False
    if not _cache.entries:
        return True
    if now - _cache.fetched_at >= CACHE_TTL_SECONDS:
        return True
    return any(token not in _cache.entries for token in tokens)


async def load_xiaoheihe_emojis(
    tokens: set[str],
    *,
    proxy: str | None = None,
) -> Mapping[str, XiaoheiheEmojiEntry]:
    """按需加载并刷新小黑盒官方表情映射，异常时保留旧缓存或空映射。"""
    if not tokens:
        return {}
    async with _cache_lock:
        await _load_disk_cache()
        now = time.time()
        if not _needs_refresh(tokens, now):
            return dict(_cache.entries)
        _cache.last_attempt_at = now
        try:
            version, entries = await _fetch_remote_emojis(proxy)
        except (httpx.HTTPError, ValueError, OSError) as exc:
            logger.warning(f"[Parser·小黑盒表情] 拉取表情列表失败 | err={type(exc).__name__}")
            return dict(_cache.entries)
        if not entries:
            logger.warning("[Parser·小黑盒表情] 拉取表情列表为空，保留现有缓存")
            return dict(_cache.entries)
        _cache.entries = entries
        _cache.version = version
        _cache.fetched_at = now
        await _save_disk_cache(version, now, entries)
        logger.info(f"[Parser·小黑盒表情] 表情映射已更新 | count={len(entries)} | version={version[:8]}")
        return dict(_cache.entries)


def build_emote_segments(
    text: str,
    emoji_map: Mapping[str, XiaoheiheEmojiEntry],
    *,
    headers: Mapping[str, str] | None = None,
) -> tuple[CommentSegment, ...]:
    """把文本中的已知表情短码切分为文本/表情片段，无命中时返回空元组。"""
    if not text or not emoji_map or "[" not in text:
        return ()
    segments: list[CommentSegment] = []
    pos = 0
    found = False
    emote_headers = dict(headers) if headers else {}
    for matched in _EMOTE_TOKEN_RE.finditer(text):
        token = matched.group(0)
        if token not in emoji_map:
            continue
        entry = emoji_map[token]
        start, end = matched.span()
        if start > pos:
            segments.append(CommentTextSegment(text=text[pos:start]))
        segments.append(
            CommentEmoteSegment(
                text=token,
                url=entry.url,
                size=entry.size,
                headers=emote_headers,
            )
        )
        pos = end
        found = True
    if not found:
        return ()
    if pos < len(text):
        segments.append(CommentTextSegment(text=text[pos:]))
    return tuple(segments)
