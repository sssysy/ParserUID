"""ParserUID 插件全局 StringConfig 配置定义与跨模块配置校验。"""

from __future__ import annotations

from typing import Final
from urllib.parse import urlparse

from gsuid_core.utils.plugins_config.models import (
    GSC,
    GsDivider,
    GsIntConfig,
    GsStrConfig,
    GsBoolConfig,
    GsListStrConfig,
    GsRepeatGroupConfig,
)
from gsuid_core.utils.plugins_config.gs_config import StringConfig

from .paths import CONFIG_PATH, PLUGIN_NAME

MAX_CARD_IMAGE_BLOCKS: Final = 9


def _music_sign_param_row(key: str = "", value: str = "") -> dict[str, GSC]:
    return {
        "key": GsStrConfig(
            title="参数名",
            desc="查询参数键名，如 url、jump、key",
            data=key,
        ),
        "value": GsStrConfig(
            title="参数值",
            desc="查询参数值，支持占位符：{URL}(音频直链)、{JUMP}(跳转链接)、{SONG}(歌曲名)、{SINGER}(歌手名)、{COVER}(封面链接)",
            data=value,
        ),
    }


def _extract_music_sign_params(cfg: GsRepeatGroupConfig) -> dict[str, str]:
    params: dict[str, str] = {}
    for row in cfg.data:
        if "key" not in row or "value" not in row:
            continue
        key_cfg = row["key"]
        val_cfg = row["value"]
        if not isinstance(key_cfg, GsStrConfig) or not isinstance(val_cfg, GsStrConfig):
            continue
        key = key_cfg.data.strip()
        if not key:
            continue
        params[key] = val_cfg.data.strip()
    return params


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
        data=["289"],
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
    "reply_render_preview": GsBoolConfig(
        title="预览卡片引用原消息",
        desc="开启后，首张预览卡片引用触发解析的原消息，多张预览卡片依次引用上一张（依赖适配器支持，如 OneBotUID；合并转发时不附带）",
        data=False,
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
    "send_live_photo_as_video": GsBoolConfig(
        title="实况图发送视频",
        desc="默认关闭（发送静态图片）；开启后下载实况片段并合成为视频发送",
        data=False,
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
    "always_forward_types": GsListStrConfig(
        title="当包含以下内容时始终合并转发",
        desc="结果包含任意已勾选类型时始终使用合并转发（不受合并转发阈值限制，依赖适配器支持合并转发）",
        data=[],
        options=["文字", "图片", "视频", "音频", "文件"],
    ),
    "render_font_families": GsListStrConfig(
        title="图片渲染字体列表",
        desc="按序从上往下优先注册，支持系统已安装字体或 data/ParserUID/addons/fonts/ 中的自定义字体（填家族名或文件名）；重启或重载插件后生效",
        data=[],
    ),
    "music_sign_settings_divider": GsDivider(
        title="音乐签名配置",
        desc="",
        data="音乐签名配置",
    ),
    "music_sign_api_url": GsStrConfig(
        title="音乐签名 API 地址",
        desc="QQ 音乐卡片签名服务完整 URL",
        data="https://oiapi.net/api/QQMusicJSONArk",
        regex=r"^(|https?://[^\s]+)$",
    ),
    "music_sign_params": GsRepeatGroupConfig(
        title="请求参数",
        desc="向音乐签名 API 发起请求时携带的全部查询参数；参数值支持占位符：{URL}(音频直链)、{JUMP}(跳转链接)、{SONG}(歌曲名)、{SINGER}(歌手名)、{COVER}(封面链接)，替换结果为空时自动跳过该参数",
        data=[
            _music_sign_param_row("url", "{URL}"),
            _music_sign_param_row("jump", "{JUMP}"),
            _music_sign_param_row("song", "{SONG}"),
            _music_sign_param_row("singer", "{SINGER}"),
            _music_sign_param_row("cover", "{COVER}"),
            _music_sign_param_row("format", "qq"),
        ],
        template=_music_sign_param_row(),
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


def migrate_legacy_music_sign_params(config: StringConfig) -> bool:
    """将旧版 music_sign_custom_params 合并到 music_sign_params 并清理旧键。"""
    if "music_sign_custom_params" not in config.config:
        return False
    legacy_cfg = config.config.pop("music_sign_custom_params")
    target_cfg = config.config["music_sign_params"] if "music_sign_params" in config.config else None
    if isinstance(legacy_cfg, GsRepeatGroupConfig) and isinstance(target_cfg, GsRepeatGroupConfig):
        merged = _extract_music_sign_params(target_cfg)
        merged.update(_extract_music_sign_params(legacy_cfg))
        target_cfg.data = [_music_sign_param_row(key, value) for key, value in merged.items()]
    config.sort_config()
    return True


parser_config: Final = StringConfig(PLUGIN_NAME, CONFIG_PATH, CONFIG_DEFAULT)
migrate_legacy_music_sign_params(parser_config)


def max_file_size_bytes() -> int:
    """返回单文件下载上限，单位字节。"""
    megabytes = max(1, int(parser_config.get_config("max_file_size_mb").data))
    return megabytes * 1024 * 1024


def validate_proxy_url(value: str) -> tuple[str | None, str | None]:
    """校验 HTTP(S) 代理地址，返回 (规范化地址或 None, 错误文案或 None)。"""
    raw = value.strip()
    if not raw:
        return None, None
    parsed = urlparse(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None, "代理地址必须是 http:// 或 https:// 地址"
    try:
        port = parsed.port
    except ValueError:
        return None, "代理端口无效"
    if port is not None and not 1 <= port <= 65535:
        return None, "代理端口无效"
    return raw, None


def proxy_url() -> str | None:
    """返回校验后的全局 HTTP(S) 代理地址，空值或非法值视为直连。"""
    raw = str(parser_config.get_config("proxy_url").data)
    valid, _error = validate_proxy_url(raw)
    return valid


def music_sign_api_url() -> str:
    """返回去除首尾空白的音乐签名 API 地址。"""
    cfg = parser_config.get_config("music_sign_api_url")
    if not isinstance(cfg, GsStrConfig):
        return ""
    return cfg.data.strip()


def music_sign_params() -> dict[str, str]:
    """返回音乐签名 API 的查询参数模板映射，自动忽略空参数名。"""
    cfg = parser_config.get_config("music_sign_params")
    if not isinstance(cfg, GsRepeatGroupConfig):
        return {}
    return _extract_music_sign_params(cfg)
