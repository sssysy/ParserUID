"""自动链接解析入口、任务调度与运行时生命周期管理。"""

from __future__ import annotations

import re
import time
import random
import asyncio
from typing import Protocol, runtime_checkable
from dataclasses import field, dataclass
from urllib.parse import urlsplit
from collections.abc import Callable, Sequence, Awaitable

from gsuid_core.sv import SV
from gsuid_core.bot import Bot
from gsuid_core.pool import to_thread
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.server import on_core_start, on_core_shutdown
from gsuid_core.utils.plugins_config.models import GsListStrConfig

from .paths import THIRDPARTY_FONTS_DIR, THIRDPARTY_SKINS_DIR, THIRDPARTY_PARSERS_DIR
from .config import parser_config
from .models import ContentItem
from .extract import (
    is_http_url,
    normalize_url,
    build_dedup_key,
    build_event_key,
    extract_match_source,
    is_pure_parser_message,
)
from .exceptions import (
    ParseException,
    format_user_error,
    sanitize_error_text,
    format_timeout_error,
)
from ..media.cache import close_cache_tasks, schedule_size_cleanup
from ..render.models import PreviewCard
from ..parsers.config import ParserItemConfig
from ..delivery.models import (
    DeliveryPlan,
    RenderCardItem,
    DeliveryOutcome,
    MediaOrTextItem,
    AlternativeGroup,
)
from ..delivery.onebot import react_to_trigger_message
from ..render.settings import init_skin_pack


class Platform(Protocol):
    """解析器声明的平台展示信息。"""

    display_name: str


@runtime_checkable
class PlanParserEntry(Protocol):
    """支持无副作用声明式投递计划的解析器接口。"""

    async def parse_plan(
        self,
        keyword: str,
        searched: re.Match[str],
    ) -> DeliveryPlan: ...


class ParserEntry(Protocol):
    """注册表返回的解析器实例。"""

    config: ParserItemConfig
    platform: Platform

    async def parse(
        self,
        keyword: str,
        searched: re.Match[str],
        *,
        desc_sink: DescriptionSink | None = None,
    ) -> Sequence[ContentItem]: ...


class ParserMatch(Protocol):
    """关键词与正则命中结果。"""

    keyword: str

    @property
    def searched(self) -> re.Match[str]: ...

    @property
    def parser(self) -> ParserEntry: ...


class ParserRegistry(Protocol):
    """解析器注册表接口。"""

    def match(self, url: str) -> ParserMatch | None: ...

    def get(self, name: str) -> ParserEntry | None: ...

    async def close(self) -> None: ...


DescriptionSink = Callable[[PreviewCard], Awaitable[None]]
SendDescription = Callable[[Bot, Event, PreviewCard], Awaitable[None]]
SendResult = Callable[[Bot, Event, Sequence[ContentItem]], Awaitable[bool]]
ExecutePlan = Callable[[Bot, Event, DeliveryPlan], Awaitable[DeliveryOutcome]]


@dataclass
class _ExpiringClaims:
    ttl: float
    claims: dict[str, float] = field(default_factory=dict)
    last_purge: float = 0.0

    def claim(self, key: str, now: float) -> bool:
        if self.ttl <= 0:
            return True
        if now - self.last_purge >= min(self.ttl, 30.0):
            self._purge(now)
        if key in self.claims:
            return False
        self.claims[key] = now
        return True

    def contains(self, key: str, now: float) -> bool:
        if self.ttl <= 0 or key not in self.claims:
            return False
        claimed_at = self.claims[key]
        if now - claimed_at > self.ttl:
            del self.claims[key]
            return False
        return True

    def _purge(self, now: float) -> None:
        expires_before = now - self.ttl
        for key, claimed_at in tuple(self.claims.items()):
            if claimed_at < expires_before:
                del self.claims[key]
        self.last_purge = now


def trigger_feedback_text(platform_display_name: str) -> str:
    """按配置生成触发反馈，并将占位符替换为平台可视名称。"""
    template = str(parser_config.get_config("trigger_feedback_text").data)
    return template.replace("{}", platform_display_name)


def onebot_emoji_reaction_ids() -> tuple[str, ...]:
    """返回配置中的有效 OneBot 表情数字 ID 列表，保留重复项。"""
    item = parser_config.get_config("onebot_emoji_reaction_ids")
    if not isinstance(item, GsListStrConfig):
        return ()
    emoji_ids: list[str] = []
    for raw in item.data:
        emoji_id = raw.strip()
        if emoji_id and emoji_id.isascii() and emoji_id.isdigit():
            emoji_ids.append(emoji_id)
    return tuple(emoji_ids)


async def _default_send_description(bot: Bot, ev: Event, description: PreviewCard) -> None:
    from ..delivery.sender import send_description

    await send_description(bot, ev, description)


