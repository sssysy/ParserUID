"""Web 控制台皮肤设置（render_settings.json）的异步读写与内存缓存。"""

from __future__ import annotations

from typing import Final, TypedDict

import msgspec
import aiofiles
import aiofiles.os
import aiofiles.ospath

from gsuid_core.logger import logger

from ..core.paths import RENDER_SETTINGS_PATH

DEFAULT_SKIN_PACK: Final = "default"
_current_skin_pack: str = DEFAULT_SKIN_PACK


class RenderSettingsFile(TypedDict):
    """Plugin Page 管理的渲染设置。"""

    schema_version: int
    skin_pack: str


def _safe_skin_name(value: str) -> str:
    allowed = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-")
    skin = value.strip()
    if skin and all(char in allowed for char in skin):
        return skin
    return DEFAULT_SKIN_PACK


async def _read_render_settings() -> RenderSettingsFile | None:
    if not await aiofiles.ospath.isfile(RENDER_SETTINGS_PATH):
        return None
    try:
        async with aiofiles.open(RENDER_SETTINGS_PATH, "rb") as file:
            raw = await file.read()
        payload = msgspec.json.decode(raw, type=RenderSettingsFile)
    except (OSError, msgspec.DecodeError) as exc:
        logger.warning(f"[Parser·配置] 渲染设置读取失败 | error_type={type(exc).__name__}")
        return None
    if payload["schema_version"] != 1:
        logger.warning("[Parser·配置] 渲染设置版本不受支持，已回落到默认皮肤")
        return None
    return payload


async def init_skin_pack() -> str:
    """启动时异步加载已保存的皮肤设置。"""
    global _current_skin_pack
    settings = await _read_render_settings()
    _current_skin_pack = _safe_skin_name(settings["skin_pack"]) if settings is not None else DEFAULT_SKIN_PACK
    return _current_skin_pack


def default_skin_pack() -> str:
    """返回 Plugin Page 当前选择的皮肤包名。"""
    return _current_skin_pack


async def save_skin_pack(skin_pack: str) -> None:
    """异步持久化 Plugin Page 的皮肤选择。"""
    global _current_skin_pack
    skin = _safe_skin_name(skin_pack)
    payload: RenderSettingsFile = {
        "schema_version": 1,
        "skin_pack": skin,
    }
    encoded = msgspec.json.format(msgspec.json.encode(payload), indent=2)
    temporary = RENDER_SETTINGS_PATH.with_name(f"{RENDER_SETTINGS_PATH.name}.part")
    await aiofiles.os.makedirs(RENDER_SETTINGS_PATH.parent, exist_ok=True)
    async with aiofiles.open(temporary, "wb") as file:
        await file.write(encoded)
    await aiofiles.os.replace(temporary, RENDER_SETTINGS_PATH)
    _current_skin_pack = skin
