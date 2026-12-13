"""图片渲染字体的扫描、校验与框架注册。"""

from __future__ import annotations

import os
import re
import sys
from typing import Literal
from pathlib import Path
from dataclasses import dataclass
from collections.abc import Callable, Sequence

from PIL import ImageFont

from gsuid_core.pool import to_thread
from gsuid_core.logger import logger

from ..core.paths import PLUGIN_NAME, THIRDPARTY_FONTS_DIR

type FontStyle = Literal["normal", "italic", "oblique"]
type FontSource = Literal["addon", "system"]
type _RegisterHtmlFont = Callable[..., bool]
type _UnregisterHtmlFonts = Callable[[str], int]

_DISALLOWED_FONT_NAMES: frozenset[str] = frozenset(
    {
        "misans",
        "mono",
        "twemoji mozilla",
        "sans-serif",
        "serif",
        "monospace",
    }
)


@dataclass(frozen=True, slots=True)
class FontFaceSpec:
    """单个字体文件的解析元数据。"""

    path: Path
    family: str
    weight: float | None
    style: FontStyle | None
    is_variable: bool
    source: FontSource


@dataclass(frozen=True, slots=True)
class FontRegistrationReport:
    """一次字体注册流程的结果汇总。"""

    registered_families: tuple[str, ...]
    missing: tuple[str, ...]
    skipped_reserved: tuple[str, ...]
    failed: tuple[str, ...]
    unsupported_core: bool = False


@dataclass(frozen=True, slots=True)
class _FontIndex:
    by_family: dict[str, tuple[FontFaceSpec, ...]]
    by_addon_filename: dict[str, tuple[FontFaceSpec, ...]]


def is_disallowed_font_name(name: str) -> bool:
    """检查字体名是否命中框架保留名或 CSS 通用族名。"""
    return name.strip().casefold() in _DISALLOWED_FONT_NAMES


def prefixed_font_name(family: str) -> str:
    """为插件自定义字体名统一添加插件前缀，避免跨插件冲突。"""
    cleaned = family.strip()
    prefix = f"{PLUGIN_NAME}-"
    if cleaned.casefold().startswith(prefix.casefold()):
        return cleaned
    return f"{prefix}{cleaned}"


def _system_font_dirs() -> tuple[Path, ...]:
    home = Path.home()
    if sys.platform == "win32":
        local_raw = os.environ["LOCALAPPDATA"] if "LOCALAPPDATA" in os.environ else str(home / "AppData" / "Local")
        windir_raw = os.environ["WINDIR"] if "WINDIR" in os.environ else r"C:\Windows"
        return (
            Path(windir_raw) / "Fonts",
            Path(local_raw) / "Microsoft" / "Windows" / "Fonts",
        )
    if sys.platform == "darwin":
        return (
            Path("/System/Library/Fonts"),
            Path("/Library/Fonts"),
            home / "Library" / "Fonts",
        )
    return (
        Path("/usr/share/fonts"),
        Path("/usr/local/share/fonts"),
        home / ".fonts",
        home / ".local" / "share" / "fonts",
    )


def _iter_safe_font_files(directory: Path, suffixes: frozenset[str], *, restrict_root: bool) -> list[Path]:
    if not directory.is_dir():
        return []
    root = directory.resolve()
    files: list[Path] = []
    seen: set[Path] = set()
    for path in directory.rglob("*"):
        if path.suffix.lower() not in suffixes or not path.is_file():
            continue
        resolved = path.resolve()
        if restrict_root and not resolved.is_relative_to(root):
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        files.append(resolved)
    return sorted(files, key=lambda item: str(item).casefold())


def _is_variable_weight_font(font: ImageFont.FreeTypeFont) -> bool:
    try:
        axes = font.get_variation_axes()
    except OSError:
        return False
    for axis in axes:
        raw_name = axis["name"] if "name" in axis else b""
        axis_name = raw_name.decode("utf-8", errors="ignore") if isinstance(raw_name, bytes) else str(raw_name)
        if axis_name.strip().casefold() in {"weight", "wght"}:
            return True
    return False


