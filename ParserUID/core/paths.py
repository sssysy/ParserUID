"""ParserUID 插件静态目录与运行期数据路径集中定义。"""

from __future__ import annotations

from typing import Final
from pathlib import Path

from gsuid_core.data_store import get_res_path

PLUGIN_NAME: Final = "ParserUID"

PACKAGE_DIR: Final = Path(__file__).resolve().parent.parent
PLUGIN_ROOT: Final = PACKAGE_DIR.parent
ICON_PATH: Final = PLUGIN_ROOT / "ICON.png"
WEB_DIR: Final = PACKAGE_DIR / "web"
BUILTIN_PARSERS_DIR: Final = PACKAGE_DIR / "parsers"
BUILTIN_SKINS_DIR: Final = PACKAGE_DIR / "render" / "pack"

DATA_DIR: Final = get_res_path(PLUGIN_NAME)
CONFIG_PATH: Final = DATA_DIR / "config.json"
RENDER_SETTINGS_PATH: Final = DATA_DIR / "render_settings.json"
PARSER_CONFIG_DIR: Final = DATA_DIR / "parser_config"
COOKIES_DIR: Final = DATA_DIR / "cookies"
ADDONS_DIR: Final = DATA_DIR / "addons"
THIRDPARTY_PARSERS_DIR: Final = ADDONS_DIR / "parsers"
THIRDPARTY_SKINS_DIR: Final = ADDONS_DIR / "skins"
THIRDPARTY_FONTS_DIR: Final = ADDONS_DIR / "fonts"
DOWNLOAD_CACHE_DIR: Final = DATA_DIR / "cache"
DOWNLOAD_TEMP_DIR: Final = DATA_DIR / "temp"
RENDER_CACHE_DIR: Final = DATA_DIR / "render_cache"
HELP_ICON_CACHE_DIR: Final = DATA_DIR / "icon_path"
