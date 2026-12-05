"""声明式多阶段投递计划与能力协商数据模型。"""

from __future__ import annotations

from typing import Literal, TypeAlias
from dataclasses import dataclass
from collections.abc import Sequence

from ..core.models import (
    ContentItem,
    MusicCardInfo,
    ResultSummary,
    LyricContentProtocol,
    MusicCardContentProtocol,
)
from ..render.models import Renderable, PreviewCard, RawImageCard

MergePolicy: TypeAlias = Literal["auto", "never", "always"]
StageConfigFlag: TypeAlias = Literal["send_render_preview", "send_parse_result"]


@dataclass(frozen=True, slots=True)
class RenderCardItem:
    """需要渲染后以图片形式发送的预览卡片项。"""

    card: Renderable
    fallback_text: str | None = None
    merge_policy: MergePolicy = "never"
    tags: frozenset[str] = frozenset({"preview"})
    skip_if_delivered: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class MediaOrTextItem:
    """包装常规文本或惰性媒体内容项。"""

    content: ContentItem
    merge_policy: MergePolicy = "auto"
    tags: frozenset[str] = frozenset()
    skip_if_delivered: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class NativeMusicCardItem:
    """OneBot 原生 QQ 音乐 Ark 卡片投递项。"""

    info: MusicCardInfo
    merge_policy: MergePolicy = "never"
    tags: frozenset[str] = frozenset({"music_card"})
    skip_if_delivered: tuple[str, ...] = ()


SingleDeliveryItem: TypeAlias = RenderCardItem | MediaOrTextItem | NativeMusicCardItem


@dataclass(frozen=True, slots=True)
class AlternativeGroup:
    """声明式回退链：按顺序尝试候选，默认首个成功即止。"""

    candidates: tuple[SingleDeliveryItem, ...]
    group_id: str
    stop_on_success: bool = True
    skip_if_delivered: tuple[str, ...] = ()


DeliveryEntry: TypeAlias = SingleDeliveryItem | AlternativeGroup


@dataclass(frozen=True, slots=True)
class DeliveryStage:
    """独立投递阶段：不同阶段顺序执行，阶段内 auto 项按阈值合并转发。"""

    name: str
    entries: tuple[DeliveryEntry, ...]
    required_config_flag: StageConfigFlag | None = None


@dataclass(frozen=True, slots=True)
class DeliveryPlan:
    """解析器统一产出的无副作用声明式投递计划。"""

    stages: tuple[DeliveryStage, ...]
    summary: ResultSummary | None = None
    proxy: str | None = None


@dataclass(frozen=True, slots=True)
class DeliveryOutcome:
    """单次投递计划执行的观测结果。"""

    sent: bool
    delivered_tags: frozenset[str]
    failures: tuple[str, ...] = ()


def summary_from_card(card: Renderable) -> ResultSummary:
    """从预览卡片派生纯文本回退摘要。"""
    if isinstance(card, RawImageCard):
        return ResultSummary(
            title=card.title,
            author=card.author_name,
            text=card.text,
            source_url=card.source_url or "",
        )
    if isinstance(card, PreviewCard):
        author_name = card.author.name if card.author is not None else ""
        return ResultSummary(
            title=card.title,
            author=author_name,
            text=card.text,
            source_url=card.source_url or "",
        )
    return ResultSummary()


def derive_plan_summary(plan: DeliveryPlan) -> ResultSummary | None:
    """优先返回显式 summary，缺失时自动从首个预览卡片派生。"""
    if plan.summary is not None:
        return plan.summary
    for stage in plan.stages:
        for entry in stage.entries:
            if isinstance(entry, RenderCardItem):
                return summary_from_card(entry.card)
            if isinstance(entry, AlternativeGroup):
                for candidate in entry.candidates:
                    if isinstance(candidate, RenderCardItem):
                        return summary_from_card(candidate.card)
    return None


def entries_from_legacy_contents(contents: Sequence[ContentItem]) -> tuple[DeliveryEntry, ...]:
    """把旧式有序 ContentItem 列表翻译为标准声明式投递项序列。"""
    entries: list[DeliveryEntry] = []
    for item in contents:
        if item.kind() == "audio" and isinstance(item, MusicCardContentProtocol) and item.music_card is not None:
            entries.append(NativeMusicCardItem(info=item.music_card))
            entries.append(MediaOrTextItem(content=item))
            continue
        if isinstance(item, LyricContentProtocol):
            entries.append(
                MediaOrTextItem(
                    content=item,
                    tags=frozenset({"lyric"}),
                    skip_if_delivered=("music_card",),
                )
            )
            continue
        entries.append(MediaOrTextItem(content=item))
    return tuple(entries)
