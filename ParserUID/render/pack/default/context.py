"""默认皮肤的 Jinja 模板上下文入口。"""

from __future__ import annotations

from collections.abc import Mapping

from ...models import PreviewCard
from .pipeline import prepare_template_card
from ...registry import DEFAULT_METRIC_COLOR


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
    return {"card": template_card}
