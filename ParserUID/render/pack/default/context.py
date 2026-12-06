"""默认皮肤的 Jinja 模板上下文入口。"""

from __future__ import annotations

from pathlib import Path
from collections.abc import Mapping

import aiofiles

from ...models import PreviewCard
from .pipeline import prepare_template_card
from ...helpers import data_uri_svg
from ...registry import DEFAULT_METRIC_COLOR

_quote_icon_cache: dict[str, str] = {}


async def _quote_icon_uri(name: str) -> str:
    if name in _quote_icon_cache:
        return _quote_icon_cache[name]
    path = Path(__file__).with_name("icons") / f"{name}.svg"
    async with aiofiles.open(path, encoding="utf-8") as file:
        uri = data_uri_svg(await file.read())
    _quote_icon_cache[name] = uri
    return uri


async def prepare_context(
    card: PreviewCard,
    *,
    metric_color: str | None = None,
) -> Mapping[str, object]:
    """基于已预取的本地素材构建默认皮肤视图数据。"""
    template_card = await prepare_template_card(
        card,
        dark=card.is_video,
        metric_color=metric_color or DEFAULT_METRIC_COLOR,
    )
    return {
        "card": template_card,
        "quote_note_icon_uri": await _quote_icon_uri("note"),
        "quote_warning_icon_uri": await _quote_icon_uri("warning"),
    }
