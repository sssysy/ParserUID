"""X (Twitter) 数据模型与响应解析函数。"""

from __future__ import annotations

import re
import html
from typing import Literal
from datetime import datetime
from dataclasses import dataclass
from urllib.parse import urlsplit, parse_qsl, urlencode, urlunsplit

_MEDIA_TRAILING_URL_RE = re.compile(
    r"(?:\s*https?://(?:t\.co|pic\.x\.com)/\S+)+\s*$",
    re.IGNORECASE,
)
_WHITESPACE_RE = re.compile(r"[ \t]+\n")
_FENCED_CODE_RE = re.compile(
    r"^(?P<fence>`{3,}|~{3,})[ \t]*(?P<lang>[^\n`~]*)[ \t]*\n(?P<body>[\s\S]*?)\n?(?P=fence)\s*$"
)
_AGE_RESTRICTED_MARKERS = ("age-restricted", "age restricted", "18+", "adult content")
_SENSITIVE_MARKERS = ("sensitive", "content warning", "nsfw")

UnavailableReason = Literal["not_found", "deleted", "protected", "sensitive", "age_restricted", "unavailable"]
ArticleBlockKind = Literal["text", "heading1", "heading2", "heading3", "quote", "code", "media"]


class XUnavailableError(ValueError):
    """X 以结构化 tombstone 声明帖子不可见时抛出。"""

    def __init__(self, reason: UnavailableReason) -> None:
        super().__init__(reason)
        self.reason = reason


def _dict(value: object) -> dict[str, object]:
    if isinstance(value, dict):
        return {str(k): v for k, v in value.items()}
    return {}


def _list(value: object) -> list[object]:
    return list(value) if isinstance(value, list) else []


def _string(value: object) -> str:
    return str(value or "").strip()


def _raw_string(value: object) -> str:
    return value if isinstance(value, str) else ""


def _int(value: object) -> int:
    try:
        return int(str(value or 0))
    except (TypeError, ValueError):
        return 0


def _unwrap_entry(value: object) -> dict[str, object]:
    entry = _dict(value)
    result = _dict(entry.get("result"))
    tweet = result.get("tweet")
    if isinstance(tweet, dict):
        return _dict(tweet)
    if result:
        return result
    return entry


def _unavailable_reason(tweet: dict[str, object]) -> UnavailableReason:
    tombstone = _dict(tweet.get("tombstone"))
    message = _string(_dict(tombstone.get("text")).get("text")).lower()
    typename = _string(tweet.get("__typename"))
    if any(marker in message for marker in _AGE_RESTRICTED_MARKERS):
        return "age_restricted"
    if any(marker in message for marker in _SENSITIVE_MARKERS):
        return "sensitive"
    if "protected" in message or "private" in message:
        return "protected"
    if "deleted" in message or "no longer" in message or "does not exist" in message:
        return "deleted"
    if typename == "TweetUnavailable":
        return "unavailable"
    return "unavailable"


def _raise_if_unavailable(tweet: dict[str, object]) -> None:
    typename = _string(tweet.get("__typename"))
    if typename in {"TweetTombstone", "TweetUnavailable"} or _dict(tweet.get("tombstone")):
        raise XUnavailableError(_unavailable_reason(tweet))
    if not _string(tweet.get("rest_id")) and not _string(tweet.get("id_str")):
        raise XUnavailableError("not_found")


@dataclass(frozen=True, slots=True)
class XAuthor:
    name: str
    screen_name: str
    uid: str
    avatar_url: str
    description: str

    @property
    def url(self) -> str:
        return f"https://x.com/{self.screen_name}" if self.screen_name else ""


@dataclass(frozen=True, slots=True)
class XVideoVariant:
    url: str
    content_type: str
    bitrate: int


@dataclass(frozen=True, slots=True)
class XMedia:
    kind: str
    source_url: str
    cover_url: str
    variants: tuple[XVideoVariant, ...]
    duration: float

    @property
    def mp4_variants(self) -> tuple[XVideoVariant, ...]:
        return tuple(item for item in self.variants if item.content_type == "video/mp4" and item.url)

    @property
    def best_variant(self) -> XVideoVariant | None:
        variants = self.mp4_variants
        return max(variants, key=lambda item: item.bitrate) if variants else None


