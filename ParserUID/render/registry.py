"""皮肤包与解析器随包模板的目录扫描、Manifest 校验与运行时定位。"""

from __future__ import annotations

import re
from typing import Final, Literal, TypeAlias
from pathlib import Path
from dataclasses import field, dataclass
from collections.abc import Mapping

import msgspec

from gsuid_core.logger import logger

from .models import RgbColor, RenderTheme, RenderProfile
from ..core.paths import (
    BUILTIN_SKINS_DIR,
    BUILTIN_PARSERS_DIR,
    THIRDPARTY_SKINS_DIR,
    THIRDPARTY_PARSERS_DIR,
)

DEFAULT_METRIC_COLOR: Final = "#94a3b8"
_COLOR_RE: Final = re.compile(r"^#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?$|^rgba?\([^()]+\)$")
_HEX_COLOR_RE: Final = re.compile(r"^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")

SkinSource: TypeAlias = Literal["builtin", "thirdparty"]


class _RawRenderProfile(msgspec.Struct, forbid_unknown_fields=False):
    layout_width: int | None = None
    output_width: int | None = None
    theme: str | None = None
    background_color: str | None = None
    cutoff_dot_color: str | None = None
    max_height: int | None = None
    fade_bottom: bool | None = None
    footer: str | None = None


class _RawSkinManifest(msgspec.Struct, forbid_unknown_fields=False):
    name: str = ""
    display_name: str = ""
    version: str = ""
    templates: dict[str, str] = msgspec.field(default_factory=dict)
    metric_colors: dict[str, str] = msgspec.field(default_factory=dict)
    profiles: dict[str, _RawRenderProfile] = msgspec.field(default_factory=dict)


class _RawParserTemplateManifest(msgspec.Struct, forbid_unknown_fields=False):
    templates: dict[str, str] = msgspec.field(default_factory=dict)
    metric_colors: dict[str, str] = msgspec.field(default_factory=dict)
    profiles: dict[str, _RawRenderProfile] = msgspec.field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class SkinManifest:
    """一个皮肤包 manifest 的稳定运行时表示。"""

    name: str
    display_name: str
    templates: Mapping[str, str]
    version: str = ""
    metric_colors: Mapping[str, str] = field(default_factory=dict)
    profiles: Mapping[str, RenderProfile] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class SkinPackage:
    """已完成结构校验的皮肤包。"""

    name: str
    source: SkinSource
    pack_dir: Path
    manifest: SkinManifest


@dataclass(frozen=True, slots=True)
class BrokenSkinPack:
    """扫描发现但未通过校验的损坏皮肤包。"""

    name: str
    source: SkinSource


@dataclass(frozen=True, slots=True)
class SkinScanReport:
    """皮肤目录扫描结果，包含可用皮肤与已损坏皮肤。"""

    packages: dict[str, SkinPackage]
    broken: tuple[BrokenSkinPack, ...]


@dataclass(frozen=True, slots=True)
class ParserTemplateBundle:
    """解析器随包自带模板集合（与皮肤包同构）。"""

    name: str
    templates_dir: Path
    templates: Mapping[str, str]
    metric_colors: Mapping[str, str] = field(default_factory=dict)
    profiles: Mapping[str, RenderProfile] = field(default_factory=dict)


def is_safe_metric_color(value: str) -> bool:
    """只接受有限的 CSS 颜色形式，避免模板注入。"""
    return bool(_COLOR_RE.fullmatch(value.strip()))


def _parse_hex_rgb(value: str, field_name: str) -> RgbColor:
    matched = _HEX_COLOR_RE.fullmatch(value.strip())
    if matched is None:
        raise ValueError(f"RenderProfile 颜色必须是 #RGB 或 #RRGGBB：{field_name}")
    digits = matched.group(1)
    if len(digits) == 3:
        digits = "".join(ch * 2 for ch in digits)
    return (int(digits[0:2], 16), int(digits[2:4], 16), int(digits[4:6], 16))


