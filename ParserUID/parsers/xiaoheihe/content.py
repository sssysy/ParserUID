from __future__ import annotations

import re
import html
import json
from typing import Literal
from dataclasses import field, dataclass
from html.parser import HTMLParser
from urllib.parse import urlparse

from ...render.models import Metric
from ...core.text_utils import format_num

Segment = tuple[Literal["text", "image", "live"], str, str]
BlockKind = Literal["text", "heading1", "heading2", "heading3", "quote", "code", "image", "live"]
HeadingKind = Literal["heading1", "heading2", "heading3"]

_BLOCK_BREAK_TAGS = frozenset({"p", "div", "li", "ul", "ol"})
_HEADING_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})


@dataclass(frozen=True, slots=True)
class PostBlock:
    kind: BlockKind
    value: str
    extra: str = ""


def _ensure_newline(buffer: list[str]) -> None:
    if buffer and not "".join(buffer).rstrip(" \t\r\f\v").endswith("\n"):
        buffer.append("\n")


def _is_img_desc(attrs: list[tuple[str, str | None]]) -> bool:
    return any(key == "class" and value is not None and "img-desc" in value.split() for key, value in attrs)


def _extract_img_src(attrs: list[tuple[str, str | None]]) -> str:
    return next(
        (
            value
            for key, value in attrs
            if key in {"data-original", "data-actualsrc", "data-default-watermark-src", "src"} and value
        ),
        "",
    )


def _heading_kind(tag: str) -> HeadingKind:
    if tag == "h1":
        return "heading1"
    if tag == "h2":
        return "heading2"
    return "heading3"


def _clean_code(value: str) -> str:
    text = html.unescape(value.replace("\xa0", " "))
    return text.replace("\r\n", "\n").replace("\r", "\n").strip("\n")


class _BodyHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[PostBlock] = []
        self._text: list[str] = []
        self._image_alt: str | None = None
        self._heading_tag: str | None = None
        self._heading_kind: HeadingKind | None = None
        self._heading_text: list[str] = []
        self._quote_depth = 0
        self._quote_text: list[str] = []
        self._pre_depth = 0
        self._code_text: list[str] = []
        self._ignored_depth = 0

    def _flush_text(self) -> None:
        value = clean_text("".join(self._text))
        self._text.clear()
        if value:
            self.parts.append(PostBlock("text", value))

    def _flush_heading(self, *, reset: bool = True) -> None:
        value = clean_text("".join(self._heading_text))
        kind = self._heading_kind
        self._heading_text.clear()
        if reset:
            self._heading_tag = None
            self._heading_kind = None
        if value and kind is not None:
            self.parts.append(PostBlock(kind, value))

    def _flush_quote(self) -> None:
        value = clean_text("".join(self._quote_text))
        self._quote_text.clear()
        if value:
            self.parts.append(PostBlock("quote", value))

    def _flush_code(self) -> None:
        value = _clean_code("".join(self._code_text))
        self._code_text.clear()
        if value.strip():
            self.parts.append(PostBlock("code", value))

    def _flush_before_media(self) -> None:
        if self._heading_tag is not None:
            self._flush_heading(reset=False)
        elif self._quote_depth:
            self._flush_quote()
        else:
            self._flush_text()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lowered = tag.lower()
        if lowered in {"script", "style", "noscript"}:
            self._ignored_depth += 1
            return
        if self._ignored_depth:
            return
        if self._pre_depth:
            if lowered == "pre":
                self._pre_depth += 1
            elif lowered == "br":
                self._code_text.append("\n")
            return
        if lowered == "pre":
            self._flush_heading()
            self._flush_quote()
            self._flush_text()
            self._pre_depth = 1
            self._code_text.clear()
            return
        if lowered == "h4" and _is_img_desc(attrs):
            self._image_alt = ""
            return
        if self._image_alt is not None:
            if lowered == "br":
                self._image_alt += "\n"
            return
        if lowered == "img":
            source = _extract_img_src(attrs)
            if source:
                self._flush_before_media()
                self.parts.append(PostBlock("image", html.unescape(source)))
            return
        if lowered == "blockquote":
            if self._quote_depth == 0:
                self._flush_heading()
                self._flush_text()
                self._quote_text.clear()
            self._quote_depth += 1
            return
        if self._quote_depth:
            if lowered == "br":
                self._quote_text.append("\n")
            elif lowered in _BLOCK_BREAK_TAGS or lowered in _HEADING_TAGS:
                _ensure_newline(self._quote_text)
            return
        if lowered in _HEADING_TAGS:
            self._flush_heading()
            self._flush_text()
            self._heading_tag = lowered
            self._heading_kind = _heading_kind(lowered)
            self._heading_text.clear()
            return
        if self._heading_tag is not None:
            if lowered == "br":
                self._heading_text.append("\n")
            return
        if lowered == "br":
            self._text.append("\n")
        elif lowered in _BLOCK_BREAK_TAGS:
            _ensure_newline(self._text)

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.lower()
        if lowered in {"script", "style", "noscript"}:
            self._ignored_depth = max(0, self._ignored_depth - 1)
            return
        if self._ignored_depth:
            return
        if self._pre_depth:
            if lowered == "pre":
                self._pre_depth -= 1
                if self._pre_depth == 0:
                    self._flush_code()
            return
        if lowered == "h4" and self._image_alt is not None:
            alt = clean_text(self._image_alt)
            self._image_alt = None
            if alt and self.parts and self.parts[-1].kind == "image":
                prev = self.parts[-1]
                self.parts[-1] = PostBlock(prev.kind, prev.value, alt)
            return
        if self._image_alt is not None:
            return
        if self._quote_depth:
            if lowered == "blockquote":
                self._quote_depth -= 1
                if self._quote_depth == 0:
                    self._flush_quote()
            elif lowered in _BLOCK_BREAK_TAGS or lowered in _HEADING_TAGS:
                _ensure_newline(self._quote_text)
            return
        if self._heading_tag is not None:
            if lowered == self._heading_tag:
                self._flush_heading()
            return
        if lowered in _BLOCK_BREAK_TAGS:
            _ensure_newline(self._text)

    def handle_data(self, data: str) -> None:
        if self._ignored_depth:
            return
        if self._pre_depth:
            self._code_text.append(data)
        elif self._image_alt is not None:
            self._image_alt += data
        elif self._quote_depth:
            self._quote_text.append(data)
        elif self._heading_tag is not None:
            self._heading_text.append(data)
        else:
            self._text.append(data)

    def finish(self) -> list[PostBlock]:
        if self._pre_depth:
            self._pre_depth = 0
            self._flush_code()
        if self._heading_tag is not None:
            self._flush_heading()
        if self._quote_depth:
            self._quote_depth = 0
            self._flush_quote()
        self._flush_text()
        return self.parts