@dataclass(frozen=True, slots=True)
class XPollChoice:
    label: str
    votes: int
    image_url: str


@dataclass(frozen=True, slots=True)
class XPoll:
    choices: tuple[XPollChoice, ...]
    closed: bool
    close_at: str

    @property
    def total_votes(self) -> int:
        return sum(max(choice.votes, 0) for choice in self.choices)


@dataclass(frozen=True, slots=True)
class XLinkCard:
    url: str
    title: str
    site_name: str
    description: str
    preview_url: str


@dataclass(frozen=True, slots=True)
class XArticleBlock:
    kind: ArticleBlockKind
    text: str = ""
    media: XMedia | None = None
    language: str = ""
    caption: str = ""


@dataclass(frozen=True, slots=True)
class XTweet:
    rest_id: str
    author: XAuthor
    text: str
    lang: str
    timestamp: int
    source_url: str
    media: tuple[XMedia, ...]
    title: str
    article_cover_url: str
    article_blocks: tuple[XArticleBlock, ...]
    card: XLinkCard | None
    poll: XPoll | None
    quoted: XTweet | None
    possibly_sensitive: bool
    view_count: int
    like_count: int
    reply_count: int
    bookmark_count: int
    quote_count: int
    retweet_count: int
    translated_text: str
    translated_lang: str

    @property
    def is_article(self) -> bool:
        return bool(self.article_blocks) or bool(self.article_cover_url)

    @property
    def has_content(self) -> bool:
        return bool(self.text or self.media or self.article_blocks or self.article_cover_url or self.poll)


def _first_media_url(value: object) -> str:
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("//"):
            return f"https:{text}"
        return text if text.startswith(("http://", "https://")) else ""
    if isinstance(value, dict):
        return _first_media_url(value.get("url") or value.get("src"))
    return ""


def _original_image_url(value: str) -> str:
    if not value:
        return ""
    parsed = urlsplit(value)
    if parsed.hostname != "pbs.twimg.com":
        return value
    if parsed.path.endswith(":orig"):
        return value
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    query["name"] = "orig"
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(query), parsed.fragment))


def _image_url(media: dict[str, object]) -> str:
    image = _original_image_url(_string(media.get("media_url_https")))
    if image:
        return image
    original = _dict(media.get("original_info"))
    return _original_image_url(_string(original.get("url")) or _string(original.get("original_img_url")))


def _video_variants(media: dict[str, object]) -> tuple[XVideoVariant, ...]:
    variants: list[XVideoVariant] = []
    for item in _list(_dict(media.get("video_info")).get("variants")):
        payload = _dict(item)
        url = _string(payload.get("url"))
        content_type = _string(payload.get("content_type"))
        if not url:
            continue
        variants.append(
            XVideoVariant(
                url=url,
                content_type=content_type,
                bitrate=_int(payload.get("bitrate")),
            )
        )
    return tuple(variants)


def _media(value: dict[str, object]) -> XMedia | None:
    kind = _string(value.get("type")).lower()
    kind = {"tweet_photo": "photo", "tweet_video": "video", "tweet_gif": "animated_gif"}.get(kind, kind)
    cover = _image_url(value)
    if kind == "photo":
        if not cover:
            return None
        return XMedia(kind="photo", source_url=cover, cover_url=cover, variants=(), duration=0.0)
    if kind in {"video", "animated_gif"}:
        variants = _video_variants(value)
        if not variants:
            raw_variants = _list(_dict(value.get("media_info")).get("variants"))
            variants = tuple(
                XVideoVariant(
                    url=_string(_dict(item).get("url")),
                    content_type=_string(_dict(item).get("content_type")),
                    bitrate=_int(_dict(item).get("bit_rate")),
                )
                for item in raw_variants
                if _string(_dict(item).get("url"))
            )
        source = next(
            (
                item.url
                for item in sorted(variants, key=lambda item: item.bitrate, reverse=True)
                if item.content_type == "video/mp4"
            ),
            "",
        )
        if not source and not cover:
            return None
        duration = _dict(value.get("video_info")).get("duration_millis")
        if duration is None:
            duration = _dict(value.get("media_info")).get("duration_millis")
        return XMedia(
            kind=kind,
            source_url=source or cover,
            cover_url=cover,
            variants=variants,
            duration=max(_int(duration), 0) / 1000,
        )
    return None