def _parse_weight_and_style(style_name: str) -> tuple[float, FontStyle]:
    lowered = style_name.strip().casefold()
    tokens = re.findall(r"[a-z0-9]+", lowered)
    compact = "".join(tokens)

    style: FontStyle = "normal"
    if "oblique" in compact:
        style = "oblique"
    elif "italic" in compact or "ital" in tokens or "it" in tokens:
        style = "italic"

    weight = 400.0
    if "extralight" in compact or "ultralight" in compact:
        weight = 200.0
    elif "extrabold" in compact or "ultrabold" in compact:
        weight = 800.0
    elif "semibold" in compact or "demibold" in compact or "demi" in tokens:
        weight = 600.0
    elif "thin" in compact or "hairline" in compact:
        weight = 100.0
    elif "light" in compact:
        weight = 300.0
    elif "medium" in compact:
        weight = 500.0
    elif "black" in compact or "heavy" in compact:
        weight = 900.0
    elif "bold" in compact:
        weight = 700.0

    return weight, style


def _inspect_font_file(path: Path, source: FontSource) -> list[FontFaceSpec]:
    faces: list[FontFaceSpec] = []
    for index in range(64):
        try:
            font = ImageFont.truetype(str(path), size=12, index=index)
        except (OSError, ValueError):
            break
        raw_family, raw_style = font.getname()
        if not isinstance(raw_family, str) or not raw_family.strip():
            continue
        family = raw_family.strip()
        style_text = raw_style.strip() if isinstance(raw_style, str) else ""
        is_variable = _is_variable_weight_font(font)
        parsed_weight, parsed_style = _parse_weight_and_style(style_text)
        # 可变字体不传 weight，避免把整张 VF 钉死在单一档导致 CSS font-weight 失效。
        weight: float | None = None if is_variable else parsed_weight
        style: FontStyle | None = None if (is_variable and parsed_style == "normal") else parsed_style
        faces.append(
            FontFaceSpec(
                path=path,
                family=family,
                weight=weight,
                style=style,
                is_variable=is_variable,
                source=source,
            )
        )
    if faces:
        return faces
    if source == "addon":
        # 兜底 PIL 无法读取的字体（如无 brotli 支持时的 woff2），交由框架校验。
        return [
            FontFaceSpec(
                path=path,
                family=path.stem,
                weight=None,
                style=None,
                is_variable=False,
                source="addon",
            )
        ]
    return []


def _build_font_index(*, addons_dir: Path, include_system: bool) -> _FontIndex:
    by_family: dict[str, list[FontFaceSpec]] = {}
    by_addon_filename: dict[str, list[FontFaceSpec]] = {}

    addon_files = _iter_safe_font_files(
        addons_dir,
        frozenset({".ttf", ".otf", ".ttc", ".woff", ".woff2"}),
        restrict_root=True,
    )
    for path in addon_files:
        faces = _inspect_font_file(path, "addon")
        if not faces:
            continue
        by_addon_filename[path.name.casefold()] = faces
        for face in faces:
            by_family.setdefault(face.family.casefold(), []).append(face)

    if include_system:
        system_suffixes = frozenset({".ttf", ".otf", ".ttc", ".otc"})
        seen_paths: set[Path] = set()
        for directory in _system_font_dirs():
            for path in _iter_safe_font_files(directory, system_suffixes, restrict_root=False):
                if path in seen_paths:
                    continue
                seen_paths.add(path)
                for face in _inspect_font_file(path, "system"):
                    by_family.setdefault(face.family.casefold(), []).append(face)

    return _FontIndex(
        by_family={key: tuple(value) for key, value in by_family.items()},
        by_addon_filename={key: tuple(value) for key, value in by_addon_filename.items()},
    )


def _select_faces_for_family(faces: Sequence[FontFaceSpec]) -> list[FontFaceSpec]:
    addon_faces = [face for face in faces if face.source == "addon"]
    scoped = addon_faces if addon_faces else list(faces)

    variable_faces = [face for face in scoped if face.is_variable]
    if variable_faces:
        selected_var: list[FontFaceSpec] = []
        seen_styles: set[FontStyle | None] = set()
        for face in variable_faces:
            if face.style in seen_styles:
                continue
            seen_styles.add(face.style)
            selected_var.append(face)
        return selected_var

    selected_static: list[FontFaceSpec] = []
    seen_keys: set[tuple[float | None, FontStyle | None]] = set()
    for face in scoped:
        key = (face.weight, face.style)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        selected_static.append(face)
    return selected_static


