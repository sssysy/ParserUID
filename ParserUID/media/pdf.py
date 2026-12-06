"""图片转 PDF 文档合成工具。"""

from __future__ import annotations

import os
import uuid
from pathlib import Path
from collections.abc import Iterable, Iterator, Sequence

from PIL import Image

from ..core.exceptions import ParseException


def write_pdf_pages(images: Iterable[Image.Image], output_path: Path) -> Path:
    """逐页写入临时 PDF 并在全部完成后原子替换目标文件，避免中途失败留下残缺产物。"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = output_path.with_name(f".{output_path.name}.{uuid.uuid4().hex}.tmp")
    page_index = 0
    try:
        for image in images:
            try:
                rgb = image if image.mode == "RGB" else image.convert("RGB")
                try:
                    rgb.save(
                        temp_path,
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
        os.replace(temp_path, output_path)
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise
    return output_path


def _iter_image_pages(image_paths: Iterable[Path]) -> Iterator[Image.Image]:
    for image_path in image_paths:
        with Image.open(image_path) as image:
            yield image.convert("RGB")


def images_to_pdf(image_paths: Iterable[Path], output_path: Path) -> Path:
    """把图片文件逐页合成为 PDF。"""
    return write_pdf_pages(_iter_image_pages(image_paths), output_path)


def format_skipped_pages_notice(failed_pages: Sequence[int]) -> str | None:
    """将 1-based 失败页码格式化为跳过提示文案。"""
    pages = sorted({page for page in failed_pages if page > 0})
    if not pages:
        return None
    joined = ", ".join(str(page) for page in pages)
    return f"第 {joined} 页下载失败，已跳过"
