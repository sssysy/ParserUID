"""适配器与全局配置综合出的投递能力画像。"""

from __future__ import annotations

from dataclasses import dataclass

from gsuid_core.models import Event
from gsuid_core.utils.plugins_config.models import GsListStrConfig
from gsuid_core.utils.plugins_config.gs_config import sp_config

from .onebot import onebot_call_api_available
from ..core.config import parser_config, max_file_size_bytes
from ..core.models import ContentKind
from ..render.settings import default_skin_pack

_FORWARD_TYPE_MAP: dict[str, ContentKind] = {
    "文字": "text",
    "图片": "image",
    "视频": "video",
    "音频": "audio",
    "文件": "file",
}


def _resolve_always_forward_types() -> frozenset[ContentKind]:
    cfg = parser_config.get_config("always_forward_types")
    if not isinstance(cfg, GsListStrConfig):
        return frozenset()
    selected: set[ContentKind] = set()
    for raw in cfg.data:
        label = raw.strip()
        if label in _FORWARD_TYPE_MAP:
            selected.add(_FORWARD_TYPE_MAP[label])
    return frozenset(selected)


@dataclass(frozen=True, slots=True)
class AdapterCapabilities:
    """当前事件上下文下的投递能力与策略快照。"""

    supports_node: bool
    supports_onebot_ark: bool
    send_music_as_voice: bool
    send_render_preview: bool
    send_parse_result: bool
    send_qq_music_card: bool
    forward_threshold: int
    max_file_size_bytes: int
    max_video_duration_seconds: float
    max_audio_duration_seconds: float
    skin_pack: str
    reply_render_preview: bool = False
    always_forward_types: frozenset[ContentKind] = frozenset()


def resolve_capabilities(ev: Event | None = None) -> AdapterCapabilities:
    """结合当前全局配置与可选扩展探测结果构造能力画像。"""
    del ev
    return AdapterCapabilities(
        supports_node=str(sp_config.get_config("EnableForwardMessage").data) in {"允许", "合并为一条消息"},
        supports_onebot_ark=onebot_call_api_available(),
        send_music_as_voice=bool(parser_config.get_config("send_music_as_voice").data),
        send_render_preview=bool(parser_config.get_config("send_render_preview").data),
        send_parse_result=bool(parser_config.get_config("send_parse_result").data),
        send_qq_music_card=bool(parser_config.get_config("send_qq_music_card").data),
        forward_threshold=max(0, int(parser_config.get_config("node_threshold").data)),
        max_file_size_bytes=max_file_size_bytes(),
        max_video_duration_seconds=float(max(1, int(parser_config.get_config("max_video_duration_minutes").data)) * 60),
        max_audio_duration_seconds=float(max(1, int(parser_config.get_config("max_audio_duration_minutes").data)) * 60),
        skin_pack=default_skin_pack(),
        reply_render_preview=bool(parser_config.get_config("reply_render_preview").data),
        always_forward_types=_resolve_always_forward_types(),
    )
