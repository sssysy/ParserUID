"""渲染器平台无关数据模型与渲染画布配置定义。"""

from __future__ import annotations

from typing import Final, Literal, ClassVar, TypeAlias
from pathlib import Path
from dataclasses import field, dataclass
from collections.abc import Mapping, Sequence

DEFAULT_CARD_FOOTER: Final = "Create by GsCore & Power by ParserUID"

BadgeTone: TypeAlias = Literal["neutral", "info", "success", "warning", "danger"]
QuoteTone: TypeAlias = Literal["neutral", "note", "tip", "warning", "danger"]
TextBlockStyle: TypeAlias = Literal["paragraph", "heading1", "heading2", "heading3"]
RenderTheme: TypeAlias = Literal["light", "dark"]
RgbColor: TypeAlias = tuple[int, int, int]


@dataclass(frozen=True, slots=True)
class Metric:
    """卡片上展示的一组标签与数值。"""

    label: str
    value: str
    icon_path: Path | None = None
    show_icon: bool = True


@dataclass(frozen=True, slots=True)
class Author:
    """卡片作者信息，可附带本地头像。"""

    name: str
    description: str | None = None
    uid: str | None = None
    avatar_path: Path | None = None
    avatar_url: str | None = None
    avatar_headers: Mapping[str, str] = field(default_factory=dict)
    metrics: tuple[Metric, ...] = ()


@dataclass(frozen=True, slots=True)
class ImageBlock:
    """放在正文原始位置的图片。"""

    path: Path | None = None
    url: str | None = None
    caption: str | None = None
    headers: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if (self.path is None) == (self.url is None):
            raise ValueError("图片块必须且只能提供本地路径或远程地址")


@dataclass(frozen=True, slots=True)
class TextBlock:
    """放在正文原始位置的文本。"""

    text: str
    style: TextBlockStyle = "paragraph"
    segments: tuple[CommentSegment, ...] = ()
    kind: ClassVar[Literal["text"]] = "text"


@dataclass(frozen=True, slots=True)
class KeyValueItem:
    """键值对网格中的单项。"""

    label: str
    value: str
    wide: bool = False


@dataclass(frozen=True, slots=True)
class KeyValueBlock:
    """结构化参数网格块，适合资源信息、游戏参数、音乐详情等。"""

    entries: tuple[KeyValueItem, ...]
    title: str | None = None
    kind: ClassVar[Literal["key_value"]] = "key_value"


@dataclass(frozen=True, slots=True)
class BadgeItem:
    """状态或分类胶囊标签项。"""

    text: str
    tone: BadgeTone = "neutral"


@dataclass(frozen=True, slots=True)
class BadgeRowBlock:
    """一行可换行的胶囊标签组。"""

    badges: tuple[BadgeItem, ...]
    kind: ClassVar[Literal["badges"]] = "badges"


@dataclass(frozen=True, slots=True)
class CodeBlock:
    """等宽代码块或链接/哈希摘要块。"""

    code: str
    language: str = ""
    kind: ClassVar[Literal["code"]] = "code"


@dataclass(frozen=True, slots=True)
class QuoteBlock:
    """引用块或带提示级别的 Alert 块。"""

    text: str
    label: str = ""
    tone: QuoteTone = "neutral"
    segments: tuple[CommentSegment, ...] = ()
    kind: ClassVar[Literal["quote"]] = "quote"


@dataclass(frozen=True, slots=True)
class TableBlock:
    """通用二维表格块。"""

    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    truncated_rows: int = 0
    kind: ClassVar[Literal["table"]] = "table"


CardBlock: TypeAlias = TextBlock | ImageBlock | KeyValueBlock | BadgeRowBlock | CodeBlock | QuoteBlock | TableBlock


CommentEmoteSize: TypeAlias = Literal["small", "large"]


@dataclass(frozen=True, slots=True)
class CommentTextSegment:
    """评论正文中的纯文本片段。"""

    text: str
    kind: ClassVar[Literal["text"]] = "text"


@dataclass(frozen=True, slots=True)
class CommentEmoteSegment:
    """评论正文中的行内表情或大表情片段。"""

    text: str
    path: Path | None = None
    url: str | None = None
    size: CommentEmoteSize = "small"
    headers: Mapping[str, str] = field(default_factory=dict)
    kind: ClassVar[Literal["emote"]] = "emote"


CommentSegment: TypeAlias = CommentTextSegment | CommentEmoteSegment


@dataclass(frozen=True, slots=True)
class CommentReply:
    """根评论下方展示的一条一级回复。"""

    author_name: str
    text: str
    avatar_path: Path | None = None
    avatar_url: str | None = None
    parent_author: str | None = None
    segments: tuple[CommentSegment, ...] = ()
    images: tuple[ImageBlock, ...] = ()


@dataclass(frozen=True, slots=True)
class Comment:
    """一条根评论及其可选的一级回复。"""

    author_name: str
    text: str
    avatar_path: Path | None = None
    avatar_url: str | None = None
    location: str | None = None
    timestamp: str | None = None
    like_count: str | None = None
    reply_count: str | None = None
    replies: tuple[CommentReply, ...] = ()
    segments: tuple[CommentSegment, ...] = ()
    images: tuple[ImageBlock, ...] = ()


