"""分阶段声明式投递管线：执行卡片渲染、能力协商、回退链与合并转发。"""

from __future__ import annotations

from typing import Final, Protocol, runtime_checkable
from pathlib import Path
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit
from collections.abc import Sequence

import httpx

from gsuid_core.bot import Bot
from gsuid_core.pool import to_thread
from gsuid_core.logger import logger
from gsuid_core.models import Event, Message
from gsuid_core.segment import MessageSegment

from .models import (
    DeliveryPlan,
    DeliveryEntry,
    DeliveryStage,
    RenderCardItem,
    DeliveryOutcome,
    AlternativeGroup,
    SingleDeliveryItem,
    NativeMusicCardItem,
    summary_from_card,
)
from .onebot import send_music_card
from .music_card import sign_music_card
from ..core.models import (
    MediaKind,
    ContentItem,
    ContentKind,
    ResultSummary,
    NamedMediaProtocol,
    TextContentProtocol,
    MediaContentProtocol,
    PostSendNoticeProtocol,
)
from .capabilities import AdapterCapabilities, resolve_capabilities
from ..media.ffmpeg import probe_duration
from ..core.exceptions import (
    DEFAULT_USER_ERROR,
    ParseException,
    MusicCardException,
    ResourceLimitException,
    sanitize_error_text,
)
from ..core.text_utils import format_size_bytes, format_duration_seconds

MEDIA_LABELS: dict[MediaKind, str] = {
    "image": "图片",
    "video": "视频",
    "audio": "音频",
    "file": "文件",
}
_SEGMENT_TYPE_TO_CONTENT_KIND: dict[str, ContentKind] = {
    "text": "text",
    "image": "image",
    "video": "video",
    "record": "audio",
    "file": "file",
}
MAX_TEXT_SEGMENT_LENGTH: Final = 1500
_SENTENCE_BREAK_CHARS: Final = ("。", "！", "？", "!", "?", "；", ";")


def split_long_text(text: str, *, limit: int = MAX_TEXT_SEGMENT_LENGTH) -> tuple[str, ...]:
    """将超过上限的长文本按段落/换行边界切分为多段。"""
    if not text:
        return ()
    if limit <= 0 or len(text) <= limit:
        return (text,)
    chunks: list[str] = []
    remaining = text
    min_cut = limit // 2
    while len(remaining) > limit:
        window = remaining[:limit]
        cut = -1
        for sep in ("\n\n", "\n"):
            pos = window.rfind(sep)
            if pos >= min_cut:
                cut = pos + len(sep)
                break
        if cut < 0:
            for idx in range(len(window) - 1, min_cut - 1, -1):
                if window[idx] in _SENTENCE_BREAK_CHARS:
                    cut = idx + 1
                    break
        if cut < 0:
            cut = limit
        piece = remaining[:cut].strip()
        if piece:
            chunks.append(piece)
        remaining = remaining[cut:].lstrip()
    if remaining.strip():
        chunks.append(remaining.strip())
    return tuple(chunks)


@to_thread
def _build_image_segment(image: Path | bytes) -> Message:
    return MessageSegment.image(image)


@to_thread
def _build_non_image_segment(
    path: Path,
    kind: MediaKind,
    file_name: str | None = None,
    *,
    send_music_as_voice: bool = True,
) -> Message:
    return build_media_segment_sync(
        path,
        kind,
        file_name,
        send_music_as_voice=send_music_as_voice,
    )


@to_thread
def _read_file_size(path: Path) -> int:
    return path.stat().st_size if path.is_file() else 0


def build_media_segment_sync(
    path: Path,
    kind: MediaKind,
    file_name: str | None = None,
    *,
    send_music_as_voice: bool = True,
) -> Message:
    """将本地非图片媒体路径转换为 GsCore 消息段。"""
    if not path.is_file():
        raise FileNotFoundError("媒体文件不可用")
    file_uri = path.resolve().as_uri()
    match kind:
        case "image":
            raise ValueError("图片消息段不在此函数中构建")
        case "video":
            return Message(type="video", data=file_uri)
        case "audio":
            if send_music_as_voice:
                return Message(type="record", data=file_uri)
            name = file_name or path.name
            return Message(type="file", data=f"{name}|{file_uri}")
        case "file":
            name = file_name or path.name
            return Message(type="file", data=f"{name}|{file_uri}")
    raise ValueError("不支持的媒体类型")