def _resolve_html_font_api() -> tuple[_RegisterHtmlFont, _UnregisterHtmlFonts] | None:
    try:
        from gsuid_core.utils.html_render import register_html_font, unregister_html_fonts
    except ImportError:
        return None
    return register_html_font, unregister_html_fonts


def register_render_fonts_sync(
    families: Sequence[str],
    *,
    addons_dir: Path | None = None,
    include_system: bool = True,
) -> FontRegistrationReport:
    """按配置顺序向 GsCore 共享渲染器注册自定义字体。"""
    api = _resolve_html_font_api()
    if api is None:
        return FontRegistrationReport(
            registered_families=(),
            missing=(),
            skipped_reserved=(),
            failed=(),
            unsupported_core=True,
        )

    register_html_font, unregister_html_fonts = api
    unregister_html_fonts(PLUGIN_NAME)

    deduped: list[str] = []
    seen_raw: set[str] = set()
    for raw in families:
        cleaned = raw.strip()
        if not cleaned:
            continue
        lowered = cleaned.casefold()
        if lowered in seen_raw:
            continue
        seen_raw.add(lowered)
        deduped.append(cleaned)

    if not deduped:
        return FontRegistrationReport(
            registered_families=(),
            missing=(),
            skipped_reserved=(),
            failed=(),
        )

    skipped_reserved: list[str] = []
    pending: list[str] = []
    for entry in deduped:
        if is_disallowed_font_name(entry):
            skipped_reserved.append(entry)
        else:
            pending.append(entry)

    if not pending:
        return FontRegistrationReport(
            registered_families=(),
            missing=(),
            skipped_reserved=tuple(skipped_reserved),
            failed=(),
        )

    index = _build_font_index(
        addons_dir=addons_dir if addons_dir is not None else THIRDPARTY_FONTS_DIR,
        include_system=include_system,
    )

    registered_families: list[str] = []
    seen_registered: set[str] = set()
    missing: list[str] = []
    failed: list[str] = []

    for entry in pending:
        key = entry.casefold()
        if key in index.by_addon_filename:
            filename_faces = index.by_addon_filename[key]
            primary_family = filename_faces[0].family.casefold()
            candidates = tuple(face for face in filename_faces if face.family.casefold() == primary_family)
        elif key in index.by_family:
            candidates = index.by_family[key]
        else:
            missing.append(entry)
            continue

        selected = _select_faces_for_family(candidates)
        canonical_family = selected[0].family
        if is_disallowed_font_name(canonical_family):
            skipped_reserved.append(entry)
            continue

        target_name = prefixed_font_name(canonical_family)
        if target_name.casefold() in seen_registered:
            continue

        registered_any = False
        for face in selected:
            try:
                ok = register_html_font(
                    face.path,
                    name=target_name,
                    weight=face.weight,
                    style=face.style,
                    plugin=PLUGIN_NAME,
                )
            except (FileNotFoundError, OSError, ValueError) as exc:
                logger.warning(
                    f"[Parser·渲染] 自定义字体注册异常 | family={canonical_family} "
                    f"| file={face.path.name} | error_type={type(exc).__name__}"
                )
                continue
            if ok:
                registered_any = True
            else:
                logger.warning(
                    f"[Parser·渲染] 自定义字体注册被拒绝 | family={canonical_family} | file={face.path.name}"
                )

        if registered_any:
            seen_registered.add(target_name.casefold())
            registered_families.append(target_name)
        else:
            failed.append(entry)

    return FontRegistrationReport(
        registered_families=tuple(registered_families),
        missing=tuple(missing),
        skipped_reserved=tuple(skipped_reserved),
        failed=tuple(failed),
    )


@to_thread
def _register_render_fonts_in_thread(
    families: Sequence[str],
    addons_dir: Path | None,
    include_system: bool,
) -> FontRegistrationReport:
    return register_render_fonts_sync(
        families,
        addons_dir=addons_dir,
        include_system=include_system,
    )


async def register_render_fonts(
    families: Sequence[str],
    *,
    addons_dir: Path | None = None,
    include_system: bool = True,
) -> FontRegistrationReport:
    """在工作线程中扫描并向框架注册自定义字体，避免阻塞事件循环。"""
    return await _register_render_fonts_in_thread(families, addons_dir, include_system)
