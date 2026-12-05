import asyncio
from typing import Final, TypedDict
from urllib.parse import urlparse

import msgspec

from gsuid_core.logger import logger
from gsuid_core.data_store import get_res_path
from gsuid_core.utils.plugins_config.models import (
    GSC,
    GsDivider,
    GsIntConfig,
    GsStrConfig,
    GsBoolConfig,
    GsListStrConfig,
)
from gsuid_core.utils.plugins_config.gs_config import StringConfig

PLUGIN_NAME: Final = "ParserUID"
DATA_DIR: Final = get_res_path(PLUGIN_NAME)
CONFIG_PATH: Final = DATA_DIR / "config.json"
RENDER_SETTINGS_PATH: Final = DATA_DIR / "render_settings.json"
THIRDPARTY_PARSERS_DIR: Final = DATA_DIR / "addons" / "parsers"
THIRDPARTY_SKINS_DIR: Final = DATA_DIR / "addons" / "skins"

DEFAULT_SKIN_PACK: Final = "default"
DEFAULT_ONEBOT_EMOJI_ID: Final = "289"
MAX_CARD_IMAGE_BLOCKS: Final = 9


CONFIG_DEFAULT: dict[str, GSC] = {
    "parse_settings_divider": GsDivider(
        title="解析设置",
        desc="",
        data="解析设置",
    ),
    "parse_replies": GsBoolConfig(
        title="解析引用内容",
        desc="开启后会解析引用消息中存在的链接",
        data=True,
    ),
    "onebot_emoji_reaction": GsBoolConfig(
        title="对 OneBotUID 触发解析时启用贴表情",
        desc="仅在通过 [OneBotUID](https://github.com/xiowo/OneBotUID) 连接至 GsCore 时生效；解析命中后对触发消息贴表情，未安装 OneBotUID 时自动跳过。",
        data=False,
    ),
    "onebot_emoji_reaction_ids": GsListStrConfig(
        title="贴表情 ID 列表",
        desc="填写QQ 表情数字 ID，有多个时随机抽取一个",
        data=[DEFAULT_ONEBOT_EMOJI_ID],
    ),
    "send_trigger_feedback": GsBoolConfig(
        title="解析触发文字反馈",
        desc="开启后解析触发时发送设置的文本",
        data=False,
    ),
    "trigger_feedback_text": GsStrConfig(
        title="解析触发反馈文本",
        desc="发送触发反馈时使用；{} 会替换为解析器的平台名称。",
        data="识别: {} | 正在解析...",
    ),
    "task_timeout_seconds": GsIntConfig(
        title="任务超时时间 (秒)",
        desc="超时将主动结束解析",
        data=180,
    ),
    "max_file_size_mb": GsIntConfig(
        title="文件大小上限 (MB)",
        desc="单个媒体文件的下载大小上限，超过将跳过解析",
        data=100,
    ),
    "max_video_duration_minutes": GsIntConfig(
        title="视频时长上限 (分钟)",
        desc="单个视频的最大时长，超过将跳过解析",
        data=30,
    ),
    "max_audio_duration_minutes": GsIntConfig(
        title="音频时长上限 (分钟)",
        desc="单个音频的最大时长，超过将跳过解析",
        data=20,
    ),
    "debounce_seconds": GsIntConfig(
        title="防抖时长 (秒)",
        desc="指定时间内反复触发同链接解析将自动忽略，设置为 0 则关闭该功能",
        data=300,
    ),
    "proxy_url": GsStrConfig(
        title="代理地址",
        desc="如 http://127.0.0.1:7890。配置后记得在对应解析器中开启代理开关！",
        data="",
        regex=r"^(|https?://[^\s]+)$",
    ),
    "send_settings_divider": GsDivider(
        title="发送设置",
        desc="",
        data="发送设置",
    ),
    "send_render_preview": GsBoolConfig(
        title="发送预览卡片",
        desc="关闭后将不发送预览卡片 (独立开关，不影响解析结果发送)",
        data=True,
    ),
    "compress_large_render": GsBoolConfig(
        title="预览图过大进行压缩",
        desc="开启后，渲染图超过 2 MB 时转换为 JPEG",
        data=False,
    ),
    "send_parse_result": GsBoolConfig(
        title="发送解析结果",
        desc="关闭后将不会进行正文内容解析 (独立开关，不影响预览卡片发送)",
        data=True,
    ),
    "send_music_as_voice": GsBoolConfig(
        title="音乐解析发送语音",
        desc="开启后将在音乐解析结果增加语音发送",
        data=True,
    ),
    "send_qq_music_card": GsBoolConfig(
        title="QQ 音乐卡片发送",
        desc="仅限 OneBotUID 适配器连接可用，开启后将在音乐解析结果增加卡片发送",
        data=False,
    ),
    "node_threshold": GsIntConfig(
        title="合并转发阈值",
        desc="结果内容达到该数量时尝试合并转发",
        data=3,
    ),
    "render_font_families": GsListStrConfig(
        title="图片渲染字体列表",
        desc="按序从上往下依次注册，请确保输入字体已在系统中安装！重启后生效",
        data=[],
    ),
    "cache_settings_divider": GsDivider(
        title="缓存设置",
        desc="",
        data="缓存设置",
    ),
    "cache_cleanup_strategies": GsListStrConfig(
        title="缓存清理策略",
        desc="可多选，不选将不进行清理任务",
        data=["按大小", "按时间"],
        options=["按大小", "按时间"],
    ),
    "cache_retention_hours": GsIntConfig(
        title="缓存保留时长 (小时)",
        desc="按时间清理时的缓存保留时长",
        data=1,
    ),
    "cache_cleanup_max_size_mb": GsIntConfig(
        title="触发清理大小 (MB)",
        desc="按大小清理时的缓存大小上限",
        data=2048,
    ),
}

