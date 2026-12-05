"""解析器 AI 工具的启动、刷新与关闭编排。"""

from __future__ import annotations

import asyncio

from gsuid_core.logger import logger
from gsuid_core.server import on_core_start, on_core_shutdown

from .ai_hook import unregister_ai_hook, ensure_ai_hook_registered
from .ai_registry import (
    reset_ai_tool_registry,
    wait_ai_tool_index_sync,
    ensure_ai_tools_registered,
)
from ..core.runtime import get_runtime

_refresh_lock: asyncio.Lock | None = None
_refresh_lock_loop: asyncio.AbstractEventLoop | None = None


def _get_refresh_lock() -> asyncio.Lock:
    global _refresh_lock, _refresh_lock_loop
    loop = asyncio.get_running_loop()
    if _refresh_lock is None or _refresh_lock_loop is not loop:
        _refresh_lock = asyncio.Lock()
        _refresh_lock_loop = loop
    return _refresh_lock


async def refresh_ai_tools() -> bool:
    """按当前已启用解析器刷新 AI 工具；配置保存后可直接调用。"""
    async with _get_refresh_lock():
        runtime = await get_runtime()
        return ensure_ai_tools_registered(runtime)


@on_core_start(priority=10)
async def _initialize_ai_tools() -> None:
    ensure_ai_hook_registered()
    registered = await refresh_ai_tools()
    if not registered:
        logger.debug("[Parser·AI工具] AI 未启用，跳过工具注册")


@on_core_shutdown
async def _close_ai_tools() -> None:
    unregister_ai_hook()
    await wait_ai_tool_index_sync()
    reset_ai_tool_registry()