def clean_text(value: str) -> str:
    value = html.unescape(value.replace("\xa0", " "))
    value = re.sub(r"[ \t\r\f\v]+", " ", value)
    value = re.sub(r" *\n *", "\n", value)
    value = re.sub(r"\n{3,}", "\n\n", value)
    return value.strip()


def parse_html_blocks(source: str) -> list[PostBlock]:
    parser = _BodyHTMLParser()
    parser.feed(source)
    parser.close()
    return parser.finish()


def parse_html_segments(source: str) -> list[tuple[str, str, str]]:
    return [
        (part.kind if part.kind in {"image", "live"} else "text", part.value, part.extra)
        for part in parse_html_blocks(source)
    ]


def parse_body_blocks(raw_text: object) -> list[PostBlock]:
    if not isinstance(raw_text, str) or not raw_text.strip():
        return []
    try:
        blocks = json.loads(raw_text)
    except (json.JSONDecodeError, TypeError):
        value = clean_text(raw_text)
        return [PostBlock("text", value)] if value else []
    if not isinstance(blocks, list):
        value = clean_text(raw_text)
        return [PostBlock("text", value)] if value else []

    result: list[PostBlock] = []
    seen: set[str] = set()

    def push_text(value: str) -> None:
        value = clean_text(value)
        if not value:
            return
        if result and result[-1].kind == "text":
            result[-1] = PostBlock("text", result[-1].value + "\n" + value)
        else:
            result.append(PostBlock("text", value))

    def push_image(value: str, alt: str = "", live: str = "") -> None:
        value = normalize_media_url(value)
        if not value:
            return
        key = dedup_key(value)
        if key in seen:
            return
        seen.add(key)
        if live:
            result.append(PostBlock("live", value, live))
        else:
            result.append(PostBlock("image", value, clean_text(alt)))

    for block in blocks:
        if not isinstance(block, dict):
            continue
        kind = str(block.get("type") or "")
        if kind == "img":
            image = str(block.get("url") or "").strip()
            live = str(block.get("live_url") or "").strip()
            push_image(image, str(block.get("text") or ""), live)
            continue
        source = str(block.get("text") or "")
        if not source:
            continue
        if kind == "text":
            push_text(source)
            continue
        for part in parse_html_blocks(source):
            if part.kind == "text":
                push_text(part.value)
            elif part.kind == "image":
                push_image(part.value, part.extra)
            elif part.kind == "live":
                push_image(part.value, "", part.extra)
            else:
                result.append(part)

    return result


def blocks_to_segments(blocks: list[PostBlock]) -> list[Segment]:
    segments: list[Segment] = []
    for block in blocks:
        if block.kind == "image":
            segments.append(("image", block.value, block.extra))
            continue
        if block.kind == "live":
            segments.append(("live", block.value, block.extra))
            continue
        if segments and segments[-1][0] == "text":
            segments[-1] = ("text", segments[-1][1] + "\n" + block.value, "")
        else:
            segments.append(("text", block.value, ""))
    return segments


