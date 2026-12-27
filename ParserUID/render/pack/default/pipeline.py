"""默认皮肤的资源准备流程与模板上下文构建。"""

from __future__ import annotations

from typing import Final
from pathlib import Path

from PIL import Image, ImageOps

from gsuid_core.pool import to_thread

from ...models import (
    Author,
    Metric,
    Comment,
    CodeBlock,
    TextBlock,
    ImageBlock,
    QuoteBlock,
    TableBlock,
    PreviewCard,
    BadgeRowBlock,
    KeyValueBlock,
    CommentSegment,
    CommentEmoteSize,
    CommentTextSegment,
    CommentEmoteSegment,
)
from ...helpers import (
    IconName,
    circle,
    data_uri,
    fit_width,
    read_rgba,
    fit_contain,
    data_uri_svg,
    fade_vertical,
    ambient_background,
    metric_icon_source,
    empty_image_placeholder,
)
from ...registry import DEFAULT_METRIC_COLOR
from ...template_data import (
    TemplateCard,
    TemplateCode,
    TemplateText,
    TemplateBadge,
    TemplateBlock,
    TemplateImage,
    TemplateQuote,
    TemplateReply,
    TemplateTable,
    TemplateMetric,
    TemplateComment,
    TemplateBadgeRow,
    TemplateKeyValue,
    TemplateImageGroup,
    TemplateCommentText,
    TemplateCommentEmote,
    TemplateKeyValueItem,
    TemplateCommentSegment,
)

VIDEO_WIDTH: Final = 1000
METRIC_ICON_DIR: Final = Path(__file__).with_name("metrics")


def _metric_icon_name(label: str) -> IconName:
    lookup: dict[str, IconName] = {
        "阅读": "eye",
        "观看": "eye",
        "浏览": "eye",
        "查看": "eye",
        "播放": "play",
        "点赞": "heart",
        "获赞": "heart",
        "喜欢": "heart",
        "赞同": "heart",
        "评论": "comment",
        "回复": "reply",
        "收藏": "star",
        "追番": "star",
        "书签": "bookmark",
        "分享": "share",
        "转推": "share",
        "投币": "coin",
        "粉丝": "fans",
        "关注": "follow",
        "时长": "clock",
    }
    return lookup[label] if label in lookup else "eye"


def _svg_uri(name: IconName) -> str:
    path = METRIC_ICON_DIR / f"{name}.svg"
    return data_uri_svg(path.read_text(encoding="utf-8"))


def _metric_icon(metric: Metric, *, metric_color: str) -> TemplateMetric:
    if not metric.show_icon:
        return TemplateMetric(label=metric.label, value=metric.value)
    path = metric.icon_path
    if path is None:
        path = METRIC_ICON_DIR / f"{_metric_icon_name(metric.label)}.svg"
    if not path.is_absolute():
        raise ValueError("指标图标必须使用绝对路径")
    if path.suffix.lower() == ".svg":
        return TemplateMetric(
            label=metric.label,
            value=metric.value,
            icon_uri=data_uri_svg(path.read_text(encoding="utf-8")),
            icon_color=metric_color,
        )
    return TemplateMetric(
        label=metric.label,
        value=metric.value,
        icon_uri=data_uri(metric_icon_source(path)),
    )


def _read_local_image(path: Path | None) -> Path | None:
    return path if path is not None and path.is_file() else None


def _avatar_data(author: Author | None, size: int) -> tuple[str, str]:
    if author is None:
        return "", ""
    path = _read_local_image(author.avatar_path)
    if path is None:
        return author.name, ""
    try:
        avatar = read_rgba(path)
    except (OSError, ValueError):
        return author.name, ""
    return author.name, data_uri(circle(avatar, size))


def _content_image(path: Path) -> TemplateImage | None:
    try:
        image = fit_width(read_rgba(path), 1240)
    except (OSError, ValueError):
        return None
    return TemplateImage(
        uri=data_uri(image),
        width=image.width,
        height=image.height,
    )


def _logo_uri(path: Path | None) -> str:
    local = _read_local_image(path)
    if local is None:
        return ""
    try:
        image = fit_contain(read_rgba(local), (64, 64))
    except (OSError, ValueError):
        return ""
    return data_uri(image)


