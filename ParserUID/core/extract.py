"""消息链接与匹配源提取、URL 规范化、去重键与纯解析消息判定。"""

from __future__ import annotations

import re
import html
import hashlib
from urllib.parse import urlsplit, urlunsplit

from gsuid_core.models import Event

URL_RE = re.compile(r"https?://[^\s<>\"'`]+", re.IGNORECASE)
_CARD_SEGMENT_TYPES = frozenset({"json", "xml", "share", "card", "ark", "light_app"})


def is_http_url(url: str) -> bool:
    """判断字符串是否为合法的 HTTP(S) URL。"""
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    return parsed.scheme.lower() in {"http", "https"} and bool(parsed.netloc)


def _trim_url(candidate: str) -> str:
    trailing_punctuation = ".,;:!?，。；：！？、"
    closing_pairs = {")": "(", "]": "[", "}": "{"}
    trailing_closers = "〉》」』】"
    url = candidate
    while url:
        stripped = url.rstrip(trailing_punctuation)
        if stripped != url:
            url = stripped
            continue
        last = url[-1]
        opener = closing_pairs.get(last)
        if opener is not None and url.count(last) > url.count(opener):
            url = url[:-1]
            continue
        if last in trailing_closers:
            url = url[:-1]
            continue
        break
    return url


def _extract_url_from_text(text: str) -> str | None:
    normalized = html.unescape(text).replace("\\/", "/")
    for matched in URL_RE.finditer(normalized):
        candidate = _trim_url(matched.group(0))
        if is_http_url(candidate):
            return candidate
    return None


def _find_url_in_value(
    value: object,
    depth: int = 0,
    seen: set[int] | None = None,
) -> str | None:
    if depth > 8:
        return None
    if isinstance(value, str):
        return _extract_url_from_text(value)
    if not isinstance(value, (dict, list, tuple)):
        return None

    visited = seen if seen is not None else set()
    value_id = id(value)
    if value_id in visited:
        return None
    visited.add(value_id)

    if isinstance(value, dict):
        for child in value.values():
            found = _find_url_in_value(child, depth + 1, visited)
            if found is not None:
                return found
        return None
    for child in value:
        found = _find_url_in_value(child, depth + 1, visited)
        if found is not None:
            return found
    return None


def extract_first_url(ev: Event, *, include_reply: bool) -> str | None:
    """按正文、分享卡片、引用正文的顺序提取首个 HTTP(S) URL。"""
    found = _extract_url_from_text(ev.raw_text)
    if found is not None:
        return found

    for segment in ev.content:
        if segment.type == "text" or segment.type in _CARD_SEGMENT_TYPES:
            found = _find_url_in_value(segment.data)
            if found is not None:
                return found

    if not include_reply:
        return None
    for segment in ev.content:
        if segment.type != "reply":
            continue
        found = _find_url_in_value(segment.data)
        if found is not None:
            return found
    if ev.reply is not None:
        return _extract_url_from_text(ev.reply)
    return None


def extract_match_source(ev: Event, *, include_reply: bool) -> str | None:
    """链接优先；没有链接时返回正文或允许的引用正文供关键词匹配。"""
    found = extract_first_url(ev, include_reply=include_reply)
    if found is not None:
        return found

    text = html.unescape(ev.raw_text).strip()
    if text:
        return text
    if include_reply and ev.reply is not None:
        reply_text = html.unescape(ev.reply).strip()
        if reply_text:
            return reply_text
    return None


def normalize_url(url: str) -> str:
    """规范化用于去重的 URL，移除片段与默认端口。"""
    try:
        parsed = urlsplit(url)
        if parsed.scheme.lower() not in {"http", "https"} or parsed.hostname is None:
            return url
        host = parsed.hostname.lower()
        if ":" in host:
            host = f"[{host}]"
        port = parsed.port
        if port is not None and not (
            (parsed.scheme.lower() == "http" and port == 80) or (parsed.scheme.lower() == "https" and port == 443)
        ):
            host = f"{host}:{port}"
    except ValueError:
        return url
    path = parsed.path or "/"
    return urlunsplit((parsed.scheme.lower(), host, path, parsed.query, ""))


def build_dedup_key(ev: Event, normalized_url: str) -> str:
    """生成包含会话、消息 ID 与规范化链接的去重键。"""
    message_id = ev.msg_id
    if not message_id:
        material = "\x1f".join((ev.raw_text, ev.reply or "", normalized_url))
        message_id = hashlib.sha256(material.encode("utf-8")).hexdigest()
    return f"{ev.session_id}\x1f{message_id}\x1f{normalized_url}"


def build_event_key(ev: Event) -> str:
    """生成单条消息级去重键，用于关联解析任务与 AI 拦截钩子。"""
    message_id = ev.msg_id
    if not message_id:
        material = "\x1f".join((ev.raw_text, ev.reply or "", str(len(ev.content))))
        message_id = hashlib.sha256(material.encode("utf-8")).hexdigest()
    return f"{ev.session_id}\x1f{message_id}"


def _extract_raw_text(ev: Event) -> str:
    if ev.raw_text.strip():
        return ev.raw_text
    parts = [
        segment.data.strip()
        for segment in ev.content
        if segment.type == "text" and isinstance(segment.data, str) and segment.data.strip()
    ]
    return " ".join(parts)


def _has_own_media(ev: Event) -> bool:
    reply_image_ids = set(ev.reply_image_id_list)
    has_own_image = (
        any(img_id not in reply_image_ids for img_id in ev.image_id_list)
        or bool(ev.image_id and ev.image_id not in reply_image_ids)
        or bool(ev.image and not ev.image_id_list and not ev.reply_image_id_list)
    )
    if has_own_image:
        return True
    if ev.audio_id or ev.audio_id_list or ev.video_id or ev.video_id_list or ev.file or ev.node:
        return True
    non_card_media_types = frozenset({"record", "video", "file", "node"})
    for segment in ev.content:
        if segment.type in non_card_media_types and segment.data:
            return True
        if segment.type == "image" and segment.data and not ev.reply_image_id_list and not ev.image_id_list:
            return True
    return False


def is_pure_parser_message(ev: Event, source: str, matched_text: str) -> bool:
    """判断消息是否仅包含可解析链接、触发词或分享卡片，不含额外聊天内容。"""
    if ev.at_list or _has_own_media(ev):
        return False
    raw_text = _extract_raw_text(ev)
    normalized_raw = html.unescape(raw_text).replace("\\/", "/").strip()
    if not normalized_raw:
        return True
    token = source if is_http_url(source) else matched_text
    if not token or token not in normalized_raw:
        return False
    remainder = normalized_raw.replace(token, "", 1)
    pure_wrap_chars = " \t\r\n.,;:!?，。；：！？、()[]{}<>《》「」『』【】\"'`~～"
    return not remainder.strip(pure_wrap_chars)
