"""小黑盒帖子评论楼层与楼中楼解码。"""

from __future__ import annotations

from datetime import datetime
from collections.abc import Mapping

from .emoji import XiaoheiheEmojiEntry, build_emote_segments
from .content import clean_text, normalize_media_url
from ...render.models import Comment, CommentReply
from ...core.text_utils import format_num


def comment_limit(value: int) -> int:
    """将评论数量配置限制在安全展示范围内。"""
    return max(0, min(value, 20))


def _to_int(value: object) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return 0


def _format_timestamp(value: object) -> str | None:
    ts = _to_int(value)
    if ts <= 0:
        return None
    try:
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")
    except (OSError, OverflowError, ValueError):
        return None


def _floor_items(floor: object) -> list[dict[str, object]]:
    if not isinstance(floor, dict):
        return []
    raw_items = floor.get("comment")
    if not isinstance(raw_items, list):
        return []
    return [item for item in raw_items if isinstance(item, dict)]


def _user_name(user: object) -> str:
    if not isinstance(user, dict):
        return ""
    raw = user.get("username")
    if not isinstance(raw, str) or not raw.strip():
        raw = user.get("nickname")
    return clean_text(raw) if isinstance(raw, str) else ""


def _user_avatar(user: object) -> str | None:
    if not isinstance(user, dict):
        return None
    raw = user.get("avatar")
    if not isinstance(raw, str):
        return None
    return normalize_media_url(raw) or None


def _item_text(item: dict[str, object]) -> str:
    raw = item.get("text")
    return clean_text(raw) if isinstance(raw, str) else ""


def extract_comment_texts(raw_comments: object, *, limit: int) -> list[str]:
    """收集待展示评论与楼中楼的原始文本，用于按需刷新动态表情映射。"""
    if limit <= 0 or not isinstance(raw_comments, list):
        return []
    texts: list[str] = []
    count = 0
    for floor in raw_comments:
        if count >= limit:
            break
        items = _floor_items(floor)
        if not items:
            continue
        root_text = _item_text(items[0])
        if not root_text:
            continue
        texts.append(root_text)
        count += 1
        for reply in items[1:]:
            reply_text = _item_text(reply)
            if reply_text:
                texts.append(reply_text)
    return texts


def decode_comments(
    raw_comments: object,
    *,
    limit: int,
    emoji_map: Mapping[str, XiaoheiheEmojiEntry],
    media_headers: Mapping[str, str] | None = None,
) -> tuple[Comment, ...]:
    """将小黑盒 `comments` 楼层列表解码为渲染层 Comment 元组。"""
    if limit <= 0 or not isinstance(raw_comments, list):
        return ()
    comments: list[Comment] = []
    for floor in raw_comments:
        if len(comments) >= limit:
            break
        items = _floor_items(floor)
        if not items:
            continue
        root = items[0]
        text = _item_text(root)
        if not text:
            continue
        user = root.get("user")
        location_raw = root.get("ip_location")
        location = clean_text(location_raw) if isinstance(location_raw, str) else ""
        up = _to_int(root.get("up"))
        child_num = _to_int(root.get("child_num"))

        replies: list[CommentReply] = []
        for reply_item in items[1:]:
            reply_text = _item_text(reply_item)
            if not reply_text:
                continue
            reply_user = reply_item.get("user")
            parent_author = _user_name(reply_item.get("replyuser")) or None
            replies.append(
                CommentReply(
                    author_name=_user_name(reply_user) or "小黑盒用户",
                    text=reply_text,
                    avatar_url=_user_avatar(reply_user),
                    parent_author=parent_author,
                    segments=build_emote_segments(reply_text, emoji_map, headers=media_headers),
                )
            )

        comments.append(
            Comment(
                author_name=_user_name(user) or "小黑盒用户",
                text=text,
                avatar_url=_user_avatar(user),
                location=location or None,
                timestamp=_format_timestamp(root.get("create_at")),
                like_count=format_num(up) if up > 0 else None,
                reply_count=format_num(child_num) if child_num > 0 else None,
                replies=tuple(replies),
                segments=build_emote_segments(text, emoji_map, headers=media_headers),
            )
        )
    return tuple(comments)