def _validate_dimension(value: int | None, field_name: str, *, low: int, high: int) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not (low <= value <= high):
        raise ValueError(f"RenderProfile {field_name} 超出允许范围 [{low}, {high}]：{value}")
    return value


def _validate_profiles(raw_profiles: Mapping[str, _RawRenderProfile]) -> dict[str, RenderProfile]:
    profiles: dict[str, RenderProfile] = {}
    for template_name, raw in raw_profiles.items():
        _validate_template_filename(template_name)
        theme: RenderTheme | None = None
        if raw.theme is not None:
            cleaned = raw.theme.strip().lower()
            if cleaned not in {"light", "dark"}:
                raise ValueError(f"RenderProfile theme 无效：{raw.theme}")
            theme = "dark" if cleaned == "dark" else "light"
        bg = _parse_hex_rgb(raw.background_color, "background_color") if raw.background_color is not None else None
        dot = _parse_hex_rgb(raw.cutoff_dot_color, "cutoff_dot_color") if raw.cutoff_dot_color is not None else None
        profiles[template_name] = RenderProfile(
            layout_width=_validate_dimension(raw.layout_width, "layout_width", low=200, high=4096),
            output_width=_validate_dimension(raw.output_width, "output_width", low=200, high=4096),
            theme=theme,
            background_rgb=bg,
            cutoff_dot_rgb=dot,
            max_height=_validate_dimension(raw.max_height, "max_height", low=512, high=16384),
            fade_bottom=raw.fade_bottom,
            footer=raw.footer,
        )
    return profiles


def metric_color_for(manifest: SkinManifest, template_name: str) -> str:
    """按实际渲染模板取指标颜色，缺少时回退到 default。"""
    return metric_color_from_maps(manifest.metric_colors, manifest.templates, template_name)


def metric_color_from_maps(
    metric_colors: Mapping[str, str],
    templates: Mapping[str, str],
    template_name: str,
) -> str:
    """按模板文件名取指标着色，缺失时依次回退 default 与默认灰蓝。"""
    color: str | None = None
    if template_name in metric_colors:
        color = metric_colors[template_name]
    elif "default" in templates:
        default_template = templates["default"]
        if default_template in metric_colors:
            color = metric_colors[default_template]
    return color if color is not None and is_safe_metric_color(color) else DEFAULT_METRIC_COLOR


def get_thirdparty_skins_dir() -> Path:
    """返回第三方皮肤数据根目录并确保其存在。"""
    path = THIRDPARTY_SKINS_DIR
    path.mkdir(parents=True, exist_ok=True)
    return path


def skin_name_is_safe(skin_name: str) -> bool:
    """只允许简单目录名，拒绝路径分隔符和上级目录。"""
    allowed = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-")
    return bool(skin_name) and all(char in allowed for char in skin_name)


def _require_non_empty(value: str, key: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"皮肤 manifest 字段必须是非空字符串：{key}")
    return cleaned


def _validate_template_filename(template_name: str) -> str:
    relative = Path(template_name)
    if (
        not template_name
        or relative.is_absolute()
        or relative.suffix.lower() != ".html"
        or ".." in relative.parts
        or len(relative.parts) != 1
    ):
        raise ValueError(f"模板必须是目录内的 .html 文件名：{template_name}")
    return template_name


def _validate_templates(
    raw_templates: Mapping[str, str],
    *,
    require_default: bool = True,
) -> dict[str, str]:
    templates: dict[str, str] = {}
    for kind, template_name in raw_templates.items():
        cleaned_key = kind.strip()
        if not cleaned_key:
            raise ValueError("模板键名不能为空")
        templates[cleaned_key] = _validate_template_filename(template_name)
    if require_default and "default" not in templates:
        raise ValueError("皮肤 templates 必须包含 default")
    return templates


