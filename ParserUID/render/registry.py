"""皮肤包目录扫描、Manifest 校验与运行时定位。"""

from __future__ import annotations

import re
from typing import Final, Literal, TypeAlias
from pathlib import Path
from dataclasses import field, dataclass
from collections.abc import Mapping

import msgspec

from gsuid_core.logger import logger

from ..core.paths import BUILTIN_SKINS_DIR, THIRDPARTY_SKINS_DIR

DEFAULT_METRIC_COLOR: Final = "#94a3b8"
_COLOR_RE: Final = re.compile(r"^#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?$|^rgba?\([^()]+\)$")

SkinSource: TypeAlias = Literal["builtin", "thirdparty"]


class _RawSkinManifest(msgspec.Struct, forbid_unknown_fields=False):
    name: str = ""
    display_name: str = ""
    version: str = ""
    templates: dict[str, str] = msgspec.field(default_factory=dict)
    metric_colors: dict[str, str] = msgspec.field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class SkinManifest:
    """一个皮肤包 manifest 的稳定运行时表示。"""

    name: str
    display_name: str
    templates: Mapping[str, str]
    version: str = ""
    metric_colors: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class SkinPackage:
    """已完成结构校验的皮肤包。"""

    name: str
    source: SkinSource
    pack_dir: Path
    manifest: SkinManifest


def is_safe_metric_color(value: str) -> bool:
    """只接受有限的 CSS 颜色形式，避免模板注入。"""
    return bool(_COLOR_RE.fullmatch(value.strip()))


def metric_color_for(manifest: SkinManifest, template_name: str) -> str:
    """按实际渲染模板取指标颜色，缺少时回退到 default。"""
    color: str | None = None
    if template_name in manifest.metric_colors:
        color = manifest.metric_colors[template_name]
    else:
        default_template = manifest.templates["default"]
        if default_template in manifest.metric_colors:
            color = manifest.metric_colors[default_template]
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


def _validate_templates(raw_templates: Mapping[str, str]) -> dict[str, str]:
    templates: dict[str, str] = {}
    for kind, template_name in raw_templates.items():
        relative = Path(template_name)
        if (
            not template_name
            or relative.is_absolute()
            or relative.suffix.lower() != ".html"
            or ".." in relative.parts
            or len(relative.parts) != 1
        ):
            raise ValueError(f"皮肤模板必须是目录内的 .html 文件名：{template_name}")
        templates[kind] = template_name
    if "default" not in templates:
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
    templates = _validate_templates(raw.templates)
    return SkinManifest(
        name=_require_non_empty(raw.name, "name"),
        display_name=_require_non_empty(raw.display_name, "display_name"),
        version=_require_non_empty(raw.version, "version"),
        templates=templates,
        metric_colors=_validate_metric_colors(raw.metric_colors),
    )


def _load_skin_package(pack_dir: Path, source: SkinSource) -> SkinPackage | None:
    try:
        manifest = load_skin_manifest(pack_dir)
        if pack_dir.name != manifest.name:
            raise ValueError(f"皮肤目录名与 manifest.name 不一致：{pack_dir.name} != {manifest.name}")
        for template_name in manifest.templates.values():
            if not (pack_dir / template_name).is_file():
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
            continue
        if not resolved_child.is_relative_to(resolved_root):
            logger.warning(f"[Parser·皮肤] 皮肤目录越界被拒绝 | name={child.name} | source={source}")
            continue
        package = _load_skin_package(resolved_child, source)
        if package is None:
            continue
        if package.name in packages:
            existing = packages[package.name]
            logger.warning(
                f"[Parser·皮肤] 同名皮肤被拒绝 | name={package.name} "
                f"| existing={existing.source} | candidate={package.source}",
            )
            continue
        packages[package.name] = package


def scan_skin_packs(*, builtin_dir: Path = BUILTIN_SKINS_DIR) -> dict[str, SkinPackage]:
    """扫描内置和第三方皮肤目录，返回通过校验的候选清单。"""
    packages: dict[str, SkinPackage] = {}
    _scan_skin_root(builtin_dir, "builtin", packages)
    _scan_skin_root(get_thirdparty_skins_dir(), "thirdparty", packages)
    return packages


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
