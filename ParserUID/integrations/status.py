"""ParserUID 额外状态监控项注册。"""

from __future__ import annotations

import time

from PIL import Image

from gsuid_core.pool import to_thread
from gsuid_core.logger import logger
from gsuid_core.status.plugin_status import register_status

from ..core.paths import ICON_PATH
from ..core.registry import scan_parser_manifests
from ..parsers.config import load_parser_user_config
from ..render.registry import scan_skin_packs

_CACHE_TTL_SECONDS = 5.0

_cached_stats_time = 0.0
_cached_parser_stats: tuple[int, int] = (0, 0)
_cached_skins_time = 0.0
_cached_skins_count: int = 0


@to_thread
def _scan_parser_stats() -> tuple[int, int]:
    manifests = scan_parser_manifests()
    registered = len(manifests)
    enabled = sum(1 for manifest in manifests.values() if load_parser_user_config(manifest).enabled)
    return registered, enabled


@to_thread
def _scan_available_skins_count() -> int:
    return max(len(scan_skin_packs()), 1)


async def _get_parser_stats() -> tuple[int, int]:
    global _cached_stats_time, _cached_parser_stats
    now = time.monotonic()
    if now - _cached_stats_time > _CACHE_TTL_SECONDS:
        _cached_parser_stats = await _scan_parser_stats()
        _cached_stats_time = now
    return _cached_parser_stats


async def get_registered_parsers_count() -> int:
    """返回已注册解析器总数。"""
    registered, _enabled = await _get_parser_stats()
    return registered


async def get_enabled_parsers_count() -> int:
    """返回当前已启用的解析器总数。"""
    _registered, enabled = await _get_parser_stats()
    return enabled


async def get_available_skins_count() -> int:
    """返回当前可用的皮肤包总数。"""
    global _cached_skins_time, _cached_skins_count
    now = time.monotonic()
    if now - _cached_skins_time > _CACHE_TTL_SECONDS:
        _cached_skins_count = await _scan_available_skins_count()
        _cached_skins_time = now
    return _cached_skins_count


def _load_icon() -> Image.Image:
    if ICON_PATH.is_file():
        try:
            with Image.open(ICON_PATH) as image:
                return image.convert("RGBA")
        except (OSError, ValueError) as exc:
            logger.warning(f"[Parser·状态] 插件图标加载失败，已使用空白图标 | error_type={type(exc).__name__}")
    return Image.new("RGBA", (128, 128), (0, 0, 0, 0))


register_status(
    _load_icon(),
    "ParserUID",
    {
        "注册解析器数": get_registered_parsers_count,
        "启用解析器数": get_enabled_parsers_count,
        "可用皮肤包": get_available_skins_count,
    },
)