def _validate_metric_colors(raw_colors: Mapping[str, str]) -> dict[str, str]:
    colors: dict[str, str] = {}
    for template_name, color in raw_colors.items():
        if not template_name.endswith(".html") or not is_safe_metric_color(color):
            raise ValueError(f"皮肤 metric_colors 配置无效：{template_name}")
        colors[template_name] = color.strip()
    return colors


def load_skin_manifest(pack_dir: Path) -> SkinManifest:
    """读取并校验单个皮肤 manifest。"""
    manifest_file = pack_dir / "manifest.json"
    if not manifest_file.is_file():
        raise ValueError(f"皮肤缺少 manifest.json：{pack_dir.name}")
    try:
        raw = msgspec.json.decode(manifest_file.read_bytes(), type=_RawSkinManifest)
    except (msgspec.DecodeError, msgspec.ValidationError) as exc:
        raise ValueError(f"皮肤 manifest 格式无效：{pack_dir.name}") from exc
    templates = _validate_templates(raw.templates, require_default=True)
    return SkinManifest(
        name=_require_non_empty(raw.name, "name"),
        display_name=_require_non_empty(raw.display_name, "display_name"),
        version=_require_non_empty(raw.version, "version"),
        templates=templates,
        metric_colors=_validate_metric_colors(raw.metric_colors),
        profiles=_validate_profiles(raw.profiles),
    )


def _assert_inside_parser_roots(
    templates_dir: Path,
    allowed_roots: tuple[Path, ...] | None = None,
) -> Path:
    resolved_dir = templates_dir.resolve(strict=True)
    if not resolved_dir.is_dir():
        raise ValueError(f"解析器模板目录不存在：{templates_dir.name}")
    roots = (
        tuple(root.resolve() for root in allowed_roots)
        if allowed_roots is not None
        else (BUILTIN_PARSERS_DIR.resolve(), THIRDPARTY_PARSERS_DIR.resolve())
    )
    for root in roots:
        if resolved_dir != root and resolved_dir.is_relative_to(root):
            # 要求至少位于某个解析器子目录内部，而非直接指向 parsers/ 根目录。
            if resolved_dir.parent != root:
                return resolved_dir
    raise ValueError(f"解析器模板目录越界被拒绝：{templates_dir.name}")


def load_parser_template_bundle(
    templates_dir: Path,
    platform_name: str,
    *,
    allowed_roots: tuple[Path, ...] | None = None,
) -> ParserTemplateBundle:
    """校验并加载解析器随包自带的 templates/ 集合。"""
    resolved_dir = _assert_inside_parser_roots(templates_dir, allowed_roots=allowed_roots)
    manifest_file = resolved_dir / "manifest.json"
    metric_colors: dict[str, str] = {}
    profiles: dict[str, RenderProfile] = {}

    if manifest_file.is_file():
        try:
            raw = msgspec.json.decode(manifest_file.read_bytes(), type=_RawParserTemplateManifest)
        except (msgspec.DecodeError, msgspec.ValidationError) as exc:
            raise ValueError(f"解析器模板 manifest 格式无效：{platform_name}") from exc
        templates = _validate_templates(raw.templates, require_default=False)
        metric_colors = _validate_metric_colors(raw.metric_colors)
        profiles = _validate_profiles(raw.profiles)
    else:
        templates = {}
        for html_file in sorted(resolved_dir.iterdir()):
            if html_file.is_file() and html_file.suffix.lower() == ".html" and not html_file.name.startswith("_"):
                templates[html_file.stem] = html_file.name

    if not templates:
        raise ValueError(f"解析器模板目录缺少可用模板：{platform_name}")

    for template_name in templates.values():
        resolved_file = (resolved_dir / template_name).resolve(strict=True)
        if resolved_file.parent != resolved_dir or not resolved_file.is_file():
            raise ValueError(f"解析器模板文件不存在或越界：{template_name}")

    return ParserTemplateBundle(
        name=platform_name,
        templates_dir=resolved_dir,
        templates=templates,
        metric_colors=metric_colors,
        profiles=profiles,
    )