def build_text_fallback(
    summary: ResultSummary | None,
    content_count: int = 0,
) -> str:
    """构建不含媒体内容的简短文字摘要。"""
    lines: list[str] = []
    if summary is not None:
        title = _single_line(summary.title)
        author = _single_line(summary.author)
        body = summary.text.strip()
        source_url = _safe_source_url(summary.source_url)
        if title:
            lines.append(f"标题：{title}")
        if author:
            lines.append(f"作者：{author}")
        if body:
            lines.append(f"正文：{body}")
        if source_url:
            lines.append(f"来源：{source_url}")
    if content_count > 0 or not lines:
        lines.append(f"内容数量：{content_count}")
    return "\n".join(lines)


def validate_contents(contents: Sequence[ContentItem]) -> None:
    """校验内容项是否满足文本或媒体协议。"""
    for item in contents:
        kind = item.kind()
        if kind == "text":
            if not isinstance(item, TextContentProtocol):
                raise TypeError("文本内容必须提供 text()")
            continue
        if kind not in MEDIA_LABELS:
            raise TypeError(f"不支持的内容类型：{kind}")
        if not isinstance(item, MediaContentProtocol):
            raise TypeError("媒体内容必须提供 path()")


@runtime_checkable
class _EventCarrier(Protocol):
    ev: Event


def _resolve_origin_msg_id(bot: Bot, ev: Event | None) -> str | None:
    if ev is not None:
        return ev.msg_id.strip() or None
    if isinstance(bot, _EventCarrier):
        return bot.ev.msg_id.strip() or None
    return None


def _extract_sent_message_id(receipt: Sequence[str] | None) -> str | None:
    if not receipt:
        return None
    for item in receipt:
        stripped = item.strip()
        if stripped:
            return stripped
    return None


def _attach_preview_reply(
    segment: Message,
    reply_msg_id: str | None,
    *,
    enabled: bool,
) -> Message | list[Message]:
    if not enabled or not reply_msg_id or segment.type not in {"image", "text"}:
        return segment
    return [Message(type="reply", data=reply_msg_id), segment]


def _entry_has_render_card(entry: DeliveryEntry) -> bool:
    if isinstance(entry, RenderCardItem):
        return True
    if isinstance(entry, AlternativeGroup):
        return any(isinstance(candidate, RenderCardItem) for candidate in entry.candidates)
    return False


def _has_more_render_cards(
    plan: DeliveryPlan,
    stage_index: int,
    entry_index: int,
    capabilities: AdapterCapabilities,
    *,
    extra_candidates: Sequence[SingleDeliveryItem] = (),
) -> bool:
    if any(isinstance(candidate, RenderCardItem) for candidate in extra_candidates):
        return True
    current_stage = plan.stages[stage_index]
    if any(_entry_has_render_card(entry) for entry in current_stage.entries[entry_index + 1 :]):
        return True
    for next_stage in plan.stages[stage_index + 1 :]:
        if next_stage.entries and _stage_enabled(next_stage, capabilities):
            if any(_entry_has_render_card(entry) for entry in next_stage.entries):
                return True
    return False


async def _send_raw(bot: Bot, payload: Message | list[Message]) -> bool:
    # 适配器发送降级边界：记录异常类型避免中断后续阶段收尾。
    try:
        _ = await bot.send(payload)
    except Exception as exc:
        logger.error(f"[Parser·发送] 消息发送失败 | error_type={type(exc).__name__}")
        return False
    return True