def _medias(tweet: dict[str, object]) -> tuple[XMedia, ...]:
    legacy = _dict(tweet.get("legacy"))
    extended = _dict(legacy.get("extended_entities"))
    entities = _dict(legacy.get("entities"))
    raw = [item for item in _list(extended.get("media")) if _string(_dict(item).get("type"))]
    if not raw:
        raw = [item for item in _list(entities.get("media")) if _string(_dict(item).get("type"))]
    if not raw:
        raw = _list(tweet.get("media_entities2"))
    if not raw:
        raw = _list(_dict(tweet.get("legacy")).get("media_entities2"))
    if not raw:
        raw = _list(tweet.get("mediaDetails"))
    result: list[XMedia] = []
    seen: set[str] = set()
    for item in raw:
        payload = _dict(item)
        media = _media(payload)
        if media is None:
            continue
        key = media.source_url or media.cover_url
        if key in seen:
            continue
        seen.add(key)
        result.append(media)
    return tuple(result)


def _author(tweet: dict[str, object]) -> XAuthor:
    user = _dict(_dict(_dict(tweet.get("core")).get("user_results")).get("result"))
    if not user:
        user = _dict(tweet.get("user"))
    core = _dict(user.get("core"))
    legacy = _dict(user.get("legacy"))
    avatar = _dict(user.get("avatar"))
    avatar_url = _string(avatar.get("image_url") or user.get("profile_image_url_https")).replace("_normal", "_bigger")
    return XAuthor(
        name=_string(core.get("name") or user.get("name")) or "X 用户",
        screen_name=_string(core.get("screen_name") or user.get("screen_name")),
        uid=_string(user.get("rest_id") or user.get("id_str")),
        avatar_url=avatar_url,
        description=_string(_dict(user.get("profile_bio")).get("description") or legacy.get("description")),
    )


def _clean_text(value: str) -> str:
    text = html.unescape(value).replace("\r\n", "\n").replace("\r", "\n")
    text = _MEDIA_TRAILING_URL_RE.sub("", text)
    text = _WHITESPACE_RE.sub("\n", text)
    return text.strip()


def _utf16_offset_to_index(text: str, offset: int) -> int:
    offset = max(offset, 0)
    units = 0
    for index, char in enumerate(text):
        if offset <= units:
            return index
        units += 2 if ord(char) > 0xFFFF else 1
    return len(text)


def _legacy_text(tweet: dict[str, object]) -> str:
    legacy = _dict(tweet.get("legacy"))
    text = _string(_dict(tweet.get("details")).get("full_text")) or _string(legacy.get("full_text"))
    if not text:
        return ""
    display = _list(legacy.get("display_text_range")) or _list(_dict(tweet.get("details")).get("display_text_range"))
    if len(display) == 2:
        try:
            start, end = int(str(display[0])), int(str(display[1]))
            if 0 <= start <= end <= len(text):
                text = text[start:end]
        except (TypeError, ValueError):
            pass
    return _clean_text(text)


def _note_text(tweet: dict[str, object]) -> str:
    note = _dict(tweet.get("note_tweet"))
    results = _dict(note.get("note_tweet_results"))
    result = _dict(results.get("result"))
    return _clean_text(_string(result.get("text")))


def _timestamp(tweet: dict[str, object]) -> int:
    value = _string(_dict(tweet.get("legacy")).get("created_at"))
    if not value:
        created_ms = _int(_dict(tweet.get("details")).get("created_at_ms"))
        return created_ms // 1000 if created_ms > 0 else 0
    try:
        return int(datetime.strptime(value, "%a %b %d %H:%M:%S %z %Y").timestamp())
    except ValueError:
        return 0