parser_config: Final = StringConfig(PLUGIN_NAME, CONFIG_PATH, CONFIG_DEFAULT)

_LEGACY_CONFIG_KEYS: Final = (
    "enabled",
    "default_session_enabled",
    "whitelist",
    "blacklist",
    "max_concurrent_parses",
    "default_skin_pack",
    "show_download_failure",
    "card_image_limit",
    "node_enabled",
    "node_supported_sessions",
    "cache_cleanup_time",
    "cache_retention_days",
)
_SKIN_NAME_ALLOWED: Final = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-")


class RenderSettingsFile(TypedDict):
    """Plugin Page 管理的渲染设置。"""

    schema_version: int
    skin_pack: str


def _safe_skin_name(value: str) -> str:
    skin = value.strip()
    if skin and all(char in _SKIN_NAME_ALLOWED for char in skin):
        return skin
    return DEFAULT_SKIN_PACK


def _read_render_settings() -> RenderSettingsFile | None:
    if not RENDER_SETTINGS_PATH.is_file():
        return None
    try:
        payload = msgspec.json.decode(
            RENDER_SETTINGS_PATH.read_bytes(),
            type=RenderSettingsFile,
        )
    except (OSError, msgspec.DecodeError) as exc:
        logger.warning(f"[Parser·配置] 渲染设置读取失败 | error_type={type(exc).__name__}")
        return None
    if payload["schema_version"] != 1:
        logger.warning("[Parser·配置] 渲染设置版本不受支持，已回落到默认皮肤")
        return None
    return payload


def _write_render_settings(skin_pack: str) -> None:
    payload: RenderSettingsFile = {
        "schema_version": 1,
        "skin_pack": skin_pack,
    }
    encoded = msgspec.json.format(msgspec.json.encode(payload), indent=2)
    temporary = RENDER_SETTINGS_PATH.with_name(f"{RENDER_SETTINGS_PATH.name}.part")
    RENDER_SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary.write_bytes(encoded)
    temporary.replace(RENDER_SETTINGS_PATH)


def _legacy_skin_pack() -> str | None:
    if "default_skin_pack" not in parser_config.config:
        return None
    value = parser_config.config["default_skin_pack"].data
    if not isinstance(value, str) or not value.strip():
        return None
    return _safe_skin_name(value)


def _initial_skin_pack() -> str:
    settings = _read_render_settings()
    if settings is not None:
        return _safe_skin_name(settings["skin_pack"])

    legacy = _legacy_skin_pack()
    if legacy is None:
        return DEFAULT_SKIN_PACK
    try:
        _write_render_settings(legacy)
    except OSError as exc:
        logger.warning(f"[Parser·配置] 皮肤设置迁移失败 | error_type={type(exc).__name__}")
    return legacy


def _prune_legacy_config() -> None:
    changed = False
    for key in _LEGACY_CONFIG_KEYS:
        if key in parser_config.config:
            del parser_config.config[key]
            changed = True
    if changed:
        parser_config.sort_config()