async def _send_preview_raw(
    bot: Bot,
    payload: Message | list[Message],
    *,
    wait_recall: bool = False,
) -> tuple[bool, str | None]:
    # 适配器发送降级边界：仅多张预览链式引用时请求回执，减少无谓等待。
    try:
        receipt = await bot.send(payload, wait_recall=True) if wait_recall else await bot.send(payload)
    except Exception as exc:
        logger.error(f"[Parser·发送] 消息发送失败 | error_type={type(exc).__name__}")
        return False, None
    if not wait_recall:
        return True, None
    return True, _extract_sent_message_id(receipt)


async def send_image_bytes_or_path(bot: Bot, image: Path | bytes) -> bool:
    """将渲染好的图片字节或本地图片路径发送到会话。"""
    try:
        segment = await _build_image_segment(image)
    except OSError as exc:
        logger.error(f"[Parser·发送] 预览卡片读取失败 | error_type={type(exc).__name__}")
        return False
    return await _send_raw(bot, segment)


@dataclass(frozen=True, slots=True)
class _BuiltMediaSegment:
    segment: Message | None = None
    failure: str | None = None
    notices: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class _BuiltContent:
    segments: tuple[Message, ...] = ()
    failures: tuple[str, ...] = ()
    notices: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class _PendingMessage:
    segment: Message
    tags: tuple[str, ...] = ()
    notices: tuple[str, ...] = ()


async def _validate_media_limits(
    path: Path,
    duration: float,
    kind: MediaKind,
    capabilities: AdapterCapabilities,
) -> None:
    size = await _read_file_size(path)
    if size > capabilities.max_file_size_bytes:
        raise ResourceLimitException(f"文件大小超出限制（上限 {format_size_bytes(capabilities.max_file_size_bytes)}）")
    if kind not in {"video", "audio"}:
        return
    limit = capabilities.max_video_duration_seconds if kind == "video" else capabilities.max_audio_duration_seconds
    actual = duration if duration > 0 else 0.0
    if actual <= 0:
        probed = await probe_duration(path)
        actual = probed if probed is not None and probed > 0 else 0.0
    if actual <= 0:
        return
    if actual > limit:
        raise ResourceLimitException(f"{MEDIA_LABELS[kind]}时长超出限制（上限 {format_duration_seconds(limit)}）")


async def _build_media_segment(
    item: MediaContentProtocol,
    kind: MediaKind,
    capabilities: AdapterCapabilities,
) -> _BuiltMediaSegment:
    # 单项媒体下载/校验失败属于发送降级边界，不能阻断后续内容。
    try:
        path = await item.path()
        await _validate_media_limits(path, item.duration, kind, capabilities)
        notices = item.post_send_notices if isinstance(item, PostSendNoticeProtocol) else ()
        if kind == "image":
            return _BuiltMediaSegment(segment=await _build_image_segment(path), notices=notices)
        file_name = item.name if isinstance(item, NamedMediaProtocol) and item.name else None
        return _BuiltMediaSegment(
            segment=await _build_non_image_segment(
                path,
                kind,
                file_name,
                send_music_as_voice=capabilities.send_music_as_voice,
            ),
            notices=notices,
        )
    except ResourceLimitException as exc:
        error_text = sanitize_error_text(str(exc), hide_local_paths=True) or DEFAULT_USER_ERROR
        logger.warning(f"[Parser·发送] {MEDIA_LABELS[kind]}超出限制，已跳过 | error_type={type(exc).__name__}")
        return _BuiltMediaSegment(failure=f"跳过解析：{error_text}")
    except (ParseException, httpx.HTTPError, OSError, TimeoutError, RuntimeError) as exc:
        error_text = sanitize_error_text(str(exc), hide_local_paths=True)
        if not error_text:
            error_text = "下载超时" if isinstance(exc, TimeoutError) else DEFAULT_USER_ERROR
        logger.warning(f"[Parser·发送] {MEDIA_LABELS[kind]}内容不可用 | error_type={type(exc).__name__}")
        return _BuiltMediaSegment(failure=f"解析失败：{error_text}")


