"""Prepare the default skin's view model for Jinja templates."""

from __future__ import annotations

from collections.abc import Mapping

from ...models import PreviewCard
from .pipeline import prepare_template_card
from ...registry import DEFAULT_METRIC_COLOR


async def prepare_context(
    card: PreviewCard,
    *,
    proxy: str | None = None,
    metric_color: str | None = None,
) -> Mapping[str, object]:
    """Build template data without producing HTML in Python."""
    template_card = await prepare_template_card(
        card,
        dark=card.is_video,
        proxy=proxy,
        metric_color=metric_color or DEFAULT_METRIC_COLOR,
    )
    return {"card": template_card}
