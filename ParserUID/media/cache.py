"""ParserUID 缓存定时巡检与按大小节流清理。"""

from __future__ import annotations

import time
import asyncio
from typing import Literal
from pathlib import Path
from contextlib import suppress
from dataclasses import dataclass

from gsuid_core.aps import scheduler
from gsuid_core.pool import to_thread
from gsuid_core.logger import logger
from gsuid_core.utils.plugins_config.models import GsListStrConfig

from ..core.paths import (
    RENDER_CACHE_DIR,
    DOWNLOAD_TEMP_DIR,
    DOWNLOAD_CACHE_DIR,
)
from ..core.config import parser_config
from ..core.text_utils import format_size_bytes

CleanupTrigger = Literal["scheduled", "post_task"]


@dataclass(frozen=True, slots=True)
class CacheCleanupReport:
    """单次缓存清理结果汇总。"""

    temp_removed: int = 0
    time_removed: int = 0
    size_removed: int = 0
    freed_bytes: int = 0
    remaining_bytes: int = 0

    @property
    def total_removed(self) -> int:
        return self.temp_removed + self.time_removed + self.size_removed


@dataclass(frozen=True, slots=True)
class _CacheEntry:
    path: Path
    mtime: float
    size: int


_cleanup_lock: asyncio.Lock | None = None
_cleanup_lock_loop: asyncio.AbstractEventLoop | None = None
_size_cleanup_task: asyncio.Task[None] | None = None
_pending_size_cleanup: bool = False
_last_size_cleanup_monotonic: float = 0.0


def _get_cleanup_lock() -> asyncio.Lock:
    global _cleanup_lock, _cleanup_lock_loop
    loop = asyncio.get_running_loop()
    if _cleanup_lock is None or _cleanup_lock_loop is not loop:
        _cleanup_lock = asyncio.Lock()
        _cleanup_lock_loop = loop
    return _cleanup_lock


def _collect_cache_entries(cache_dirs: tuple[Path, ...]) -> list[_CacheEntry]:
    entries: list[_CacheEntry] = []
    for directory in cache_dirs:
        if not directory.is_dir():
            continue
        for path in directory.iterdir():
            try:
                if not path.is_file():
                    continue
                stat = path.stat()
            except OSError:
                continue
            entries.append(_CacheEntry(path=path, mtime=stat.st_mtime, size=stat.st_size))
    return entries


@to_thread
def _run_sync_cleanup(
    *,
    trigger: CleanupTrigger,
    cache_dirs: tuple[Path, ...],
    temp_dir: Path,
    strategies: tuple[str, ...],
    retention_seconds: int,
    max_size_bytes: int,
    temp_max_age_seconds: int,
    now: float,
) -> CacheCleanupReport:
    temp_removed = 0
    time_removed = 0
    size_removed = 0
    freed_bytes = 0

    if trigger == "scheduled" and temp_max_age_seconds > 0 and temp_dir.is_dir():
        temp_cutoff = now - temp_max_age_seconds
        for path in temp_dir.iterdir():
            try:
                if not path.is_file():
                    continue
                stat = path.stat()
                if stat.st_mtime < temp_cutoff:
                    path.unlink(missing_ok=True)
                    temp_removed += 1
                    freed_bytes += stat.st_size
            except OSError:
                continue

    entries = _collect_cache_entries(cache_dirs)
    if not strategies:
        return CacheCleanupReport(
            temp_removed=temp_removed,
            freed_bytes=freed_bytes,
            remaining_bytes=sum(entry.size for entry in entries),
        )

    survivors = entries
    if trigger == "scheduled" and "按时间" in strategies and retention_seconds > 0:
        time_cutoff = now - retention_seconds
        kept: list[_CacheEntry] = []
        for entry in survivors:
            if entry.mtime < time_cutoff:
                try:
                    entry.path.unlink(missing_ok=True)
                except OSError:
                    kept.append(entry)
                    continue
                time_removed += 1
                freed_bytes += entry.size
            else:
                kept.append(entry)
        survivors = kept

    total_bytes = sum(entry.size for entry in survivors)
    if "按大小" in strategies and max_size_bytes > 0 and total_bytes > max_size_bytes:
        survivors.sort(key=lambda item: (item.mtime, str(item.path)))
        for entry in survivors:
            if total_bytes <= max_size_bytes:
                break
            try:
                entry.path.unlink(missing_ok=True)
            except OSError:
                continue
            size_removed += 1
            freed_bytes += entry.size
            total_bytes -= entry.size

    return CacheCleanupReport(
        temp_removed=temp_removed,
        time_removed=time_removed,
        size_removed=size_removed,
        freed_bytes=freed_bytes,
        remaining_bytes=max(0, total_bytes),
    )