async def build_single_content_segments(
    item: ContentItem,
    capabilities: AdapterCapabilities,
) -> _BuiltContent:
    """把单个 ContentItem 转换为消息段及可选失败提示。"""
    kind = item.kind()
    if kind == "text":
        if not isinstance(item, TextContentProtocol):
            raise TypeError("文本内容必须提供 text()")
        text = item.text()
        chunks = split_long_text(text)
        return _BuiltContent(segments=tuple(MessageSegment.text(chunk) for chunk in chunks))
    if not isinstance(item, MediaContentProtocol):
        raise TypeError("媒体内容必须提供 path()")
    built = await _build_media_segment(item, kind, capabilities)
    return _BuiltContent(
        segments=(built.segment,) if built.segment is not None else (),
        failures=(built.failure,) if built.failure is not None else (),
        notices=built.notices,
    )


def _stage_enabled(stage: DeliveryStage, capabilities: AdapterCapabilities) -> bool:
    if stage.required_config_flag == "send_render_preview":
        return capabilities.send_render_preview
    if stage.required_config_flag == "send_parse_result":
        return capabilities.send_parse_result
    return True


def _should_skip(skip_tags: tuple[str, ...], delivered_tags: set[str]) -> bool:
    return bool(skip_tags) and any(tag in delivered_tags for tag in skip_tags)


def _segment_matches_always_forward(
    segment: Message,
    always_forward_types: frozenset[ContentKind],
) -> bool:
    if not always_forward_types or segment.type is None:
        return False
    if segment.type not in _SEGMENT_TYPE_TO_CONTENT_KIND:
        return False
    return _SEGMENT_TYPE_TO_CONTENT_KIND[segment.type] in always_forward_types


async def _render_card_segment(
    item: RenderCardItem,
    *,
    capabilities: AdapterCapabilities,
    proxy: str | None,
) -> tuple[Message | None, bool]:
    """渲染卡片并返回消息段及是否成功以图片形式渲染。"""
    from ..render.runtime import render_preview

    try:
        image_bytes = await render_preview(
            item.card,
            skin=capabilities.skin_pack,
            proxy=proxy,
        )
    except Exception as exc:
        logger.warning(f"[Parser·投递] 预览卡片渲染异常，尝试文本降级 | error_type={type(exc).__name__}")
        image_bytes = b""

    if image_bytes:
        try:
            return await _build_image_segment(image_bytes), True
        except OSError as exc:
            logger.error(f"[Parser·投递] 预览卡片编码失败 | error_type={type(exc).__name__}")

    fallback = item.fallback_text
    if fallback is None:
        fallback = build_text_fallback(summary_from_card(item.card), 0)
    if fallback.strip():
        return MessageSegment.text(fallback), False
    return None, False


