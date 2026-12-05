"""纯解析消息跳过 Core AI 回复的 H01（BEFORE_AI_CHAT）拦截钩子。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from gsuid_core.logger import logger
from gsuid_core.models import Event

from ..core.runtime import sv, get_runtime

if TYPE_CHECKING:
    from gsuid_core.ai_core.hooks import AgentHookResult, AgentHookContext

_ai_hook_registered = False


def _is_sv_authorized(ev: Event) -> bool:
    """校验插件与自动解析 SV 是否对当前事件开放，避免关闭插件后误拦 AI。"""
    # GsCore SV 暂未暴露独立的权限预检函数，需与框架规则保持同步。
    plugin = sv.plugins
    if not plugin.enabled or not sv.enabled:
        return False
    user_pm = int(ev.user_pm)
    if user_pm > plugin.pm or user_pm > sv.pm:
        return False
    if ev.group_id in plugin.black_list or ev.user_id in plugin.black_list:
        return False
    if ev.group_id in sv.black_list or ev.user_id in sv.black_list:
        return False
    plugin_area = plugin.area
    if not (
        plugin_area in {"SV", "ALL"}
        or (ev.user_type == "group" and plugin_area == "GROUP")
        or (ev.user_type == "direct" and plugin_area == "DIRECT")
    ):
        return False
    if not (
        sv.area == "ALL"
        or plugin_area == "ALL"
        or (ev.user_type == "group" and sv.area == "GROUP")
        or (ev.user_type == "direct" and sv.area == "DIRECT")
    ):
        return False
    if plugin.white_list and plugin.white_list != [""]:
        if ev.user_id not in plugin.white_list and ev.group_id not in plugin.white_list:
            return False
    bot_black = [bot_id for bot_id in plugin.bot_black_list if bot_id]
    if bot_black and ev.bot_self_id in bot_black:
        return False
    bot_white = [bot_id for bot_id in plugin.bot_white_list if bot_id]
    if bot_white and ev.bot_self_id not in bot_white:
        return False
    if sv.white_list and sv.white_list != [""]:
        if ev.user_id not in sv.white_list and ev.group_id not in sv.white_list:
            return False
    return True


def _collect_turn_events(primary_ev: Event) -> tuple[Event, ...]:
    """读取当前 AI 收件箱批次中的全部事件；含命令回执或连发普通消息时不拦。"""
    from gsuid_core.ai_core.inbox.turn import current_turn

    turn = current_turn()
    if turn is None or not turn.entries:
        return (primary_ev,)
    if any(entry.receipt is not None for entry in turn.entries):
        return ()
    return tuple(entry.event for entry in turn.entries)


async def _block_ai_if_parsed(ctx: AgentHookContext) -> AgentHookResult | None:
    if ctx.ev is None:
        return None
    events = _collect_turn_events(ctx.ev)
    if not events:
        return None
    runtime = await get_runtime()
    for event in events:
        if not _is_sv_authorized(event) or not runtime.should_block_ai(event):
            return None
    logger.info(f"[Parser·AI拦截] 纯解析消息跳过 AI 回复 | session={ctx.session_id} | count={len(events)}")
    return ctx.abort("handled_by_parser")


def ensure_ai_hook_registered() -> bool:
    """在 Core 启用 AI 时按需注册 H01 拦截钩子，避免关闭 AI 时加载 ai_core。"""
    global _ai_hook_registered
    if _ai_hook_registered:
        return True
    try:
        from gsuid_core.ai_core.configs.ai_config import ai_config
    except ImportError:
        return False
    if not bool(ai_config.get_config("enable").data):
        return False
    from gsuid_core.ai_core.hooks import AgentHookPoint, on_agent_hook

    on_agent_hook(AgentHookPoint.BEFORE_AI_CHAT, priority=400)(_block_ai_if_parsed)
    _ai_hook_registered = True
    logger.info("[Parser·AI拦截] 已注册 BEFORE_AI_CHAT 拦截钩子")
    return True


def unregister_ai_hook() -> None:
    """插件关闭或重载时摘除本模块注册的 AI 拦截钩子。"""
    global _ai_hook_registered
    if not _ai_hook_registered:
        return
    from gsuid_core.ai_core.hooks import drop_hooks_for_module

    drop_hooks_for_module(__name__)
    _ai_hook_registered = False