def _string_value(values: dict[str, dict[str, object]], key: str) -> str:
    return _string(_dict(values.get(key)).get("string_value"))


def _image_value(values: dict[str, dict[str, object]], *keys: str) -> str:
    for key in keys:
        payload = _dict(values.get(key))
        url = _first_media_url(payload.get("image_value"))
        if url:
            return _original_image_url(url)
    return ""


def _poll(tweet: dict[str, object]) -> XPoll | None:
    legacy_card = _dict(_dict(tweet.get("card")).get("legacy"))
    values = {
        key: _dict(item.get("value"))
        for item in _list(legacy_card.get("binding_values"))
        if isinstance(item, dict) and (key := _string(_dict(item).get("key")))
    }
    if "choice1_label" not in values:
        return None
    count = _int(_string_value(values, "choice_count"))
    if count <= 0:
        while f"choice{count + 1}_label" in values:
            count += 1
    choices: list[XPollChoice] = []
    for index in range(1, count + 1):
        label = _string_value(values, f"choice{index}_label")
        if not label:
            continue
        choices.append(
            XPollChoice(
                label=label,
                votes=_int(_string_value(values, f"choice{index}_count")),
                image_url=_image_value(
                    values,
                    f"choice{index}_image_original",
                    f"choice{index}_image_x_large",
                    f"choice{index}_image_large",
                    f"choice{index}_image",
                ),
            )
        )
    if not choices:
        return None
    end_at = _string_value(values, "end_datetime_utc")
    if end_at:
        try:
            end_at = datetime.fromisoformat(end_at.replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d %H:%M")
        except ValueError:
            pass
    final = _dict(values.get("counts_are_final")).get("boolean_value")
    return XPoll(choices=tuple(choices), closed=bool(final), close_at=end_at)


def _link_card(tweet: dict[str, object]) -> XLinkCard | None:
    if _poll(tweet) is not None:
        return None
    card = _dict(_dict(tweet.get("card")).get("legacy"))
    values = {
        key: _dict(item.get("value"))
        for item in _list(card.get("binding_values"))
        if isinstance(item, dict) and (key := _string(_dict(item).get("key")))
    }
    url = _string_value(values, "card_url") or _string(card.get("url"))
    if not url:
        return None
    legacy = _dict(tweet.get("legacy"))
    urls = _list(_dict(legacy.get("entities")).get("urls"))
    expanded = next(
        (
            _string(_dict(item).get("expanded_url"))
            for item in urls
            if _string(_dict(item).get("url")) == url and _string(_dict(item).get("expanded_url"))
        ),
        "",
    )
    url = expanded or url
    title = _string_value(values, "title")
    site_name = _string_value(values, "vanity_url") or _string_value(values, "domain")
    return XLinkCard(
        url=url,
        title=title or site_name or url,
        site_name=site_name,
        description=_string_value(values, "description"),
        preview_url=_image_value(
            values,
            "thumbnail_image_original",
            "summary_photo_image_original",
            "photo_image_full_size_original",
            "thumbnail_image_large",
            "summary_photo_image_large",
            "photo_image_full_size_large",
        ),
    )


def _article_media(media: dict[str, object]) -> XMedia | None:
    info = _dict(media.get("media_info"))
    preview = _dict(_dict(info.get("preview_image")))
    cover = _original_image_url(_string(info.get("original_img_url")) or _string(preview.get("original_img_url")))
    variants = tuple(
        XVideoVariant(
            url=_string(_dict(item).get("url")),
            content_type=_string(_dict(item).get("content_type")),
            bitrate=_int(_dict(item).get("bit_rate")),
        )
        for item in _list(info.get("variants"))
        if _string(_dict(item).get("url"))
    )
    source = next(
        (
            item.url
            for item in sorted(variants, key=lambda item: item.bitrate, reverse=True)
            if item.content_type == "video/mp4"
        ),
        cover,
    )
    if not source:
        return None
    return XMedia(
        kind="video" if any(item.content_type == "video/mp4" for item in variants) else "photo",
        source_url=source,
        cover_url=cover,
        variants=variants,
        duration=max(_int(info.get("duration_millis")), 0) / 1000,
    )


def _clean_article_text(value: str) -> str:
    return re.sub(r"\n{3,}", "\n\n", _clean_text(value))


def _clean_code(value: str) -> str:
    return html.unescape(value.replace("\xa0", " ")).replace("\r\n", "\n").replace("\r", "\n")


def _article_heading_kind(block_type: str) -> Literal["heading1", "heading2", "heading3"] | None:
    if block_type == "header-one":
        return "heading1"
    if block_type == "header-two":
        return "heading2"
    if block_type in {"header-three", "header-four", "header-five", "header-six"}:
        return "heading3"
    return None


def _markdown_entity_block(raw_markdown: str) -> XArticleBlock | None:
    normalized = _clean_code(raw_markdown).strip()
    if not normalized:
        return None
    matched = _FENCED_CODE_RE.match(normalized)
    if matched is not None:
        code = matched.group("body").strip("\n")
        if not code.strip():
            return None
        lang_parts = matched.group("lang").strip().split()
        language = lang_parts[0] if lang_parts else ""
        return XArticleBlock(kind="code", text=code, language=language)
    cleaned = _clean_article_text(normalized)
    return XArticleBlock(kind="text", text=cleaned) if cleaned else None


def _entity_media_items(
    entity: dict[str, object],
    media_by_id: dict[str, XMedia],
) -> list[tuple[XMedia, str]]:
    data = _dict(entity.get("data"))
    entity_caption = _clean_article_text(_string(data.get("caption")))
    resolved: list[tuple[XMedia, str]] = []
    for entry in _list(data.get("mediaItems")):
        entry_dict = _dict(entry)
        media_id = _string(entry_dict.get("mediaId")) or _string(entry_dict.get("media_id"))
        media_obj = media_by_id.get(media_id)
        if media_obj is None:
            continue
        entry_caption = _clean_article_text(_string(entry_dict.get("caption")))
        resolved.append((media_obj, entry_caption))
    if resolved and entity_caption and not resolved[-1][1]:
        last_media, _ = resolved[-1]
        resolved[-1] = (last_media, entity_caption)
    return resolved


def _article_blocks(
    tweet: dict[str, object],
) -> tuple[tuple[XArticleBlock, ...], str, str]:
    article = _dict(tweet.get("article"))
    result = _dict(_dict(article.get("article_results")).get("result"))
    if not result:
        return (), "", ""
    title = _string(result.get("title"))
    cover = _original_image_url(
        _string(_dict(_dict(_dict(result.get("cover_media")).get("media_info"))).get("original_img_url"))
    )
    media_by_id: dict[str, XMedia] = {}
    for item in _list(result.get("media_entities")):
        item_dict = _dict(item)
        media_id = _string(item_dict.get("media_id"))
        if not media_id:
            continue
        parsed_media = _article_media(item_dict)
        if parsed_media is not None:
            media_by_id[media_id] = parsed_media
    content_state = _dict(result.get("content_state"))
    raw_entities = content_state.get("entityMap")
    if isinstance(raw_entities, dict):
        entities = {str(key): _dict(value) for key, value in raw_entities.items()}
    else:
        entities = {str(_dict(item).get("key")): _dict(_dict(item).get("value")) for item in _list(raw_entities)}

    blocks: list[XArticleBlock] = []
    pending_text: list[str] = []
    pending_blank = False
    pending_quote: list[str] = []
    pending_quote_blank = False
    pending_code: list[str] = []
    pending_code_lang = ""
    ordered_index = 0

    def flush_text() -> None:
        nonlocal pending_blank
        if pending_text:
            text = re.sub(r"\n{3,}", "\n\n", "\n".join(pending_text)).strip()
            pending_text.clear()
            if text:
                blocks.append(XArticleBlock(kind="text", text=text))
        pending_blank = False

    def flush_quote() -> None:
        nonlocal pending_quote_blank
        if pending_quote:
            text = re.sub(r"\n{3,}", "\n\n", "\n".join(pending_quote)).strip()
            pending_quote.clear()
            if text:
                blocks.append(XArticleBlock(kind="quote", text=text))
        pending_quote_blank = False

    def flush_code() -> None:
        nonlocal pending_code_lang
        if pending_code:
            code = "\n".join(pending_code).strip("\n")
            language = pending_code_lang
            pending_code.clear()
            pending_code_lang = ""
            if code.strip():
                blocks.append(XArticleBlock(kind="code", text=code, language=language))
        else:
            pending_code_lang = ""

    def flush_all() -> None:
        flush_text()
        flush_quote()
        flush_code()

    def push_text_line(line: str) -> None:
        nonlocal pending_blank
        flush_quote()
        flush_code()
        if pending_blank and pending_text:
            pending_text.append("")
        pending_blank = False
        pending_text.append(line)

    def push_segment(
        block_type: str,
        segment: str,
        *,
        code_lang: str = "",
        allow_blank: bool = False,
    ) -> None:
        nonlocal pending_blank, pending_quote_blank, pending_code_lang, ordered_index
        if block_type == "code-block":
            cleaned_code = _clean_code(segment)
            if not pending_code and not cleaned_code.strip():
                return
            flush_text()
            flush_quote()
            if pending_code and code_lang and pending_code_lang and code_lang != pending_code_lang:
                flush_code()
            if code_lang and not pending_code_lang:
                pending_code_lang = code_lang
            pending_code.append(cleaned_code)
            return

        cleaned = _clean_article_text(segment)
        heading_kind = _article_heading_kind(block_type)
        if heading_kind is not None:
            if cleaned:
                flush_all()
                blocks.append(XArticleBlock(kind=heading_kind, text=cleaned))
            return

        if block_type == "blockquote":
            if cleaned:
                flush_text()
                flush_code()
                if pending_quote_blank and pending_quote:
                    pending_quote.append("")
                pending_quote_blank = False
                pending_quote.append(cleaned)
            elif allow_blank and pending_quote:
                pending_quote_blank = True
            return

        if block_type == "unordered-list-item":
            if cleaned:
                push_text_line(f"- {cleaned}")
            return

        if block_type == "ordered-list-item":
            if cleaned:
                ordered_index += 1
                push_text_line(f"{ordered_index}. {cleaned}")
            return

        if block_type == "atomic":
            if cleaned:
                push_text_line(cleaned)
            return

        if cleaned:
            push_text_line(cleaned)
        elif allow_blank and pending_text:
            pending_blank = True

    for block in _list(content_state.get("blocks")):
        payload = _dict(block)
        block_type = _string(payload.get("type")).lower() or "unstyled"
        if block_type != "ordered-list-item":
            ordered_index = 0
        raw_text = _raw_string(payload.get("text"))
        block_data = _dict(payload.get("data"))
        code_lang = _string(block_data.get("language")) or _string(block_data.get("syntax"))
        ranges = sorted(
            (_dict(item) for item in _list(payload.get("entityRanges"))),
            key=lambda item: _int(item.get("offset")),
        )
        cursor = 0
        handled_entity = False
        for item in ranges:
            entity = entities.get(str(item.get("key")))
            if not entity:
                continue
            entity_type = _string(entity.get("type")).upper()
            if entity_type not in {"MEDIA", "MARKDOWN"}:
                continue
            start = max(_int(item.get("offset")), cursor)
            end = max(start + _int(item.get("length")), start)
            prefix = raw_text[_utf16_offset_to_index(raw_text, cursor) : _utf16_offset_to_index(raw_text, start)]
            if entity_type == "MEDIA":
                media_items = _entity_media_items(entity, media_by_id)
                if not media_items:
                    continue
                handled_entity = True
                if prefix.strip() or (block_type == "code-block" and prefix):
                    push_segment(block_type, prefix, code_lang=code_lang)
                flush_all()
                ordered_index = 0
                blocks.extend(
                    XArticleBlock(kind="media", media=media_obj, caption=caption) for media_obj, caption in media_items
                )
                cursor = end
            elif entity_type == "MARKDOWN":
                raw_md = _dict(entity.get("data")).get("markdown")
                md_block = _markdown_entity_block(raw_md) if isinstance(raw_md, str) else None
                if md_block is None:
                    continue
                handled_entity = True
                if prefix.strip() or (block_type == "code-block" and prefix):
                    push_segment(block_type, prefix, code_lang=code_lang)
                ordered_index = 0
                if md_block.kind == "code":
                    flush_all()
                    blocks.append(md_block)
                else:
                    push_text_line(md_block.text)
                cursor = end
        tail = raw_text[_utf16_offset_to_index(raw_text, cursor) :]
        if not handled_entity:
            push_segment(block_type, tail, code_lang=code_lang, allow_blank=True)
        elif tail.strip() or (block_type == "code-block" and tail):
            push_segment(block_type, tail, code_lang=code_lang)

    flush_all()
    if not blocks:
        preview = _clean_article_text(_string(result.get("preview_text")))
        if preview:
            blocks.append(XArticleBlock(kind="text", text=preview))
    return tuple(blocks), title, cover


def _translation(tweet: dict[str, object]) -> tuple[str, str]:
    payload = _dict(tweet.get("grok_translated_post_with_availability"))
    if not payload.get("is_available"):
        return "", ""
    data = _dict(payload.get("data"))
    return _clean_text(_string(data.get("translation"))), _string(data.get("source_language"))


def _count(value: object) -> int:
    return max(_int(value), 0)


def _metric_counts(tweet: dict[str, object]) -> tuple[int, int, int, int, int, int]:
    legacy = _dict(tweet.get("legacy"))
    views = _dict(tweet.get("views"))
    counts = _dict(tweet.get("counts"))
    return (
        _count(views.get("count")),
        _count(legacy.get("favorite_count")) or _count(counts.get("favorite_count")),
        _count(legacy.get("reply_count")) or _count(counts.get("reply_count")),
        _count(legacy.get("bookmark_count")) or _count(counts.get("bookmark_count")),
        _count(legacy.get("quote_count")) or _count(counts.get("quote_count")),
        _count(legacy.get("retweet_count")) or _count(counts.get("retweet_count")),
    )


def _syndication_timestamp(value: object) -> int:
    text = _string(value)
    if not text:
        return 0
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return 0
    return int(parsed.timestamp())


def _syndication_author(tweet: dict[str, object]) -> XAuthor:
    user = _dict(tweet.get("user"))
    avatar_url = _original_image_url(_string(user.get("profile_image_url_https")))
    return XAuthor(
        name=_string(user.get("name")) or "X 用户",
        screen_name=_string(user.get("screen_name")),
        uid=_string(user.get("id_str")),
        avatar_url=avatar_url.replace("_normal", "_bigger"),
        description=_string(user.get("description")),
    )


def _syndication_media(tweet: dict[str, object]) -> tuple[XMedia, ...]:
    raw = _list(tweet.get("mediaDetails"))
    if not raw:
        raw = [{**_dict(item), "type": "photo"} for item in _list(tweet.get("photos")) if isinstance(item, dict)]
    result: list[XMedia] = []
    seen: set[str] = set()
    for item in raw:
        media = _media(_dict(item))
        if media is None:
            continue
        key = media.source_url or media.cover_url
        if key in seen:
            continue
        seen.add(key)
        result.append(media)
    return tuple(result)


def _syndication_nested(tweet: dict[str, object]) -> XTweet | None:
    value = tweet.get("quoted_tweet") or tweet.get("retweeted_tweet")
    if not isinstance(value, dict):
        return None
    return decode_syndication_tweet(value)


def decode_syndication_tweet(value: dict[str, object]) -> XTweet:
    """将 X 公开嵌入响应转换为共享 XTweet 模型。"""
    _raise_if_unavailable(value)
    text = _note_text(value) or _clean_text(_string(value.get("text")))
    article_blocks, article_title, article_cover = _article_blocks(value)
    author = _syndication_author(value)
    rest_id = _string(value.get("id_str"))
    translated, translated_lang = _translation(value)
    video = _dict(value.get("video"))
    views = _count(_dict(value.get("views")).get("count")) or _count(video.get("viewCount"))
    reply_count = _count(value.get("reply_count")) or _count(value.get("conversation_count"))
    return XTweet(
        rest_id=rest_id,
        author=author,
        text=text,
        lang=_string(value.get("lang")),
        timestamp=_syndication_timestamp(value.get("created_at")),
        source_url=(f"https://x.com/{author.screen_name}/status/{rest_id}" if author.screen_name and rest_id else ""),
        media=_syndication_media(value),
        title=article_title,
        article_cover_url=article_cover,
        article_blocks=article_blocks,
        card=_link_card(value),
        poll=_poll(value),
        quoted=_syndication_nested(value),
        possibly_sensitive=bool(value.get("possibly_sensitive")),
        view_count=views,
        like_count=_count(value.get("favorite_count")),
        reply_count=reply_count,
        bookmark_count=_count(value.get("bookmark_count")),
        quote_count=_count(value.get("quote_count")),
        retweet_count=_count(value.get("retweet_count")),
        translated_text=translated,
        translated_lang=translated_lang or _string(value.get("lang")),
    )


def decode_tweet(value: object, *, quoted: bool = False) -> XTweet:
    tweet = _unwrap_entry(value)
    if not tweet:
        raise ValueError("tweet data missing")
    _raise_if_unavailable(tweet)
    note_text = _note_text(tweet) or _clean_text(_string(tweet.get("text")))
    article_blocks, article_title, article_cover = _article_blocks(tweet)
    text = note_text or ("" if article_blocks else _legacy_text(tweet))
    author = _author(tweet)
    rest_id = _string(tweet.get("rest_id"))
    quoted_value = (
        tweet.get("quoted_status_result")
        or tweet.get("retweeted_status_result")
        or _dict(tweet.get("quoted_tweet_results")).get("result")
    )
    nested = decode_tweet(quoted_value, quoted=True) if quoted_value and not quoted else None
    legacy = _dict(tweet.get("legacy"))
    translated, translated_lang = _translation(tweet)
    views, likes, replies, bookmarks, quotes, retweets = _metric_counts(tweet)
    return XTweet(
        rest_id=rest_id,
        author=author,
        text=text,
        lang=_string(legacy.get("lang")),
        timestamp=_timestamp(tweet),
        source_url=(f"https://x.com/{author.screen_name}/status/{rest_id}" if author.screen_name and rest_id else ""),
        media=_medias(tweet),
        title=article_title,
        article_cover_url=article_cover,
        article_blocks=article_blocks,
        card=_link_card(tweet),
        poll=_poll(tweet),
        quoted=nested,
        possibly_sensitive=bool(legacy.get("possibly_sensitive") or tweet.get("possibly_sensitive")),
        view_count=views,
        like_count=likes,
        reply_count=replies,
        bookmark_count=bookmarks,
        quote_count=quotes,
        retweet_count=retweets,
        translated_text=translated,
        translated_lang=translated_lang or _string(legacy.get("lang")),
    )


def decode_response(value: object) -> XTweet:
    if not isinstance(value, dict):
        raise ValueError("response is not an object")
    data = _dict(value.get("data"))
    graphql_tweet = _dict(_dict(data.get("tweetResult")).get("result"))
    entry = graphql_tweet or _dict(data.get("tweet_result_by_rest_id"))
    if entry:
        return decode_tweet(entry)
    if (
        _string(data.get("__typename")) == "Tweet"
        or _string(value.get("__typename")) == "Tweet"
        or _string(value.get("id_str"))
    ):
        return decode_syndication_tweet(value)
    if data:
        raise XUnavailableError("not_found")
    raise ValueError("tweet payload is missing")