def _cleanup_strategies() -> tuple[str, ...]:
    item = parser_config.get_config("cache_cleanup_strategies")
    if not isinstance(item, GsListStrConfig):
        return ()
    selected: list[str] = []
    for raw in item.data:
        strategy = raw.strip()
        if strategy in ("按大小", "按时间") and strategy not in selected:
            selected.append(strategy)
    return tuple(selected)


def _retention_seconds() -> int:
    return max(0, int(parser_config.get_config("cache_retention_hours").data)) * 60 * 60


def _max_size_bytes() -> int:
    return max(0, int(parser_config.get_config("cache_cleanup_max_size_mb").data)) * 1024 * 1024


async def run_cache_cleanup(
    *,
    trigger: CleanupTrigger = "scheduled",
    cache_dirs: tuple[Path, ...] = (DOWNLOAD_CACHE_DIR, RENDER_CACHE_DIR),
    temp_dir: Path = DOWNLOAD_TEMP_DIR,
    strategies: tuple[str, ...] | None = None,
    retention_seconds: int | None = None,
    max_size_bytes: int | None = None,
    temp_max_age_seconds: int = 24 * 60 * 60,
    now: float | None = None,
) -> CacheCleanupReport:
    """按已启用策略执行单飞缓存清理并返回汇总结果。"""
    global _last_size_cleanup_monotonic
    active_strategies = _cleanup_strategies() if strategies is None else strategies
    active_retention = _retention_seconds() if retention_seconds is None else max(0, retention_seconds)
    active_max_size = _max_size_bytes() if max_size_bytes is None else max(0, max_size_bytes)
    timestamp = time.time() if now is None else now

    async with _get_cleanup_lock():
        report = await _run_sync_cleanup(
            trigger=trigger,
            cache_dirs=cache_dirs,
            temp_dir=temp_dir,
            strategies=active_strategies,
            retention_seconds=active_retention,
            max_size_bytes=active_max_size,
            temp_max_age_seconds=max(0, temp_max_age_seconds),
            now=timestamp,
        )
        if "按大小" in active_strategies and active_max_size > 0:
            _last_size_cleanup_monotonic = time.monotonic()

    if report.total_removed > 0:
        logger.info(
            f"[Parser·缓存] 清理完成 | trigger={trigger} | temp={report.temp_removed} "
            f"| time={report.time_removed} | size={report.size_removed} "
            f"| freed={format_size_bytes(report.freed_bytes)} "
            f"| remaining={format_size_bytes(report.remaining_bytes)}"
        )
    return report


async def _size_cleanup_worker() -> None:
    global _pending_size_cleanup, _last_size_cleanup_monotonic
    while True:
        _pending_size_cleanup = False
        elapsed = time.monotonic() - _last_size_cleanup_monotonic
        remaining = 30.0 - elapsed
        if _last_size_cleanup_monotonic > 0.0 and remaining > 0.0:
            await asyncio.sleep(remaining)
        if "按大小" not in _cleanup_strategies() or _max_size_bytes() <= 0:
            break
        await run_cache_cleanup(trigger="post_task")
        if not _pending_size_cleanup:
            break


def _on_size_cleanup_done(task: asyncio.Task[None]) -> None:
    global _size_cleanup_task
    if _size_cleanup_task is task:
        _size_cleanup_task = None
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.warning(f"[Parser·缓存] 任务后按大小清理失败 | error_type={type(exc).__name__}")


def schedule_size_cleanup() -> None:
    """任务结束后按 30 秒节流异步触发按大小清理。"""
    global _size_cleanup_task, _pending_size_cleanup
    if "按大小" not in _cleanup_strategies() or _max_size_bytes() <= 0:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    if _size_cleanup_task is not None and not _size_cleanup_task.done():
        _pending_size_cleanup = True
        return
    task = loop.create_task(_size_cleanup_worker())
    _size_cleanup_task = task
    task.add_done_callback(_on_size_cleanup_done)


async def close_cache_tasks() -> None:
    """取消并回收挂起的后台按大小清理任务。"""
    global _size_cleanup_task, _pending_size_cleanup
    _pending_size_cleanup = False
    task = _size_cleanup_task
    _size_cleanup_task = None
    if task is None or task.done():
        return
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


@scheduler.scheduled_job("interval", minutes=30)
async def clean_parser_cache() -> None:
    """每半小时按配置策略清理缓存及超过一天的异常临时文件。"""
    await run_cache_cleanup(trigger="scheduled")
