"""跨平台解析业务通用函数。"""

from __future__ import annotations

from pathlib import Path
from collections.abc import Iterable, Iterator

from PIL import Image

from .exceptions import ParseException
from ..render.models import CardBlock, TextBlock, ImageBlock


def write_pdf_pages(images: Iterable[Image.Image], output_path: Path) -> Path:
    """逐页写入 PDF，并在每页完成后释放图像内存。"""
    page_index = 0
    for image in images:
        try:
            rgb = image if image.mode == "RGB" else image.convert("RGB")
            try:
                rgb.save(
                    output_path,
                    "PDF",
                    save_all=True,
                    append=page_index > 0,
                )
            finally:
                if rgb is not image:
                    rgb.close()
        finally:
            image.close()
        page_index += 1
    if page_index == 0:
        raise ParseException("图片列表为空")
    return output_path


def _iter_image_pages(image_paths: Iterable[Path]) -> Iterator[Image.Image]:
    for image_path in image_paths:
        with Image.open(image_path) as image:
            yield image.convert("RGB")


def images_to_pdf(image_paths: Iterable[Path], output_path: Path) -> Path:
    """把图片文件逐页合成为 PDF。"""
    return write_pdf_pages(_iter_image_pages(image_paths), output_path)


def build_image_blocks(
    urls: list[str],
    *,
    limit: int = 0,
    headers: dict[str, str] | None = None,
) -> tuple[ImageBlock, ...]:
    """把图片地址转为正文图片块，limit 大于 0 时限制卡片图片数量。"""
    blocks: list[ImageBlock] = []
    block_headers = headers or {}
    for url in urls:
        if not url:
            continue
        if 0 < limit <= len(blocks):
            break
        blocks.append(ImageBlock(url=url, headers=block_headers))
    return tuple(blocks)


def build_card_blocks(
    segments: list[tuple[str, str]],
    *,
    limit: int = 0,
) -> tuple[CardBlock, ...]:
    """把有序的 text/image 段合并为卡片正文块，保持原始顺序。"""
    merged: list[tuple[str, str]] = []
    for kind, value in segments:
        if not value:
            continue
        if kind == "text" and merged and merged[-1][0] == "text":
            merged[-1] = ("text", f"{merged[-1][1]}\n\n{value}")
            continue
        merged.append((kind, value))

    blocks: list[CardBlock] = []
    images = 0
    for kind, value in merged:
        if kind == "image":
            if 0 < limit <= images:
                continue
            images += 1
            blocks.append(ImageBlock(url=value))
            continue
        blocks.append(TextBlock(value))
    return tuple(blocks)
