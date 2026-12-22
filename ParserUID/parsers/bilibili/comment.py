from __future__ import annotations

import re
from urllib.parse import urlsplit
from collections.abc import Mapping

import msgspec

from .utils import normalize_url, is_bilibili_media_host
from ...render.models import (
    Comment,
    CommentReply,
    CommentSegment,
    CommentEmoteSize,
    CommentTextSegment,
    CommentEmoteSegment,
)
from ...core.text_utils import format_num

_EMOTE_RE = re.compile(r"\[[^\[\]\n]{1,32}\]")
_LOCATION_PREFIX = "IP属地："


def comment_limit(value: object) -> int:
    try:
        limit = int(value)
    except (TypeError, ValueError):
        return 5
    return max(0, min(limit, 20))


class BiliCommentMember(msgspec.Struct):
    mid: str = ""
    uname: str = ""
    name: str = ""
    avatar: str = ""
    face: str = ""


class BiliCommentContent(msgspec.Struct):
    message: str = ""
    emote: dict[str, BiliEmote] | None = None
    pictures: list[BiliPicture] | None = None


class BiliEmoteMeta(msgspec.Struct):
    size: int = 0


class BiliEmote(msgspec.Struct):
    text: str = ""
    url: str = ""
    gif_url: str = ""
    size: int = 0
    meta: BiliEmoteMeta | None = None


class BiliPicture(msgspec.Struct):
    img_src: str = ""


class BiliReplyControl(msgspec.Struct):
    location: str = ""
    time_desc: str = ""
    sub_reply_entry_text: str = ""


class BiliCommentItem(msgspec.Struct):
    rpid: int | str = 0
    id: int | str = 0
    like: int | str = 0
    count: int | str = 0
    rcount: int | str = 0
    ctime: int | str = 0
    member: BiliCommentMember = msgspec.field(default_factory=BiliCommentMember)
    content: BiliCommentContent = msgspec.field(default_factory=BiliCommentContent)
    replies: list["BiliCommentItem"] | None = None
    reply_control: BiliReplyControl = msgspec.field(default_factory=BiliReplyControl)


class BiliCommentData(msgspec.Struct):
    replies: list[BiliCommentItem] | None = None
    top_replies: list[BiliCommentItem] | None = None
    top: BiliCommentTop | None = None


class BiliCommentTop(msgspec.Struct):
    upper: BiliCommentItem | None = None


class BiliCommentReply(msgspec.Struct):
    code: int = 0
    message: str = ""
    data: BiliCommentData | None = None


def decode_comment_payload(payload: dict[str, object]) -> BiliCommentData:
    if "code" not in payload and "replies" in payload:
        # 兼容旧版 grpc-gateway 的裸 data 响应结构。
        return msgspec.convert(payload, type=BiliCommentData)
    reply = msgspec.convert(payload, type=BiliCommentReply)
    if reply.code != 0:
        raise ValueError(reply.message or "B站评论接口返回错误")
    return reply.data or BiliCommentData()


def decode_comments(
    payload: dict[str, object],
    *,
    limit: int,
    media_headers: Mapping[str, str] | None = None,
) -> list[Comment]:
    data = decode_comment_payload(payload)
    roots: list[BiliCommentItem] = []
    seen: set[str] = set()

    if data.top is not None and data.top.upper is not None:
        _append_unique(roots, data.top.upper, seen)
    for item in (*(data.top_replies or ()), *(data.replies or ())):
        _append_unique(roots, item, seen)

    headers = dict(media_headers) if media_headers else {}
    return [_to_card_comment(item, headers) for item in roots[: max(0, limit)]]


def _append_unique(
    output: list[BiliCommentItem],
    item: BiliCommentItem,
    seen: set[str],
) -> bool:
    key = str(item.rpid or item.id or "")
    if not key or key in seen:
        return False
    seen.add(key)
    output.append(item)
    return True


def _location(control: BiliReplyControl) -> str | None:
    value = control.location.strip()
    if not value:
        return None
    return value.removeprefix(_LOCATION_PREFIX).strip() or None


def _number(value: int | str | None) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return max(0, value)
    if isinstance(value, str):
        try:
            return max(0, int(float(value)))
        except ValueError:
            return 0
    return 0


def _safe_emote_url(emote: BiliEmote) -> str | None:
    raw = emote.url.strip() or emote.gif_url.strip()
    if not raw:
        return None
    url = normalize_url(raw)
    if urlsplit(url).scheme != "https" or not is_bilibili_media_host(url):
        return None
    return url


def _emote_size(emote: BiliEmote) -> CommentEmoteSize:
    meta_size = emote.meta.size if emote.meta is not None else 0
    size = meta_size if meta_size > 0 else emote.size
    return "large" if size >= 2 else "small"


def _build_comment_segments(
    message: str,
    emotes: dict[str, BiliEmote] | None,
    media_headers: Mapping[str, str],
) -> tuple[CommentSegment, ...]:
    if not message or not emotes:
        return ()
    segments: list[CommentSegment] = []
    cursor = 0
    found_emote = False
    for match in _EMOTE_RE.finditer(message):
        token = match.group(0)
        if token not in emotes:
            continue
        url = _safe_emote_url(emotes[token])
        if url is None:
            continue
        if match.start() > cursor:
            segments.append(CommentTextSegment(message[cursor : match.start()]))
        segments.append(
            CommentEmoteSegment(
                text=token,
                url=url,
                size=_emote_size(emotes[token]),
                headers=media_headers,
            )
        )
        cursor = match.end()
        found_emote = True
    if not found_emote:
        return ()
    if cursor < len(message):
        segments.append(CommentTextSegment(message[cursor:]))
    return tuple(segments)


def _to_card_comment(
    item: BiliCommentItem,
    media_headers: Mapping[str, str],
) -> Comment:
    avatar_url = item.member.avatar or item.member.face or None
    location = item.reply_control.location
    if location.startswith(_LOCATION_PREFIX):
        location = location[len(_LOCATION_PREFIX) :].strip()

    replies: list[CommentReply] = []
    for reply_item in item.replies or ():
        reply_avatar = reply_item.member.avatar or reply_item.member.face or None
        replies.append(
            CommentReply(
                author_name=reply_item.member.uname or reply_item.member.name or "B站用户",
                text=reply_item.content.message,
                avatar_url=reply_avatar,
                segments=_build_comment_segments(
                    reply_item.content.message,
                    reply_item.content.emote,
                    media_headers,
                ),
            )
        )

    return Comment(
        author_name=item.member.uname or item.member.name or "B站用户",
        text=item.content.message,
        avatar_url=avatar_url,
        location=location or None,
        timestamp=str(item.ctime) if item.ctime else None,
        like_count=format_num(int(item.like or 0)),
        reply_count=format_num(int(item.count or item.rcount or 0)),
        replies=tuple(replies),
        segments=_build_comment_segments(
            item.content.message,
            item.content.emote,
            media_headers,
        ),
    )