@dataclass(frozen=True, slots=True)
class CardAsset:
    """卡片视图声明的托管图片资产，由渲染层统一预取与裁剪。"""

    key: str
    path: Path | None = None
    url: str | None = None
    headers: Mapping[str, str] = field(default_factory=dict)
    circle_size: int | None = None
    width: int | None = None
    max_width: int | None = None
    max_height: int | None = None


@dataclass(frozen=True, slots=True)
class RenderProfile:
    """可选的局部画布配置覆盖；字段为 None 时沿用下层默认值。"""

    layout_width: int | None = None
    output_width: int | None = None
    theme: RenderTheme | None = None
    background_rgb: RgbColor | None = None
    cutoff_dot_rgb: RgbColor | None = None
    max_height: int | None = None
    fade_bottom: bool | None = None
    footer: str | None = None


@dataclass(frozen=True, slots=True)
class ResolvedRenderProfile:
    """已完成默认值合并的完整渲染画布配置。"""

    layout_width: int = 620
    output_width: int = 1240
    theme: RenderTheme = "light"
    background_rgb: RgbColor = (248, 250, 252)
    cutoff_dot_rgb: RgbColor = (148, 163, 184)
    max_height: int = 8192
    fade_bottom: bool = False
    footer: str = DEFAULT_CARD_FOOTER


COMMON_LIGHT_PROFILE: Final = ResolvedRenderProfile(
    layout_width=620,
    output_width=1240,
    theme="light",
    background_rgb=(248, 250, 252),
    cutoff_dot_rgb=(148, 163, 184),
    max_height=8192,
    fade_bottom=False,
    footer=DEFAULT_CARD_FOOTER,
)

VIDEO_DARK_PROFILE: Final = ResolvedRenderProfile(
    layout_width=1000,
    output_width=2000,
    theme="dark",
    background_rgb=(8, 9, 11),
    cutoff_dot_rgb=(226, 232, 240),
    max_height=8192,
    fade_bottom=False,
    footer=DEFAULT_CARD_FOOTER,
)


def merge_render_profile(
    base: ResolvedRenderProfile,
    *overrides: RenderProfile | None,
) -> ResolvedRenderProfile:
    """按顺序把多层可选 RenderProfile 覆盖合并到基础配置上。"""
    current = base
    for override in overrides:
        if override is None:
            continue
        theme = override.theme if override.theme is not None else current.theme
        default_bg: RgbColor = (8, 9, 11) if theme == "dark" else (248, 250, 252)
        default_dot: RgbColor = (226, 232, 240) if theme == "dark" else (148, 163, 184)
        bg = (
            override.background_rgb
            if override.background_rgb is not None
            else (
                default_bg if override.theme is not None and override.theme != current.theme else current.background_rgb
            )
        )
        dot = (
            override.cutoff_dot_rgb
            if override.cutoff_dot_rgb is not None
            else (
                default_dot
                if override.theme is not None and override.theme != current.theme
                else current.cutoff_dot_rgb
            )
        )
        current = ResolvedRenderProfile(
            layout_width=override.layout_width if override.layout_width is not None else current.layout_width,
            output_width=override.output_width if override.output_width is not None else current.output_width,
            theme=theme,
            background_rgb=bg,
            cutoff_dot_rgb=dot,
            max_height=override.max_height if override.max_height is not None else current.max_height,
            fade_bottom=override.fade_bottom if override.fade_bottom is not None else current.fade_bottom,
            footer=override.footer if override.footer is not None else current.footer,
        )
    return current


@dataclass(frozen=True, slots=True)
class RawImageCard:
    """解析器直接产出的图片预览卡（如折线图、PIL 拼图、网页截图）。"""

    platform_name: str
    platform_display_name: str
    title: str = ""
    text: str = ""
    author_name: str = ""
    source_url: str | None = None
    image_path: Path | None = None
    image_bytes: bytes | None = None
    profile: RenderProfile | None = None

    def __post_init__(self) -> None:
        if self.image_path is None and self.image_bytes is None:
            raise ValueError("RawImageCard 必须提供 image_path 或 image_bytes")


@dataclass(frozen=True, slots=True)
class PreviewCard:
    """渲染器接受的平台无关卡片数据与可选平台视图载荷。"""

    platform_name: str
    platform_display_name: str
    title: str
    platform_logo_path: Path | None = None
    text: str = ""
    author: Author | None = None
    timestamp: str | None = None
    source_url: str | None = None
    cover_path: Path | None = None
    cover_url: str | None = None
    cover_headers: Mapping[str, str] = field(default_factory=dict)
    blocks: tuple[CardBlock, ...] = ()
    metrics: tuple[Metric, ...] = ()
    comments: tuple[Comment, ...] = ()
    extra_info: str | None = None
    repost: PreviewCard | None = None
    video_duration: str | None = None
    video_quality: str | None = None
    card_type: str = "common"
    view: str | None = None
    view_data: object | None = None
    view_assets: tuple[CardAsset, ...] = ()
    template_dir: Path | None = None
    render_profile: RenderProfile | None = None

    @property
    def is_video(self) -> bool:
        """返回是否应使用视频版式。"""
        return self.card_type == "video" or self.video_duration is not None or self.video_quality is not None

    @property
    def image_paths(self) -> Sequence[Path]:
        """按展示顺序返回已下载到本地的正文图片。"""
        return tuple(block.path for block in self.blocks if isinstance(block, ImageBlock) and block.path is not None)


Renderable: TypeAlias = PreviewCard | RawImageCard
