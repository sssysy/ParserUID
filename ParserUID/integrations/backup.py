"""ParserUID 备份建议路径注册。"""

from __future__ import annotations

from ..core.paths import (
    ADDONS_DIR,
    CONFIG_PATH,
    COOKIES_DIR,
    PLUGIN_NAME,
    PARSER_CONFIG_DIR,
    RENDER_SETTINGS_PATH,
)


def register_backup_hints() -> None:
    """向 GsCore 注册备份建议路径；旧版 Core 缺失该接口时跳过。"""
    try:
        from gsuid_core.utils.backup.hints import register_backup_path
    except ImportError:
        return

    register_backup_path(PLUGIN_NAME, COOKIES_DIR, "user_data", "平台登录凭证")
    register_backup_path(PLUGIN_NAME, ADDONS_DIR, "user_data", "第三方解析器、皮肤包与自定义字体")
    register_backup_path(PLUGIN_NAME, PARSER_CONFIG_DIR, "config", "各平台解析器配置文件", default_selected=True)
    register_backup_path(PLUGIN_NAME, CONFIG_PATH, "config", "ParserUID 全局配置", default_selected=True)
    register_backup_path(PLUGIN_NAME, RENDER_SETTINGS_PATH, "config", "Web 控制台已选皮肤设置", default_selected=True)