def _comment_emote_uri(path: Path | None, size: CommentEmoteSize) -> str:
    local = _read_local_image(path)
    if local is None:
        return ""
    edge = 160 if size == "large" else 96
    try:
        image = read_rgba(local)
    except (OSError, ValueError):
        return ""
    if max(image.size) > edge:
        # 保留真实宽高比，避免宽幅表情两侧产生多余透明留白。
        image = ImageOps.contain(image, (edge, edge), method=Image.Resampling.LANCZOS)
    return data_uri(image)


def _comment_segments(segments: tuple[CommentSegment, ...]) -> tuple[TemplateCommentSegment, ...]:
    result: list[TemplateCommentSegment] = []
    for segment in segments:
        if isinstance(segment, CommentTextSegment):
            result.append(TemplateCommentText(text=segment.text))
        elif isinstance(segment, CommentEmoteSegment):
            result.append(
                TemplateCommentEmote(
                    text=segment.text,
                    uri=_comment_emote_uri(segment.path, segment.size),
                    size=segment.size,
                )
            )
    return tuple(result)


def _comment_images(images: tuple[ImageBlock, ...]) -> tuple[TemplateImage, ...]:
    result: list[TemplateImage] = []
    for item in images:
        local = _read_local_image(item.path)
        if local is None:
            continue
        rendered = _content_image(local)
        if rendered is None:
            continue
        result.append(
            TemplateImage(
                uri=rendered.uri,
                width=rendered.width,
                height=rendered.height,
                caption=item.caption,
            )
        )
    return tuple(result)


def _comment_template(comment: Comment) -> TemplateComment:
    _, avatar_uri = _avatar_data(
        Author(name=comment.author_name, avatar_path=comment.avatar_path),
        120,
    )
    replies: list[TemplateReply] = []
    for reply in comment.replies:
        _, reply_uri = _avatar_data(
            Author(name=reply.author_name, avatar_path=reply.avatar_path),
            90,
        )
        replies.append(
            TemplateReply(
                author_name=reply.author_name,
                text=reply.text,
                avatar_uri=reply_uri,
                parent_author=reply.parent_author,
                segments=_comment_segments(reply.segments),
                images=_comment_images(reply.images),
            )
        )
    return TemplateComment(
        author_name=comment.author_name,
        text=comment.text,
        avatar_uri=avatar_uri,
        location=comment.location,
        timestamp=comment.timestamp,
        like_icon_uri=_svg_uri("heart"),
        like_count=comment.like_count,
        reply_icon_uri=_svg_uri("comment"),
        reply_count=comment.reply_count,
        replies=tuple(replies),
        segments=_comment_segments(comment.segments),
        images=_comment_images(comment.images),
    )


def _image_group(images: list[TemplateImage]) -> TemplateImageGroup:
    if len(images) == 1:
        return TemplateImageGroup(images=(images[0],), columns=1, layout="single")
    if len(images) == 2:
        return TemplateImageGroup(images=tuple(images), columns=2, layout="stacked")
    return TemplateImageGroup(
        images=tuple(images[:9]),
        columns=3,
        layout="grid",
        hidden_count=max(0, len(images) - 9),
    )


def _blocks(card: PreviewCard) -> tuple[TemplateBlock, ...]:
    result: list[TemplateBlock] = []
    pending: list[TemplateImage] = []

    def flush() -> None:
        if pending:
            result.append(_image_group(pending))
            pending.clear()

    for block in card.blocks:
        if isinstance(block, TextBlock):
            flush()
            result.append(
                TemplateText(
                    block.text,
                    style=block.style,
                    segments=_comment_segments(block.segments),
                )
            )
            continue
        if isinstance(block, KeyValueBlock):
            flush()
            if block.entries:
                result.append(
                    TemplateKeyValue(
                        entries=tuple(
                            TemplateKeyValueItem(label=item.label, value=item.value, wide=item.wide)
                            for item in block.entries
                        ),
                        title=block.title,
                    )
                )
            continue
        if isinstance(block, BadgeRowBlock):
            flush()
            if block.badges:
                result.append(
                    TemplateBadgeRow(
                        badges=tuple(TemplateBadge(text=badge.text, tone=badge.tone) for badge in block.badges),
                    )
                )
            continue
        if isinstance(block, CodeBlock):
            flush()
            if block.code:
                result.append(TemplateCode(code=block.code, language=block.language))
            continue
        if isinstance(block, QuoteBlock):
            flush()
            if block.text or block.label or block.segments:
                result.append(
                    TemplateQuote(
                        text=block.text,
                        label=block.label,
                        tone=block.tone,
                        segments=_comment_segments(block.segments),
                    )
                )
            continue
        if isinstance(block, TableBlock):
            flush()
            if block.headers or block.rows:
                result.append(
                    TemplateTable(
                        headers=block.headers,
                        rows=block.rows,
                        truncated_rows=block.truncated_rows,
                    )
                )
            continue
        if isinstance(block, ImageBlock):
            local = _read_local_image(block.path)
            if local is None:
                continue
            content_image = _content_image(local)
            if content_image is None:
                continue
            pending.append(
                TemplateImage(
                    uri=content_image.uri,
                    width=content_image.width,
                    height=content_image.height,
                    caption=block.caption,
                )
            )
    flush()
    return tuple(result)


