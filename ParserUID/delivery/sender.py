"""统一发送层兼容门面：对外保留稳定接口，核心投递收口至 delivery/pipeline.py。"""

from __future__ import annotations

from pathlib import Path
from contextvars import ContextVar
from collections.abc import Sequence

from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event, Message

from .models import (
    DeliveryPlan,
    DeliveryStage,
    RenderCardItem,
    entries_from_legacy_contents,
)
from .pipeline import (
    MEDIA_LABELS as MEDIA_LABELS,
    validate_contents,
    build_text_fallback as build_text_fallback,
    execute_delivery_plan,
    build_media_segment_sync,
    send_image_bytes_or_path,
    build_single_content_segments,
)
from ..core.config import parser_config
from ..core.models import MediaKind, ContentItem, ContentKind, ResultSummary
from .capabilities import AdapterCapabilities, resolve_capabilities
from ..render.models import Renderable

_CURRENT_SEND_PROXY: ContextVar[str | None] = ContextVar("parser_uid_send_proxy", default=None)


def send_proxy_context() -> ContextVar[str | None]:
    """返回当前发送链路的代理上下文，供解析器调度临时设置。"""
    return _CURRENT_SEND_PROXY


def _media_segment(path: Path, kind: MediaKind, file_name: str | None = None) -> Message:
    """兼容辅助函数：按当前全局配置构建非图片媒体消息段。"""
    return build_media_segment_sync(
        path,
        kind,
        file_name,
        send_music_as_voice=bool(parser_config.get_config("send_music_as_voice").data),
    )


async def _build_segments(
    contents: Sequence[ContentItem],
) -> tuple[list[Message], list[str]]:
    """兼容辅助函数：按顺序将内容列表转换为消息段与失败提示。"""
    caps = resolve_capabilities()
    segments: list[Message] = []
    failures: list[str] = []
    for item in contents:
        built = await build_single_content_segments(item, caps)
        segments.extend(built.segments)
        failures.extend(built.failures)
    return segments, failures


async def send_preview_card(bot: Bot, image: Path | bytes) -> bool:
    """发送已由渲染层生成的预览卡片。"""
    return await send_image_bytes_or_path(bot, image)


async def send_description(
    bot: Bot,
    ev: Event,
    description: Renderable,
) -> None:
    """通过统一投递管线渲染并发送单张描述卡片。"""
    caps = resolve_capabilities(ev)
    plan = DeliveryPlan(
        stages=(
            DeliveryStage(
                name="preview",
                entries=(RenderCardItem(card=description, fallback_text=""),),
            ),
        ),
        proxy=_CURRENT_SEND_PROXY.get(),
    )
    outcome = await execute_delivery_plan(bot, ev, plan, capabilities=caps)
    if not outcome.sent:
        logger.warning("[Parser·发送] 描述卡片渲染或发送失败")


async def send_parse_result(
    bot: Bot,
    contents: Sequence[ContentItem],
    *,
    summary: ResultSummary | None = None,
    forward_threshold: int = 3,
    supports_node: bool = True,
    always_forward_types: frozenset[ContentKind] | None = None,
) -> bool:
    """按输入顺序发送解析结果；返回是否已交给 Core 发送队列。"""
    validate_contents(contents)
    if forward_threshold < 0:
        raise ValueError("合并转发阈值不能为负数")
    if not contents:
        logger.info("[Parser·发送] 解析结果为空，不发送")
        return False

    base_caps = resolve_capabilities()
    caps = AdapterCapabilities(
        supports_node=supports_node,
        supports_onebot_ark=base_caps.supports_onebot_ark,
        send_music_as_voice=base_caps.send_music_as_voice,
        send_render_preview=base_caps.send_render_preview,
        send_parse_result=True,
        send_qq_music_card=base_caps.send_qq_music_card,
        forward_threshold=forward_threshold,
        max_file_size_bytes=base_caps.max_file_size_bytes,
        max_video_duration_seconds=base_caps.max_video_duration_seconds,
        max_audio_duration_seconds=base_caps.max_audio_duration_seconds,
        skin_pack=base_caps.skin_pack,
        reply_render_preview=base_caps.reply_render_preview,
        always_forward_types=(base_caps.always_forward_types if always_forward_types is None else always_forward_types),
    )
    plan = DeliveryPlan(
        stages=(
            DeliveryStage(
                name="content",
                entries=entries_from_legacy_contents(contents),
            ),
        ),
        summary=summary,
    )
    outcome = await execute_delivery_plan(bot, None, plan, capabilities=caps)
    return outcome.sent


async def send_result_for_event(
    bot: Bot,
    ev: Event,
    contents: Sequence[ContentItem],
    *,
    summary: ResultSummary | None = None,
) -> bool:
    """按单个事件使用 ParserUID 当前生效的配置发送。"""
    caps = resolve_capabilities(ev)
    return await send_parse_result(
        bot,
        contents,
        summary=summary,
        forward_threshold=caps.forward_threshold,
        supports_node=caps.supports_node,
        always_forward_types=caps.always_forward_types,
    )
