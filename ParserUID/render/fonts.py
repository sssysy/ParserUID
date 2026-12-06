"""图片渲染字体的系统查找与注册。"""

from __future__ import annotations

import os
import sys
import functools
from typing import TypeAlias, TypedDict
from pathlib import Path
from collections.abc import Sequence

from PIL import ImageFont

from gsuid_core.pool import to_thread
from gsuid_core.logger import logger

FontFace: TypeAlias = tuple[Path, int, str, str]


class RenderFonts(TypedDict):
    """一次字体解析的结果：已注册数据与未找到的家族名。"""

    fonts: list[tuple[str, bytes]]
    missing: tuple[str, ...]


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


def _font_files() -> list[Path]:
    suffixes = frozenset({".ttf", ".otf", ".ttc", ".otc"})
    files: list[Path] = []
    seen: set[Path] = set()
    for directory in _system_font_dirs():
        if not directory.is_dir():
            continue
        for path in directory.rglob("*"):
            if path.suffix.lower() not in suffixes or not path.is_file():
                continue
            resolved = path.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            files.append(resolved)
    return sorted(files, key=lambda item: str(item).casefold())


def _face_names(path: Path, index: int) -> tuple[str, str] | None:
    try:
        font = ImageFont.truetype(str(path), size=12, index=index)
    except (OSError, ValueError):
        return None
    family, style = font.getname()
    if not isinstance(family, str) or not family.strip():
        return None
    normalized_style = style.strip() if isinstance(style, str) else ""
    return family.strip(), normalized_style


def _faces_in_file(path: Path) -> list[FontFace]:
    faces: list[FontFace] = []
    for index in range(64):
        names = _face_names(path, index)
        if names is None:
            break
        family, style = names
        faces.append((path, index, family, style))
    return faces


@functools.cache
def _font_index() -> dict[str, tuple[FontFace, ...]]:
    index: dict[str, list[FontFace]] = {}
    for path in _font_files():
        for face in _faces_in_file(path):
            family = face[2]
            index.setdefault(family.casefold(), []).append(face)
    return {key: tuple(value) for key, value in index.items()}


def _select_face(faces: Sequence[FontFace]) -> FontFace:
    for face in faces:
        if face[3].casefold() in {"regular", "book", "normal", ""}:
            return face
    return faces[0]


def _resolve_regular(families: Sequence[str]) -> RenderFonts:
    index = _font_index()
    resolved: list[tuple[str, bytes]] = []
    missing: list[str] = []
    for family in families:
        key = family.strip().casefold()
        if key not in index:
            missing.append(family)
            continue
        path, _index, canonical_name, style = _select_face(index[key])
        try:
            data = path.read_bytes()
        except OSError:
            logger.warning(f"[Parser·渲染] 系统字体读取失败 | family={canonical_name} | style={style}")
            missing.append(family)
            continue
        resolved.append((canonical_name, data))
    return {"fonts": resolved, "missing": tuple(missing)}


def load_render_fonts(families: Sequence[str]) -> RenderFonts:
    """按配置顺序解析系统字体，缺失家族名单独返回。"""
    if not families:
        return {"fonts": [], "missing": ()}
    return _resolve_regular(families)


@to_thread
def _load_render_fonts_in_thread(families: Sequence[str]) -> RenderFonts:
    return load_render_fonts(families)


async def prepare_render_fonts(families: Sequence[str]) -> RenderFonts:
    """在线程中建立系统字体索引，避免启动钩子阻塞事件循环。"""
    if not families:
        return {"fonts": [], "missing": ()}
    return await _load_render_fonts_in_thread(families)