def parse_body_segments(raw_text: object) -> list[Segment]:
    return blocks_to_segments(parse_body_blocks(raw_text))


def normalize_media_url(value: str) -> str:
    value = html.unescape(value).strip()
    if value.startswith("//"):
        value = f"https:{value}"
    elif value.startswith("http://"):
        value = f"https://{value[7:]}"
    if not value.startswith("https://"):
        return ""
    parsed = urlparse(value)
    host = (parsed.hostname or "").lower()
    if host not in {"imgheybox.max-c.com", "imgheybox1.max-c.com", "cdn.max-c.com"} and not host.endswith(".max-c.com"):
        return ""
    return value


def normalize_image_url(value: str) -> str:
    value = normalize_media_url(value)
    if value and "imageMogr2" in value:
        value = value.split("?", 1)[0]
    return value


def dedup_key(value: str) -> str:
    return value.split("?", 1)[0].replace("imgheybox1.max-c.com", "imgheybox.max-c.com")


def is_video_url(value: str) -> bool:
    path = (urlparse(value).path or "").lower()
    return path.endswith((".mp4", ".mov", ".m3u8"))


@dataclass(frozen=True, slots=True)
class PostContent:
    title: str | None
    body_text: str
    segments: list[Segment]
    image_urls: list[str]
    live_entries: list[tuple[str, str]]
    video_url: str | None
    video_cover: str | None
    metrics: list[Metric]
    author_name: str
    author_avatar: str | None
    author_uid: str | None
    author_description: str | None
    timestamp: int | None
    description: str | None = None
    blocks: list[PostBlock] = field(default_factory=list)


def build_post_content(link: dict) -> PostContent:
    raw_blocks = parse_body_blocks(link.get("text"))
    blocks: list[PostBlock] = []
    images: list[str] = []
    lives: list[tuple[str, str]] = []
    seen_images: set[str] = set()
    for block in raw_blocks:
        if block.kind == "live":
            image = normalize_image_url(block.value)
            video = normalize_media_url(block.extra)
            if image and video:
                blocks.append(PostBlock("live", image, video))
                lives.append((video, image))
            continue
        if block.kind == "image":
            image = normalize_image_url(block.value)
            key = dedup_key(image)
            if not image or key in seen_images:
                continue
            seen_images.add(key)
            blocks.append(PostBlock("image", image, block.extra))
            images.append(image)
            continue
        blocks.append(block)

    segments = blocks_to_segments(blocks)
    body_parts = [value for kind, value, _ in segments if kind == "text"]

    video_url = normalize_media_url(str(link.get("video_url") or ""))
    if not video_url or not link.get("has_video"):
        video_url = None
    video_cover = normalize_media_url(str(link.get("video_thumb") or ""))
    user = link.get("user") if isinstance(link.get("user"), dict) else {}
    title = clean_text(str(link.get("title") or "")) or None
    description = clean_text(str(link.get("description") or "")) or None
    metrics = [
        Metric(label=label, value=format_num(value))
        for label, value in (
            ("浏览", _number(link.get("click"))),
            ("点赞", _number(link.get("link_award_num"))),
            ("评论", _number(link.get("comment_num"))),
            ("收藏", _number(link.get("favour_count"))),
            ("分享", _number(link.get("forward_num"))),
        )
    ]
    battery = link.get("battery")
    if isinstance(battery, dict) and _number(battery.get("count")):
        metrics.append(Metric(label="电池", value=format_num(_number(battery.get("count")))))
    return PostContent(
        title=title,
        body_text="\n".join(body_parts).strip(),
        segments=segments,
        image_urls=images,
        live_entries=lives,
        video_url=video_url,
        video_cover=video_cover,
        metrics=metrics,
        author_name=clean_text(str(user.get("username") or user.get("nickname") or "")) or "小黑盒用户",
        author_avatar=normalize_media_url(str(user.get("avatar") or "")) or None,
        author_uid=str(user.get("userid") or "") or None,
        author_description=None,
        timestamp=_number(link.get("create_at")) or None,
        description=description,
        blocks=blocks,
    )


def _number(value: object) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def select_video_urls(game: dict, html_text: str, mode: str) -> list[tuple[str, str | None]]:
    if mode == "none":
        return []
    cover = normalize_media_url(str(game.get("video_thumb") or "")) or None
    candidates: list[str] = []
    direct = normalize_media_url(str(game.get("video_url") or ""))
    if direct:
        candidates.append(direct)
    candidates.extend(
        normalize_media_url(item)
        for item in re.findall(
            r'https?://[^"\'\s<>]+\.(?:m3u8|mp4|mov)(?:\?[^"\'\s<>]*)?',
            html_text,
            re.I,
        )
    )
    output: list[tuple[str, str | None]] = []
    seen: set[str] = set()
    for value in candidates:
        if not value or value in seen or not is_video_url(value):
            continue
        seen.add(value)
        output.append((value, cover))
        if mode != "all":
            break
    return output