def _load_skin_package(pack_dir: Path, source: SkinSource) -> SkinPackage | None:
    try:
        manifest = load_skin_manifest(pack_dir)
        if not skin_name_is_safe(manifest.name):
            raise ValueError(f"皮肤名称不合法：{manifest.name}")
        if pack_dir.name != manifest.name:
            raise ValueError(f"皮肤目录名与 manifest.name 不一致：{pack_dir.name} != {manifest.name}")
        for template_name in manifest.templates.values():
            resolved = (pack_dir / template_name).resolve(strict=True)
            if resolved.parent != pack_dir or not resolved.is_file():
                raise ValueError(f"皮肤模板文件不存在：{template_name}")
    except (OSError, ValueError) as exc:
        logger.warning(
            f"[Parser·皮肤] 忽略无效皮肤包 | name={pack_dir.name} | source={source} | error_type={type(exc).__name__}",
        )
        return None
    return SkinPackage(
        name=manifest.name,
        source=source,
        pack_dir=pack_dir,
        manifest=manifest,
    )


def _scan_skin_root(
    root_dir: Path,
    source: SkinSource,
    packages: dict[str, SkinPackage],
    broken: list[BrokenSkinPack],
) -> None:
    if not root_dir.is_dir():
        return
    try:
        resolved_root = root_dir.resolve(strict=True)
    except OSError as exc:
        logger.warning(f"[Parser·皮肤] 皮肤根目录无效 | source={source} | error_type={type(exc).__name__}")
        return
    for child in sorted(root_dir.iterdir()):
        if not child.is_dir() or child.name.startswith((".", "_")):
            continue
        try:
            resolved_child = child.resolve(strict=True)
        except OSError as exc:
            logger.warning(
                f"[Parser·皮肤] 皮肤目录无效 | name={child.name} | source={source} | error_type={type(exc).__name__}",
            )
            broken.append(BrokenSkinPack(name=child.name, source=source))
            continue
        if not resolved_child.is_relative_to(resolved_root):
            logger.warning(f"[Parser·皮肤] 皮肤目录越界被拒绝 | name={child.name} | source={source}")
            broken.append(BrokenSkinPack(name=child.name, source=source))
            continue
        package = _load_skin_package(resolved_child, source)
        if package is None:
            broken.append(BrokenSkinPack(name=child.name, source=source))
            continue
        if package.name in packages:
            existing = packages[package.name]
            logger.warning(
                f"[Parser·皮肤] 同名皮肤被拒绝 | name={package.name} "
                f"| existing={existing.source} | candidate={package.source}",
            )
            continue
        packages[package.name] = package


def scan_skin_packs_report(*, builtin_dir: Path = BUILTIN_SKINS_DIR) -> SkinScanReport:
    """扫描内置和第三方皮肤目录，返回可用皮肤清单与已损坏皮肤列表。"""
    packages: dict[str, SkinPackage] = {}
    broken: list[BrokenSkinPack] = []
    _scan_skin_root(builtin_dir, "builtin", packages, broken)
    _scan_skin_root(get_thirdparty_skins_dir(), "thirdparty", packages, broken)
    return SkinScanReport(packages=packages, broken=tuple(broken))


def scan_skin_packs(*, builtin_dir: Path = BUILTIN_SKINS_DIR) -> dict[str, SkinPackage]:
    """扫描内置和第三方皮肤目录，返回通过校验的候选清单。"""
    return scan_skin_packs_report(builtin_dir=builtin_dir).packages


def resolve_skin_pack(
    skin_name: str,
    *,
    builtin_dir: Path = BUILTIN_SKINS_DIR,
) -> SkinPackage:
    """按名称解析内置或第三方皮肤包。"""
    if not skin_name_is_safe(skin_name):
        raise ValueError(f"不支持的皮肤：{skin_name}")
    packages = scan_skin_packs(builtin_dir=builtin_dir)
    if skin_name not in packages:
        raise ValueError(f"不支持的皮肤：{skin_name}")
    return packages[skin_name]