_current_skin_pack = _initial_skin_pack()
_prune_legacy_config()


def default_skin_pack() -> str:
    """返回 Plugin Page 当前选择的皮肤包名。"""
    return _current_skin_pack


def card_image_limit() -> int:
    """返回固定的预览卡片正文图片数量上限。"""
    return MAX_CARD_IMAGE_BLOCKS


def render_preview_enabled() -> bool:
    """返回是否渲染并发送解析器提供的预览卡片。"""
    return bool(parser_config.get_config("send_render_preview").data)


def large_render_compression_enabled() -> bool:
    """返回是否把超过 2 MB 的渲染图转换为 JPEG。"""
    return bool(parser_config.get_config("compress_large_render").data)


def parse_result_enabled() -> bool:
    """返回是否发送解析器返回的结果内容。"""
    return bool(parser_config.get_config("send_parse_result").data)


def music_as_voice_enabled() -> bool:
    """返回音乐解析结果是否以语音形式发送。"""
    return bool(parser_config.get_config("send_music_as_voice").data)


def qq_music_card_enabled() -> bool:
    """返回是否在发送音频的同时附带 QQ 音乐卡片。"""
    return bool(parser_config.get_config("send_qq_music_card").data)


def trigger_feedback_enabled() -> bool:
    """返回是否在解析触发时发送文字反馈。"""
    return bool(parser_config.get_config("send_trigger_feedback").data)


def trigger_feedback_text(platform_display_name: str) -> str:
    """按配置生成触发反馈，并将占位符替换为平台可视名称。"""
    template = str(parser_config.get_config("trigger_feedback_text").data)
    return template.replace("{}", platform_display_name)


def onebot_emoji_reaction_enabled() -> bool:
    """返回是否对 OneBotUID 触发的解析消息贴表情。"""
    return bool(parser_config.get_config("onebot_emoji_reaction").data)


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


def max_file_size_bytes() -> int:
    """返回单文件下载上限，单位字节。"""
    megabytes = max(1, int(parser_config.get_config("max_file_size_mb").data))
    return megabytes * 1024 * 1024


def max_video_duration_seconds() -> float:
    """返回单视频时长上限，单位秒。"""
    minutes = max(1, int(parser_config.get_config("max_video_duration_minutes").data))
    return float(minutes * 60)


def max_audio_duration_seconds() -> float:
    """返回单音频时长上限，单位秒。"""
    minutes = max(1, int(parser_config.get_config("max_audio_duration_minutes").data))
    return float(minutes * 60)


def cache_cleanup_strategies() -> tuple[str, ...]:
    """返回已启用的缓存清理策略。"""
    item = parser_config.get_config("cache_cleanup_strategies")
    if not isinstance(item, GsListStrConfig):
        return ()
    selected: list[str] = []
    for raw in item.data:
        strategy = raw.strip()
        if strategy in ("按大小", "按时间") and strategy not in selected:
            selected.append(strategy)
    return tuple(selected)


def cache_retention_seconds() -> int:
    """返回缓存保留时长，单位秒；0 表示不按时间自动清理。"""
    hours = max(0, int(parser_config.get_config("cache_retention_hours").data))
    return hours * 60 * 60


def cache_cleanup_max_size_bytes() -> int:
    """返回触发缓存清理的大小上限，单位字节；0 表示不按大小自动清理。"""
    megabytes = max(0, int(parser_config.get_config("cache_cleanup_max_size_mb").data))
    return megabytes * 1024 * 1024


def render_font_families() -> tuple[str, ...]:
    """返回按顺序去重后的图片渲染字体家族名。"""
    item = parser_config.get_config("render_font_families")
    if not isinstance(item, GsListStrConfig):
        return ()
    names: list[str] = []
    for raw in item.data:
        name = raw.strip()
        if name and name not in names:
            names.append(name)
    return tuple(names)


def proxy_url() -> str | None:
    """返回校验后的全局 HTTP(S) 代理地址，空值或非法值视为直连。"""
    raw = str(parser_config.get_config("proxy_url").data).strip()
    if not raw:
        return None
    parsed = urlparse(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    if port is not None and not 1 <= port <= 65535:
        return None
    return raw


async def save_skin_pack(skin_pack: str) -> None:
    """保存 Plugin Page 的皮肤选择。"""
    global _current_skin_pack
    skin = _safe_skin_name(skin_pack)
    await asyncio.to_thread(_write_render_settings, skin)
    _current_skin_pack = skin
