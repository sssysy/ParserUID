"""图片转 PDF 文档合成工具。"""

from __future__ import annotations

from pathlib import Path
from collections.abc import Iterable, Iterator

from PIL import Image

from ..core.exceptions import ParseException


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
