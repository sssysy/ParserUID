"""X 投票格式化工具。"""

from __future__ import annotations

from .models import XPoll


def poll_text(poll: XPoll) -> str:
    """将投票选项与计票统计格式化为文字。"""
    total = poll.total_votes
    lines = ["【投票】"]
    for choice in poll.choices:
        percentage = choice.votes / total * 100 if total else 0
        lines.append(f"{choice.label}: {choice.votes} 票 ({percentage:.0f}%)")
    if total:
        lines.append(f"共 {total} 票")
    if poll.closed:
        lines.append("已结束")
    elif poll.close_at:
        lines.append(f"截止 {poll.close_at}")
    return "\n".join(lines)