async def execute_delivery_plan(
    bot: Bot,
    ev: Event | None,
    plan: DeliveryPlan,
    *,
    capabilities: AdapterCapabilities | None = None,
) -> DeliveryOutcome:
    """按阶段执行声明式投递计划，统一处理渲染、能力协商、回退链与合并转发。"""
    caps = capabilities if capabilities is not None else resolve_capabilities(ev)
    if caps.forward_threshold < 0:
        raise ValueError("合并转发阈值不能为负数")
    origin_msg_id = _resolve_origin_msg_id(bot, ev)
    next_preview_reply_id = origin_msg_id
    delivered_tags: set[str] = set()
    all_failures: list[str] = []
    any_sent = False

    for stage_index, stage in enumerate(plan.stages):
        if not stage.entries or not _stage_enabled(stage, caps):
            continue

        stage_failures: list[str] = []
        pending_items: list[_PendingMessage] = []

        async def send_notices(notices: Sequence[str]) -> None:
            nonlocal any_sent
            if not notices:
                return
            # 后置提示独立发送，确保在文件发出后可见且不被合并转发吞掉。
            if await _send_raw(bot, MessageSegment.text("\n".join(notices))):
                any_sent = True

        async def flush_pending() -> None:
            nonlocal any_sent
            if not pending_items:
                return
            snapshot = list(pending_items)
            pending_items.clear()
            count = len(snapshot)
            hit_always_forward = any(
                _segment_matches_always_forward(entry.segment, caps.always_forward_types) for entry in snapshot
            )
            should_merge = hit_always_forward or (caps.forward_threshold > 0 and count >= caps.forward_threshold)
            if should_merge and caps.supports_node:
                logger.info(f"[Parser·发送] 使用合并转发 | stage={stage.name} | count={count}")
                if await _send_raw(bot, [MessageSegment.node([entry.segment for entry in snapshot])]):
                    any_sent = True
                    for entry in snapshot:
                        delivered_tags.update(entry.tags)
                    await send_notices([notice for entry in snapshot for notice in entry.notices])
                return
            if should_merge:
                logger.info(f"[Parser·发送] 合并转发不可用，改为逐条发送 | stage={stage.name} | count={count}")
            for entry in snapshot:
                if await _send_raw(bot, [entry.segment]):
                    any_sent = True
                    delivered_tags.update(entry.tags)
                    await send_notices(entry.notices)

        async def should_skip_now(required: tuple[str, ...]) -> bool:
            if not required:
                return False
            if _should_skip(required, delivered_tags):
                return True
            if any(tag in entry.tags for entry in pending_items for tag in required):
                await flush_pending()
                return _should_skip(required, delivered_tags)
            return False

        async def deliver_single(
            item: SingleDeliveryItem,
            *,
            extra_tags: tuple[str, ...] = (),
            fallback_extra_tags: tuple[str, ...] = (),
            suppress_failures: bool = False,
            has_more_preview_cards: bool = False,
        ) -> tuple[bool, tuple[str, ...]]:
            """尝试执行单个投递项，返回 (是否已投递或已入队, 产生的失败提示)。"""
            nonlocal any_sent, next_preview_reply_id
            if await should_skip_now(item.skip_if_delivered):
                return False, ()

            if isinstance(item, NativeMusicCardItem):
                if not caps.send_qq_music_card or not caps.supports_onebot_ark:
                    return False, ()
                target_ev = ev if ev is not None else bot.ev
                try:
                    signed_json = await sign_music_card(item.info)
                except MusicCardException as exc:
                    logger.warning(f"[Parser·音乐卡片] 签名失败，继续后续投递 | error_type={type(exc).__name__}")
                    return False, ()
                await flush_pending()
                if await send_music_card(target_ev, signed_json):
                    any_sent = True
                    delivered_tags.update(item.tags)
                    delivered_tags.update(extra_tags)
                    return True, ()
                return False, ()

            if isinstance(item, RenderCardItem):
                segment, rendered_as_image = await _render_card_segment(
                    item,
                    capabilities=caps,
                    proxy=plan.proxy,
                )
                if segment is None:
                    return False, ()
                tags_to_add = (*item.tags, *extra_tags) if rendered_as_image else fallback_extra_tags
                if item.merge_policy == "never":
                    await flush_pending()
                    payload = _attach_preview_reply(
                        segment,
                        next_preview_reply_id,
                        enabled=caps.reply_render_preview,
                    )
                    wait_recall = caps.reply_render_preview and has_more_preview_cards
                    ok, sent_msg_id = await _send_preview_raw(bot, payload, wait_recall=wait_recall)
                    if ok:
                        any_sent = True
                        delivered_tags.update(tags_to_add)
                        if wait_recall:
                            next_preview_reply_id = sent_msg_id or origin_msg_id
                        return True, ()
                    return False, ()
                if item.merge_policy == "always":
                    await flush_pending()
                    if caps.supports_node:
                        if await _send_raw(bot, [MessageSegment.node([segment])]):
                            any_sent = True
                            delivered_tags.update(tags_to_add)
                            return True, ()
                        return False, ()
                    payload = _attach_preview_reply(
                        segment,
                        next_preview_reply_id,
                        enabled=caps.reply_render_preview,
                    )
                    wait_recall = caps.reply_render_preview and has_more_preview_cards
                    ok, sent_msg_id = await _send_preview_raw(bot, payload, wait_recall=wait_recall)
                    if ok:
                        any_sent = True
                        delivered_tags.update(tags_to_add)
                        if wait_recall:
                            next_preview_reply_id = sent_msg_id or origin_msg_id
                        return True, ()
                    return False, ()
                pending_items.append(_PendingMessage(segment=segment, tags=tags_to_add))
                return True, ()

            # MediaOrTextItem
            built = await build_single_content_segments(item.content, caps)
            if not built.segments:
                if built.failures and not suppress_failures:
                    stage_failures.extend(built.failures)
                return False, built.failures

            if item.merge_policy == "never":
                await flush_pending()
                sent_any = False
                for seg in built.segments:
                    if await _send_raw(bot, [seg]):
                        sent_any = True
                if sent_any:
                    any_sent = True
                    delivered_tags.update(item.tags)
                    delivered_tags.update(extra_tags)
                    await send_notices(built.notices)
                    return True, built.failures
                return False, built.failures

            if item.merge_policy == "always":
                await flush_pending()
                if caps.supports_node:
                    if await _send_raw(bot, [MessageSegment.node(list(built.segments))]):
                        any_sent = True
                        delivered_tags.update(item.tags)
                        delivered_tags.update(extra_tags)
                        await send_notices(built.notices)
                        return True, built.failures
                    return False, built.failures
                sent_any = False
                for seg in built.segments:
                    if await _send_raw(bot, [seg]):
                        sent_any = True
                if sent_any:
                    any_sent = True
                    delivered_tags.update(item.tags)
                    delivered_tags.update(extra_tags)
                    await send_notices(built.notices)
                    return True, built.failures
                return False, built.failures

            item_tags = (*item.tags, *extra_tags)
            last_index = len(built.segments) - 1
            for seg_index, seg in enumerate(built.segments):
                pending_items.append(
                    _PendingMessage(
                        segment=seg,
                        tags=item_tags,
                        notices=built.notices if seg_index == last_index else (),
                    )
                )
            return True, built.failures

        for entry_index, entry in enumerate(stage.entries):
            if await should_skip_now(entry.skip_if_delivered):
                continue
            if isinstance(entry, AlternativeGroup):
                group_succeeded = False
                last_failures: tuple[str, ...] = ()
                for cand_index, candidate in enumerate(entry.candidates):
                    extra = (entry.group_id, *(f"{entry.group_id}:{tag}" for tag in candidate.tags))
                    extra_candidates = () if entry.stop_on_success else entry.candidates[cand_index + 1 :]
                    ok, cand_failures = await deliver_single(
                        candidate,
                        extra_tags=extra,
                        fallback_extra_tags=(entry.group_id,),
                        suppress_failures=entry.stop_on_success,
                        has_more_preview_cards=_has_more_render_cards(
                            plan,
                            stage_index,
                            entry_index,
                            caps,
                            extra_candidates=extra_candidates,
                        ),
                    )
                    if cand_failures:
                        last_failures = cand_failures
                    if ok:
                        group_succeeded = True
                        if entry.stop_on_success:
                            break
                if not group_succeeded and last_failures and entry.stop_on_success:
                    stage_failures.extend(last_failures)
                continue

            await deliver_single(
                entry,
                has_more_preview_cards=_has_more_render_cards(plan, stage_index, entry_index, caps),
            )

        await flush_pending()
        if stage_failures:
            all_failures.extend(stage_failures)
            # 失败提示独立发送，避免被合并转发适配器吞掉或延迟展示。
            if await _send_raw(bot, MessageSegment.text("\n".join(stage_failures))):
                any_sent = True

    return DeliveryOutcome(
        sent=any_sent,
        delivered_tags=frozenset(delivered_tags),
        failures=tuple(all_failures),
    )


def _single_line(value: str) -> str:
    return " ".join(value.split())


def _safe_source_url(value: str) -> str:
    raw = value.strip()
    if not raw:
        return ""
    try:
        parsed = urlsplit(raw)
        port = parsed.port
    except ValueError:
        return ""

    host = parsed.hostname
    if parsed.scheme not in ("http", "https") or not host:
        return ""
    netloc = f"[{host}]" if ":" in host else host
    if port is not None:
        netloc = f"{netloc}:{port}"
    return urlunsplit((parsed.scheme, netloc, parsed.path, "", ""))
