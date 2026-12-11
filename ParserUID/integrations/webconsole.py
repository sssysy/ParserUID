"""ParserUID Web 控制台页面注册与 API 路由。"""

from __future__ import annotations

from typing import Final, TypedDict

from pydantic import BaseModel

from gsuid_core.pool import to_thread
from gsuid_core.logger import logger
from gsuid_core.webconsole.plugin_page import (
    ApiOk,
    ApiFail,
    PluginAPI,
    api_ok,
    api_fail,
    register_plugin_page,
)

from .ai_runtime import refresh_ai_tools
from ..core.paths import WEB_DIR
from ..core.config import (
    proxy_url,
    parser_config,
    validate_proxy_url,
)
from ..core.runtime import reload_runtime
from ..core.registry import scan_parser_manifests
from ..parsers.config import (
    ParserFieldValue,
    ParserItemConfig,
    normalize_user_ids,
    normalize_group_ids,
    load_parser_user_config,
    save_parser_user_config,
)
from ..render.registry import (
    SkinSource,
    SkinPackage,
    SkinScanReport,
    scan_skin_packs,
    scan_skin_packs_report,
)
from ..render.settings import save_skin_pack, default_skin_pack

register_plugin_page(
    title="解析器设置",
    page_id="settings",
    static_dir=WEB_DIR,
    description="管理各平台解析器开关、配置与皮肤包",
    title_i18n={
        "zh-CN": "解析器设置",
        "en-US": "Parser Settings",
        "ja-JP": "パーサー設定",
    },
    description_i18n={
        "zh-CN": "管理各平台解析器开关、配置与皮肤包",
        "en-US": "Manage platform parsers, settings and skins",
        "ja-JP": "各プラットフォームのパーサー、設定、スキンを管理します",
    },
)

api: Final = PluginAPI()


class ParserFieldView(TypedDict):
    key: str
    type: str
    label: str
    hint: str | None
    options: list[str]
    secret: bool
    builtin: bool
    default: ParserFieldValue
    configured: bool | None


class ParserItemView(TypedDict):
    name: str
    display_name: str
    enabled: bool
    whitelist_enabled: bool
    whitelist: list[str]
    blacklist: list[str]
    private_whitelist_enabled: bool
    private_whitelist: list[str]
    private_blacklist: list[str]
    fields: list[ParserFieldView]
    values: dict[str, ParserFieldValue]


class ParsersListResponse(TypedDict):
    parsers: list[ParserItemView]


class SkinItemView(TypedDict):
    name: str
    display_name: str
    version: str
    source: SkinSource
    broken: bool


class SkinsListResponse(TypedDict):
    current: str
    skins: list[SkinItemView]
    editable: bool
    message: str


class ParserUpdatePayload(BaseModel):
    name: str
    enabled: bool
    values: dict[str, ParserFieldValue]


class SaveParsersRequest(BaseModel):
    parsers: list[ParserUpdatePayload]


class AccessListUpdatePayload(BaseModel):
    name: str
    whitelist_enabled: bool
    whitelist: list[str]
    blacklist: list[str]
    private_whitelist_enabled: bool
    private_whitelist: list[str]
    private_blacklist: list[str]


class SaveAccessListsRequest(BaseModel):
    parsers: list[AccessListUpdatePayload]


class SaveSkinRequest(BaseModel):
    name: str
    confirmed: bool = False


class SaveProxyRequest(BaseModel):
    value: str


async def _reload_runtime_safely() -> None:
    await reload_runtime()
    await refresh_ai_tools()


@to_thread
def _load_parser_views() -> list[ParserItemView]:
    manifests = scan_parser_manifests()
    result: list[ParserItemView] = []
    for manifest in manifests.values():
        user_config = load_parser_user_config(manifest)
        fields_view: list[ParserFieldView] = []
        public_values: dict[str, ParserFieldValue] = {}

        for key, field_def in manifest.fields.items():
            saved_val = user_config.values[key] if key in user_config.values else field_def.default
            public_values[key] = saved_val
            is_configured: bool | None = bool(saved_val) if field_def.secret else None
            fields_view.append(
                {
                    "key": key,
                    "type": field_def.type,
                    "label": field_def.label,
                    "hint": field_def.hint,
                    "options": list(field_def.options),
                    "secret": field_def.secret,
                    "builtin": field_def.builtin,
                    "default": field_def.default,
                    "configured": is_configured,
                }
            )

        result.append(
            {
                "name": manifest.name,
                "display_name": manifest.display_name,
                "enabled": user_config.enabled,
                "whitelist_enabled": user_config.whitelist_enabled,
                "whitelist": user_config.whitelist,
                "blacklist": user_config.blacklist,
                "private_whitelist_enabled": user_config.private_whitelist_enabled,
                "private_whitelist": user_config.private_whitelist,
                "private_blacklist": user_config.private_blacklist,
                "fields": fields_view,
                "values": public_values,
            }
        )
    return result


@to_thread
def _persist_parsers(items: list[ParserUpdatePayload]) -> str | None:
    manifests = scan_parser_manifests()
    for item in items:
        if item.name not in manifests:
            return item.name
        manifest = manifests[item.name]

        cleaned_values: dict[str, ParserFieldValue] = {}
        for f_name, f_def in manifest.fields.items():
            cleaned_values[f_name] = item.values[f_name] if f_name in item.values else f_def.default

        existing = load_parser_user_config(manifest)
        item_config = ParserItemConfig(
            name=item.name,
            enabled=item.enabled,
            values=cleaned_values,
            whitelist_enabled=existing.whitelist_enabled,
            whitelist=existing.whitelist,
            blacklist=existing.blacklist,
            private_whitelist_enabled=existing.private_whitelist_enabled,
            private_whitelist=existing.private_whitelist,
            private_blacklist=existing.private_blacklist,
        )
        save_parser_user_config(item_config)
    return None