async def _default_send_result(
    bot: Bot,
    ev: Event,
    result: Sequence[ContentItem],
) -> bool:
    from ..delivery.sender import send_result_for_event

    return await send_result_for_event(bot, ev, result)


async def _default_execute_plan(bot: Bot, ev: Event, plan: DeliveryPlan) -> DeliveryOutcome:
    from ..delivery.pipeline import execute_delivery_plan

    return await execute_delivery_plan(bot, ev, plan)


class ParserRuntime:
    """解析任务去重、超时与生命周期管理。"""

    def __init__(
        self,
        registry: ParserRegistry,
        *,
        send_description: SendDescription | None = None,
        send_result: SendResult | None = None,
        execute_plan: ExecutePlan | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.registry = registry
        self._custom_legacy_callbacks = send_description is not None or send_result is not None
        self._send_description = send_description or _default_send_description
        self._send_result = send_result or _default_send_result
        self._execute_plan = execute_plan or _default_execute_plan
        self._clock = clock
        self._message_claims = _ExpiringClaims(600.0)
        self._ai_block_claims = _ExpiringClaims(60.0)
        self._link_claims: _ExpiringClaims | None = None
        self._debounce_seconds: float | None = None
        self._timeout: float | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._closed = False

    async def dispatch(self, bot: Bot, ev: Event) -> bool:
        """匹配首个解析器并在后台启动任务。"""
        if self._closed:
            return False
        self._sync_limits()
        include_reply = bool(parser_config.get_config("parse_replies").data)
        source = extract_match_source(ev, include_reply=include_reply)
        if source is None:
            return False
        matched = self.registry.match(source)
        if matched is None:
            return False

        normalized_source = normalize_url(source) if is_http_url(source) else " ".join(source.split())
        if not matched.parser.config.allows_access(group_id=ev.group_id, user_id=ev.user_id):
            scope = "群聊" if ev.group_id else "私聊"
            is_whitelist = (
                matched.parser.config.whitelist_enabled
                if ev.group_id
                else matched.parser.config.private_whitelist_enabled
            )
            mode = "white" if is_whitelist else "black"
            logger.info(f"[Parser·编排] {scope}被名单拦截 | parser={matched.keyword} | mode={mode}")
            return False

        now = self._clock()
        if is_pure_parser_message(ev, source, matched.searched.group(0)):
            self._ai_block_claims.claim(build_event_key(ev), now)
        if not self._message_claims.claim(build_dedup_key(ev, normalized_source), now):
            return False
        link_claims = _require_claims(self._link_claims)
        link_key = f"{ev.session_id}\x1f{normalized_source}"
        if not link_claims.claim(link_key, now):
            logger.debug(f"[Parser·编排] 链接防抖命中 | parser={matched.keyword}")
            return False

        host = urlsplit(normalized_source).hostname if is_http_url(normalized_source) else "text"
        logger.info(f"[Parser·解析] 链接命中，开始解析 | parser={matched.keyword} | host={host or 'unknown'}")
        if bool(parser_config.get_config("send_trigger_feedback").data):
            await self._send_trigger_feedback(bot, matched.parser.platform.display_name)
        if bool(parser_config.get_config("onebot_emoji_reaction").data):
            emoji_ids = onebot_emoji_reaction_ids()
            if emoji_ids:
                emoji_id = random.choice(emoji_ids)
                reaction_task = asyncio.create_task(
                    react_to_trigger_message(ev, emoji_id),
                    name=f"ParserUID:OneBotUID-Reaction:{matched.keyword}",
                )
                self._tasks.add(reaction_task)
                reaction_task.add_done_callback(self._on_task_done)
                bot.bot._add_bg_task(reaction_task)

        task = asyncio.create_task(
            self._run_selected(bot, ev, matched),
            name=f"ParserUID:{matched.keyword}",
        )
        self._tasks.add(task)
        task.add_done_callback(self._on_task_done)
        bot.bot._add_bg_task(task)
        return True

    def should_block_ai(self, ev: Event) -> bool:
        """判断该事件是否应拦截 Core AI 回复（仅纯解析消息返回 True）。"""
        if self._closed:
            return False
        now = self._clock()
        if self._ai_block_claims.contains(build_event_key(ev), now):
            return True
        include_reply = bool(parser_config.get_config("parse_replies").data)
        source = extract_match_source(ev, include_reply=include_reply)
        if source is None:
            return False
        matched = self.registry.match(source)
        if matched is None:
            return False
        if not matched.parser.config.allows_access(group_id=ev.group_id, user_id=ev.user_id):
            return False
        return is_pure_parser_message(ev, source, matched.searched.group(0))

    async def _send_trigger_feedback(self, bot: Bot, platform_display_name: str) -> None:
        try:
            await bot.send(trigger_feedback_text(platform_display_name))
        except Exception as exc:
            error_text = sanitize_error_text(str(exc))
            logger.warning(f"[Parser·反馈] 触发文字反馈发送失败 | error_type={type(exc).__name__} | error={error_text}")

    def _sync_limits(self) -> None:
        timeout = int(parser_config.get_config("task_timeout_seconds").data)
        self._timeout = float(max(1, timeout))
        debounce = float(max(0, int(parser_config.get_config("debounce_seconds").data)))
        if self._link_claims is None or debounce != self._debounce_seconds:
            self._debounce_seconds = debounce
            self._link_claims = _ExpiringClaims(debounce)

    async def _run_selected(self, bot: Bot, ev: Event, matched: ParserMatch) -> None:
        started_at = self._clock()
        try:
            async with asyncio.timeout(_require_timeout(self._timeout)):
                await self._parse_and_send(bot, ev, matched)
        except TimeoutError:
            elapsed = self._clock() - started_at
            logger.warning(
                f"[Parser·解析] 超时 | parser={matched.keyword} | "
                f"elapsed={elapsed:.1f}s | timeout={_require_timeout(self._timeout):.1f}s"
            )
            await self._notify_error(bot, format_timeout_error(matched.parser.platform.display_name))
        except ParseException as exc:
            elapsed = self._clock() - started_at
            error_text = sanitize_error_text(str(exc))
            exc.args = (error_text,)
            exc.message = error_text
            logger.warning(
                f"[Parser·解析] 业务异常 | parser={matched.keyword} | "
                f"error_type={type(exc).__name__} | elapsed={elapsed:.1f}s | error={error_text}"
            )
            await self._notify_error(bot, format_user_error(exc, matched.parser.platform.display_name))
        except Exception as exc:
            elapsed = self._clock() - started_at
            error_text = sanitize_error_text(str(exc))
            exc.args = (error_text,)
            logger.error(
                f"[Parser·解析] 未预期异常 | parser={matched.keyword} | "
                f"error_type={type(exc).__name__} | elapsed={elapsed:.1f}s | error={error_text}",
            )
            await self._notify_error(bot, format_user_error(exc, matched.parser.platform.display_name))
        finally:
            schedule_size_cleanup()

    async def _parse_and_send(self, bot: Bot, ev: Event, matched: ParserMatch) -> None:
        parser = matched.parser
        if isinstance(parser, PlanParserEntry):
            plan = await parser.parse_plan(matched.keyword, matched.searched)
            if not self._custom_legacy_callbacks:
                await self._execute_plan(bot, ev, plan)
                return
            await self._dispatch_plan_to_legacy_callbacks(bot, ev, plan)
            return

        async def desc_sink(description: PreviewCard) -> None:
            await self._send_description(bot, ev, description)

        result = await parser.parse(
            matched.keyword,
            matched.searched,
            desc_sink=desc_sink,
        )
        await self._send_result(bot, ev, result)

    async def _dispatch_plan_to_legacy_callbacks(
        self,
        bot: Bot,
        ev: Event,
        plan: DeliveryPlan,
    ) -> None:
        send_preview = bool(parser_config.get_config("send_render_preview").data)
        send_result = bool(parser_config.get_config("send_parse_result").data)
        contents: list[ContentItem] = []
        for stage in plan.stages:
            if stage.required_config_flag == "send_render_preview" and not send_preview:
                continue
            if stage.required_config_flag == "send_parse_result" and not send_result:
                continue
            for entry in stage.entries:
                if isinstance(entry, RenderCardItem) and isinstance(entry.card, PreviewCard):
                    await self._send_description(bot, ev, entry.card)
                elif isinstance(entry, MediaOrTextItem):
                    contents.append(entry.content)
                elif isinstance(entry, AlternativeGroup):
                    for candidate in entry.candidates:
                        if isinstance(candidate, MediaOrTextItem):
                            contents.append(candidate.content)
        await self._send_result(bot, ev, contents)

    async def _notify_error(self, bot: Bot, message: str) -> None:
        try:
            await bot.send(message)
        except Exception as exc:
            error_text = sanitize_error_text(str(exc))
            logger.warning(f"[Parser·提示] 发送失败 | error_type={type(exc).__name__} | error={error_text}")

    def _on_task_done(self, task: asyncio.Task[None]) -> None:
        self._tasks.discard(task)
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            logger.error(f"[Parser·任务] 未回收异常 | error_type={type(error).__name__}")

    async def close(self) -> None:
        """取消本实例的全部后台任务并关闭注册表。"""
        if self._closed:
            return
        self._closed = True
        tasks = tuple(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        await self.registry.close()


def _require_timeout(value: float | None) -> float:
    if value is None:
        raise RuntimeError("解析运行时超时时间尚未初始化")
    return value


def _require_claims(value: _ExpiringClaims | None) -> _ExpiringClaims:
    if value is None:
        raise RuntimeError("解析运行时防抖状态尚未初始化")
    return value


async def load_default_registry() -> ParserRegistry:
    """加载默认注册表；共享接口由 core.registry 提供。"""
    from .registry import load_registry

    return await load_registry()


_runtime: ParserRuntime | None = None
_runtime_lock: asyncio.Lock | None = None
_runtime_lock_loop: asyncio.AbstractEventLoop | None = None


def _get_runtime_lock() -> asyncio.Lock:
    global _runtime_lock, _runtime_lock_loop
    loop = asyncio.get_running_loop()
    if _runtime_lock is None or _runtime_lock_loop is not loop:
        _runtime_lock = asyncio.Lock()
        _runtime_lock_loop = loop
    return _runtime_lock


async def get_runtime() -> ParserRuntime:
    """返回已装配的运行时，首次调用时懒加载注册表。"""
    global _runtime
    if _runtime is not None:
        return _runtime
    async with _get_runtime_lock():
        if _runtime is None:
            _runtime = ParserRuntime(await load_default_registry())
        return _runtime


def configure_runtime(runtime: ParserRuntime | None) -> None:
    """替换全局运行时；测试与热重载装配使用。"""
    global _runtime
    _runtime = runtime


async def close_runtime() -> None:
    """关闭并清空全局运行时。"""
    global _runtime
    async with _get_runtime_lock():
        runtime = _runtime
        _runtime = None
    if runtime is not None:
        await runtime.close()


async def reload_runtime() -> ParserRuntime:
    """在同一事件循环锁内串行关闭旧运行时并重建新快照。"""
    global _runtime
    async with _get_runtime_lock():
        old_runtime = _runtime
        _runtime = None
        if old_runtime is not None:
            await old_runtime.close()
        new_runtime = ParserRuntime(await load_default_registry())
        _runtime = new_runtime
        return new_runtime


sv = SV("ParserUID 自动解析", pm=6, area="ALL")


@sv.on_message(block=False, prefix=False)
async def on_parser_message(bot: Bot, ev: Event) -> None:
    """自动解析消息中的首个受支持链接。"""
    from ..integrations.ai_hook import ensure_ai_hook_registered

    ensure_ai_hook_registered()
    runtime = await get_runtime()
    await runtime.dispatch(bot, ev)


@on_core_start
async def _initialize_parser_runtime() -> None:
    await _ensure_addons_dirs()
    await init_skin_pack()
    await apply_render_fonts()
    await get_runtime()


async def apply_render_fonts() -> None:
    """启动时按配置向框架增量注册自定义字体；异常与缺失只记日志。"""
    from ..render.fonts import register_render_fonts
    from ..render.runtime import configure_render_fonts

    item = parser_config.get_config("render_font_families")
    configured: list[str] = []
    if isinstance(item, GsListStrConfig):
        for raw in item.data:
            name = raw.strip()
            if name and name not in configured:
                configured.append(name)
    report = await register_render_fonts(tuple(configured))
    configure_render_fonts(report.registered_families)
    if report.unsupported_core:
        if configured:
            logger.warning("[Parser·渲染] 当前 gsuid_core 版本不支持 register_html_font，已跳过自定义字体注册")
        return
    if report.registered_families:
        logger.info(
            f"[Parser·渲染] 已注册自定义字体 {len(report.registered_families)} 个 "
            f"| fonts={', '.join(report.registered_families)}"
        )
    if report.skipped_reserved:
        logger.warning(
            f"[Parser·渲染] 保留名或 CSS 通用族名禁止覆盖，已跳过 | skipped={', '.join(report.skipped_reserved)}"
        )
    if report.missing:
        logger.warning(f"[Parser·渲染] 字体未找到，已跳过 | missing={', '.join(report.missing)}")
    if report.failed:
        logger.warning(f"[Parser·渲染] 字体注册失败或与其他插件冲突，已跳过 | failed={', '.join(report.failed)}")


@to_thread
def _ensure_addons_dirs() -> None:
    """启动时创建第三方资源目录，方便管理员直接放入资源。"""
    THIRDPARTY_PARSERS_DIR.mkdir(parents=True, exist_ok=True)
    THIRDPARTY_SKINS_DIR.mkdir(parents=True, exist_ok=True)
    THIRDPARTY_FONTS_DIR.mkdir(parents=True, exist_ok=True)


@on_core_shutdown
async def _close_parser_runtime() -> None:
    await close_runtime()
    await close_cache_tasks()
    from ..render.runtime import close_render_assets

    await close_render_assets()