def _hero_data(card: PreviewCard, *, dark: bool) -> str:
    local = _read_local_image(card.cover_path)
    if local is None:
        return ""
    try:
        source = read_rgba(local)
    except (OSError, ValueError):
        return ""
    if dark:
        hero = fit_width(source, VIDEO_WIDTH)
        return data_uri(fade_vertical(hero, top_ratio=0.12, bottom_ratio=0.28))
    cover = fit_width(source, 1240)
    return data_uri(fade_vertical(cover, top_ratio=0.09, bottom_ratio=0.2))


def _ambient_data(card: PreviewCard) -> str:
    local = _read_local_image(card.cover_path)
    if local is None:
        return ""
    try:
        source = read_rgba(local)
    except (OSError, ValueError):
        return ""
    background = ambient_background(
        source,
        size=(VIDEO_WIDTH, 1600),
        blur=54,
        wash=(5, 7, 12, 155),
    )
    return data_uri(background)


def _build_template_card(
    card: PreviewCard,
    *,
    dark: bool,
    metric_color: str,
) -> TemplateCard:
    author_name, avatar_uri = _avatar_data(card.author, 150 if dark else 160)
    if card.author is None:
        author_name = card.platform_display_name
    author_description = card.author.description if card.author is not None else None
    author_uid = card.author.uid if card.author is not None else None
    metrics = tuple(_metric_icon(metric, metric_color=metric_color) for metric in card.metrics)
    author_metrics = (
        tuple(_metric_icon(metric, metric_color=metric_color) for metric in card.author.metrics)
        if card.author is not None
        else ()
    )
    repost = (
        _build_template_card(card.repost, dark=dark, metric_color=metric_color) if card.repost is not None else None
    )
    blocks = _blocks(card)
    hero_uri = _hero_data(card, dark=dark)
    has_content_images = any(isinstance(block, TemplateImageGroup) for block in blocks)
    common_meta = tuple(item for item in (card.timestamp, author_description) if item)
    profile_note = " · ".join(
        item for item in (author_description or "", f"用户 ID：{author_uid}" if author_uid else "") if item
    )
    return TemplateCard(
        platform_display_name=card.platform_display_name,
        platform_logo_uri=_logo_uri(card.platform_logo_path),
        title=card.title,
        text=card.text,
        author_name=author_name,
        author_description=author_description,
        author_uid=author_uid,
        author_avatar_uri=avatar_uri,
        author_metrics=author_metrics,
        timestamp=card.timestamp,
        source_url=card.source_url,
        hero_uri=hero_uri,
        ambient_uri=_ambient_data(card) if dark else "",
        show_hero=bool(hero_uri) and not has_content_images,
        blocks=blocks,
        metrics=metrics,
        comments=tuple(_comment_template(comment) for comment in card.comments),
        extra_info=card.extra_info,
        repost=repost,
        common_meta=common_meta,
        profile_note=profile_note,
        is_video=card.is_video,
        empty_image_placeholder=empty_image_placeholder((1240, 700)),
        play_icon_uri=_svg_uri("play"),
        clock_icon_uri=_svg_uri("clock"),
        video_duration=card.video_duration,
        video_quality=card.video_quality,
    )


@to_thread
def prepare_template_card(
    card: PreviewCard,
    *,
    dark: bool,
    metric_color: str = DEFAULT_METRIC_COLOR,
) -> TemplateCard:
    """在工作线程中将预取完毕的 PreviewCard 转换为默认皮肤 Jinja 视图。"""
    return _build_template_card(card, dark=dark, metric_color=metric_color)