@to_thread
def _persist_access_lists(items: list[AccessListUpdatePayload]) -> str | None:
    manifests = scan_parser_manifests()
    for item in items:
        if item.name not in manifests:
            return item.name
        manifest = manifests[item.name]
        existing = load_parser_user_config(manifest)
        updated = ParserItemConfig(
            name=item.name,
            enabled=existing.enabled,
            values=existing.values,
            whitelist_enabled=item.whitelist_enabled,
            whitelist=normalize_group_ids(item.whitelist),
            blacklist=normalize_group_ids(item.blacklist),
            private_whitelist_enabled=item.private_whitelist_enabled,
            private_whitelist=normalize_user_ids(item.private_whitelist),
            private_blacklist=normalize_user_ids(item.private_blacklist),
        )
        save_parser_user_config(updated)
    return None


@to_thread
def _load_skin_packages() -> dict[str, SkinPackage]:
    return scan_skin_packs()


@to_thread
def _load_skin_scan_report() -> SkinScanReport:
    return scan_skin_packs_report()


@to_thread
def _save_proxy_config(value: str) -> bool:
    return parser_config.set_config("proxy_url", value)


@api.get("/parser-settings/parsers")
async def list_parsers() -> ApiOk:
    """返回所有解析器的元信息、字段定义与当前配置。"""
    result = await _load_parser_views()
    response_data: ParsersListResponse = {"parsers": result}
    return api_ok(response_data)


@api.post("/parser-settings/parsers")
async def save_parsers(req: SaveParsersRequest) -> ApiOk | ApiFail:
    """批量保存解析器设置。"""
    missing = await _persist_parsers(req.parsers)
    if missing is not None:
        return api_fail(f"未找到解析器: {missing}", status=404)

    await _reload_runtime_safely()
    return api_ok({"saved": True, "count": len(req.parsers)})


@api.post("/parser-settings/access-lists")
async def save_access_lists(req: SaveAccessListsRequest) -> ApiOk | ApiFail:
    """保存每个解析器的群聊与私聊名单并刷新运行时快照。"""
    missing = await _persist_access_lists(req.parsers)
    if missing is not None:
        return api_fail(f"未找到解析器: {missing}", status=404)

    await _reload_runtime_safely()
    return api_ok({"saved": True, "count": len(req.parsers)})


@api.post("/parser-settings/parser/{name}")
async def save_single_parser(name: str, payload: ParserUpdatePayload) -> ApiOk | ApiFail:
    """保存单个解析器设置。"""
    if payload.name != name:
        return api_fail("解析器名称不一致", status=400)
    req = SaveParsersRequest(parsers=[payload])
    return await save_parsers(req)


@api.get("/parser-settings/skins")
async def list_skins() -> ApiOk:
    """返回可用与已损坏皮肤包及当前配置。"""
    report = await _load_skin_scan_report()
    skins: list[SkinItemView] = [
        {
            "name": package.name,
            "display_name": package.manifest.display_name,
            "version": package.manifest.version,
            "source": package.source,
            "broken": False,
        }
        for package in report.packages.values()
    ]
    skins.extend(
        {
            "name": item.name,
            "display_name": item.name,
            "version": "",
            "source": item.source,
            "broken": True,
        }
        for item in report.broken
    )

    current_skin = default_skin_pack()
    current_available = current_skin in report.packages
    message = f"当前使用的卡片皮肤为 {current_skin}。"
    if not current_available:
        message = f"当前皮肤 {current_skin} 不可用，请重新选择。"
    response_data: SkinsListResponse = {
        "current": current_skin,
        "skins": skins,
        "editable": True,
        "message": message,
    }
    return api_ok(response_data)


@api.get("/parser-settings/proxy")
async def get_proxy() -> ApiOk:
    """返回全局代理状态，不回显可能包含凭据的原始地址。"""
    configured = proxy_url() is not None
    return api_ok(
        {
            "configured": configured,
            "message": "已配置代理；留空保存会改为直连。" if configured else "当前直连，未配置代理。",
        }
    )


@api.post("/parser-settings/proxy")
async def save_proxy(req: SaveProxyRequest) -> ApiOk | ApiFail:
    """保存全局代理地址；地址规则与运行时选择使用同一语义。"""
    value, error = validate_proxy_url(req.value)
    if error is not None:
        return api_fail(error, status=400)
    updated = await _save_proxy_config(value or "")
    if not updated:
        return api_fail("代理设置保存失败", status=500)
    return api_ok({"configured": value is not None})


@api.post("/parser-settings/skin")
async def save_skin(req: SaveSkinRequest) -> ApiOk | ApiFail:
    """保存并切换皮肤包。"""
    packages = await _load_skin_packages()
    if req.name not in packages:
        return api_fail(f"不支持的皮肤：{req.name}", status=400)
    package = packages[req.name]
    if package.source == "thirdparty" and not req.confirmed:
        return api_fail("启用第三方皮肤需要确认", status=400)

    try:
        await save_skin_pack(package.name)
    except OSError as exc:
        logger.warning(f"[Parser·Web] 皮肤设置保存失败 | error_type={type(exc).__name__}")
        return api_fail("皮肤设置保存失败", status=500)

    return api_ok({"current": package.name, "source": package.source})
