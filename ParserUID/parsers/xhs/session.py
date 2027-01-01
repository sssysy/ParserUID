"""小红书网页会话 Cookie 持久化与回写管理。"""

from __future__ import annotations

import time
import asyncio
import hashlib
import weakref
from pathlib import Path
from dataclasses import dataclass

import msgspec
import aiofiles
import aiofiles.os
from curl_cffi.requests import AsyncSession

from gsuid_core.logger import logger

from ...core.paths import COOKIES_DIR

XHS_SESSION_FILE: Path = COOKIES_DIR / "xhs_session.json"
COOKIE_ATTR_NAMES = frozenset({"path", "domain", "expires", "max-age", "httponly", "secure", "samesite", "priority"})


class XhsCookieStoreData(msgspec.Struct):
    version: int = 1
    source_digest: str = ""
    updated_at: float = 0.0
    cookies: dict[str, str] = msgspec.field(default_factory=dict)


@dataclass(slots=True)
class _JarCookieEntry:
    value: str
    domain_rank: int
    expired: bool


def _digest_cookie_string(raw: str) -> str:
    return hashlib.sha256(raw.strip().encode("utf-8")).hexdigest()


def parse_cookie_string(raw: str) -> dict[str, str]:
    """将 Cookie 请求头字符串解析为键值对，忽略属性名与空值。"""
    cookies: dict[str, str] = {}
    for item in raw.split(";"):
        chunk = item.strip()
        if not chunk:
            continue
        name, sep, value = chunk.partition("=")
        key = name.strip()
        val = value.strip()
        if not sep or not key or key.lower() in COOKIE_ATTR_NAMES or not val:
            continue
        cookies[key] = val
    return cookies


def _cookie_domain_rank(domain: str) -> int:
    normalized = domain.strip().lower()
    bare = normalized.lstrip(".")
    if bare != "xiaohongshu.com" and not bare.endswith(".xiaohongshu.com"):
        return -1
    if normalized == "www.xiaohongshu.com":
        return 3
    if normalized == "xiaohongshu.com":
        return 2
    if normalized == ".xiaohongshu.com":
        return 1
    return 0


def extract_xhs_cookies(session: AsyncSession) -> dict[str, str]:
    """从 curl_cffi CookieJar 提取 xiaohongshu.com 域下的有效 Cookie。"""
    now = time.time()
    selected: dict[str, _JarCookieEntry] = {}
    for cookie in session.cookies.jar:
        rank = _cookie_domain_rank(cookie.domain)
        if rank < 0 or not cookie.name:
            continue
        raw_value = cookie.value or ""
        expired = bool(cookie.is_expired(now)) or not raw_value
        prev = selected.get(cookie.name)
        if prev is None or rank >= prev.domain_rank:
            selected[cookie.name] = _JarCookieEntry(value=raw_value, domain_rank=rank, expired=expired)
    return {name: entry.value for name, entry in selected.items() if not entry.expired and entry.value}


class XhsCookieStore:
    """管理小红书会话 Cookie 的加载、配置变更重置与响应回写。"""

    def __init__(self, path: Path = XHS_SESSION_FILE) -> None:
        self._path = path
        self._lock = asyncio.Lock()
        self._loaded = False
        self._source_digest = ""
        self._cookies: dict[str, str] = {}
        self._seeded_session: weakref.ReferenceType[AsyncSession] | None = None

    def _is_seeded(self, session: AsyncSession) -> bool:
        return self._seeded_session is not None and self._seeded_session() is session

    async def ensure_loaded(self, config_cookie: str) -> bool:
        """确保已加载并校验配置摘要；若用户更换了配置 Cookie 则返回 True。"""
        digest = _digest_cookie_string(config_cookie)
        async with self._lock:
            if not self._loaded:
                stored = await self._read_disk()
                if stored is not None and stored.source_digest == digest:
                    self._source_digest = digest
                    self._cookies = dict(stored.cookies)
                    self._loaded = True
                    return False
                self._source_digest = digest
                self._cookies = parse_cookie_string(config_cookie)
                self._loaded = True
                self._seeded_session = None
                if stored is not None and stored.source_digest != digest:
                    logger.info("[Parser·小红书] 检测到配置 Cookie 变更，重置本地回写会话")
                    await self._write_disk()
                return False

            if digest != self._source_digest:
                self._source_digest = digest
                self._cookies = parse_cookie_string(config_cookie)
                self._seeded_session = None
                logger.info("[Parser·小红书] 检测到配置 Cookie 变更，重建会话 CookieJar")
                await self._write_disk()
                return True
            return False

    async def sync_to_session(self, session: AsyncSession) -> None:
        """在新建或重置的 AsyncSession 上注入一次当前会话 Cookie。"""
        async with self._lock:
            if self._is_seeded(session):
                return
            session.cookies.clear()
            for name, value in self._cookies.items():
                session.cookies.set(name, value, domain=".xiaohongshu.com", path="/")
            self._seeded_session = weakref.ref(session)

    async def capture_from_session(self, session: AsyncSession) -> bool:
        """将 CookieJar 中属于 xiaohongshu.com 的变动原子回写至磁盘。"""
        async with self._lock:
            if not self._is_seeded(session):
                return False
            current = extract_xhs_cookies(session)
            if current == self._cookies:
                return False
            self._cookies = current
            await self._write_disk()
            logger.debug(f"[Parser·小红书] 已回写会话 Cookie | count={len(current)}")
            return True

    async def _read_disk(self) -> XhsCookieStoreData | None:
        try:
            exists = await aiofiles.os.path.isfile(self._path)
            if not exists:
                return None
            async with aiofiles.open(self._path, "rb") as file:
                raw = await file.read()
        except OSError as exc:
            logger.warning(f"[Parser·小红书] 读取会话 Cookie 文件失败 | error={type(exc).__name__}")
            return None
        try:
            data = msgspec.json.decode(raw, type=XhsCookieStoreData)
        except (msgspec.DecodeError, msgspec.ValidationError, ValueError) as exc:
            logger.warning(f"[Parser·小红书] 会话 Cookie 文件格式异常，将重新初始化 | error={type(exc).__name__}")
            return None
        if data.version != 1:
            return None
        return data

    async def _write_disk(self) -> None:
        payload = XhsCookieStoreData(
            version=1,
            source_digest=self._source_digest,
            updated_at=time.time(),
            cookies=dict(self._cookies),
        )
        encoded = msgspec.json.encode(payload)
        temporary = self._path.with_name(f".{self._path.name}.tmp")
        try:
            await aiofiles.os.makedirs(self._path.parent, exist_ok=True)
            async with aiofiles.open(temporary, "wb") as file:
                await file.write(encoded)
            await aiofiles.os.replace(temporary, self._path)
        except OSError as exc:
            logger.warning(f"[Parser·小红书] 写入会话 Cookie 文件失败 | error={type(exc).__name__}")
            try:
                if await aiofiles.os.path.exists(temporary):
                    await aiofiles.os.remove(temporary)
            except OSError:
                pass
