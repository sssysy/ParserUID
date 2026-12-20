from __future__ import annotations

import re
import html
from typing import Literal
from datetime import datetime
from zoneinfo import ZoneInfo
from dataclasses import field, dataclass
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse
from collections.abc import Sequence

from ...render.models import QuoteTone

Segment = tuple[Literal["text", "image"], str]
BlockKind = Literal["text", "heading1", "heading2", "heading3", "quote", "code", "table", "image"]
HeadingKind = Literal["heading1", "heading2", "heading3"]

_SPACE_RE = re.compile(r"[ \t\r\f\v]+")
_BLANK_LINE_RE = re.compile(r"\n{3,}")
_NGA_TIMEZONE = ZoneInfo("Asia/Shanghai")
_TABLE_MAX_COLS = 6
_TABLE_MAX_ROWS = 12
_TABLE_MAX_CELL_CHARS = 48
_IMAGE_EXTENSIONS = {
    ".avif",
    ".bmp",
    ".gif",
    ".jpeg",
    ".jpg",
    ".png",
    ".webp",
}
_IMAGE_HOSTS = {
    "img.nga.cn",
    "img.nga.178.com",
    "img.ngabbs.com",
    "nga.178.com",
    "bbs.nga.cn",
}
_IGNORED_TAGS = frozenset({"script", "style", "noscript", "template"})
_HEADING_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_BLOCK_BREAK_TAGS = frozenset(
    {
        "address",
        "article",
        "aside",
        "dd",
        "div",
        "dl",
        "dt",
        "figure",
        "footer",
        "header",
        "hr",
        "li",
        "main",
        "ol",
        "p",
        "section",
        "ul",
    }
)
_HTML_TAG_HINT_RE = re.compile(
    r"</?(?:p|div|br|span|img|a|h[1-6]|blockquote|pre|code|figure|figcaption|"
    r"table|thead|tbody|tfoot|tr|th|td|ul|ol|li|strong|em|b|i|u|s|font|hr|"
    r"section|article|aside|header|footer|main|dl|dt|dd|script|style|noscript)\b",
    re.IGNORECASE,
)
_BBCODE_BLOCK_OPEN_RE = re.compile(
    r"\[(img|h|quote|code|collapse|list|table)(?:=([^\]]*))?\]",
    re.IGNORECASE,
)
_BBCODE_TABLE_ROW_RE = re.compile(
    r"\[tr(?:\b[^\]]*|=[^\]]*)?\](.*?)\[/tr\]",
    re.IGNORECASE | re.DOTALL,
)
_BBCODE_TABLE_CELL_RE = re.compile(
    r"\[(td|th)(?:\d+|[\s=][^\]]*)?\](.*?)\[/\1\]",
    re.IGNORECASE | re.DOTALL,
)


@dataclass(frozen=True, slots=True)
class PostBlock:
    kind: BlockKind
    value: str = ""
    extra: str = ""
    tone: QuoteTone = "neutral"
    headers: tuple[str, ...] = ()
    rows: tuple[tuple[str, ...], ...] = ()
    truncated_rows: int = 0


def clean_text(value: str) -> str:
    value = html.unescape(value.replace("\xa0", " "))
    value = _SPACE_RE.sub(" ", value)
    value = re.sub(r" *\n *", "\n", value)
    value = _BLANK_LINE_RE.sub("\n\n", value)
    return value.strip()


def _clean_code(value: str) -> str:
    text = html.unescape(value.replace("\xa0", " "))
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


def _ensure_newline(buffer: list[str]) -> None:
    if buffer and not "".join(buffer).rstrip(" \t\r\f\v").endswith("\n"):
        buffer.append("\n")


def _heading_kind(tag: str) -> HeadingKind:
    if tag == "h1":
        return "heading1"
    if tag == "h2":
        return "heading2"
    return "heading3"


def _attr_value(attrs: list[tuple[str, str | None]], name: str) -> str:
    for key, value in attrs:
        if key.lower() == name and value:
            return value.strip()
    return ""


def _extract_code_language(attrs: list[tuple[str, str | None]]) -> str:
    class_attr = _attr_value(attrs, "class")
    for token in class_attr.split():
        lowered = token.lower()
        for prefix in ("language-", "lang-"):
            if lowered.startswith(prefix) and len(token) > len(prefix):
                return token[len(prefix) :]
    return ""


def _truncate_cell(text: str) -> str:
    compact = re.sub(r"\s*\n\s*", " ", clean_text(text)).strip()
    if len(compact) <= _TABLE_MAX_CELL_CHARS:
        return compact
    return compact[: _TABLE_MAX_CELL_CHARS - 1].rstrip() + "…"


def _build_table_block(tagged_rows: Sequence[tuple[bool, Sequence[str]]]) -> PostBlock | None:
    cleaned_rows: list[tuple[bool, list[str]]] = []
    for is_header, raw_cells in tagged_rows:
        cells = [_truncate_cell(cell) for cell in raw_cells[:_TABLE_MAX_COLS]]
        if any(cells):
            cleaned_rows.append((is_header, cells))
    if not cleaned_rows:
        return None

    col_count = max(len(cells) for _, cells in cleaned_rows)
    normalized: list[tuple[bool, tuple[str, ...]]] = [
        (is_header, tuple(cells + [""] * (col_count - len(cells)))) for is_header, cells in cleaned_rows
    ]

    headers: tuple[str, ...] = ()
    data_start = 0
    if normalized[0][0] or len(normalized) >= 2:
        headers = normalized[0][1]
        data_start = 1

    data_rows = tuple(cells for _, cells in normalized[data_start:])
    if not headers and not data_rows:
        return None

    visible_rows = data_rows[:_TABLE_MAX_ROWS]
    truncated_rows = max(0, len(data_rows) - _TABLE_MAX_ROWS)
    return PostBlock(
        kind="table",
        headers=headers,
        rows=visible_rows,
        truncated_rows=truncated_rows,
    )


def normalize_image_url(value: str, base_url: str) -> str:
    value = html.unescape(value).strip().strip("\"'")
    if not value or value.startswith(("data:", "javascript:")):
        return ""
    if value.startswith("//"):
        value = f"https:{value}"
    if value.startswith(("./", "../")):
        value = urljoin("https://img.nga.cn/attachments/", value)
    elif not value.startswith(("http://", "https://")):
        value = urljoin("https://img.nga.cn/attachments/", value.lstrip("/"))
    else:
        value = urljoin(base_url, value)
    parsed = urlparse(value)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in {"http", "https"} or not host:
        return ""
    if host not in _IMAGE_HOSTS and not host.endswith(".nga.cn"):
        return ""
    path = (parsed.path or "").lower()
    if path.endswith(tuple(_IMAGE_EXTENSIONS)):
        return value
    if "/attachments/" in path:
        return value
    return ""


def _source_from_attrs(attrs: list[tuple[str, str | None]]) -> str:
    values = {key.lower(): value or "" for key, value in attrs}
    for key in (
        "data-src",
        "data-original",
        "data-actualsrc",
        "data-lazyload",
        "src",
    ):
        value = values.get(key, "").strip()
        if value:
            return value
    return ""


class _NGABodyParser(HTMLParser):
    def __init__(self, base_url: str, *, preserve_raw_text: bool = False) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self._preserve_raw_text = preserve_raw_text
        self.blocks: list[PostBlock] = []
        self._text: list[str] = []
        self._after_block_break = False
        self._after_br = False
        self._ignored = 0
        self._seen_images: set[str] = set()

        self._heading_tag: str | None = None
        self._heading_kind: HeadingKind | None = None
        self._heading_text: list[str] = []

        self._quote_depth = 0
        self._quote_text: list[str] = []
        self._quote_after_block_break = False
        self._quote_after_br = False

        self._pre_depth = 0
        self._code_text: list[str] = []
        self._code_lang = ""

        self._figcaption_depth = 0
        self._figcaption_text: list[str] = []

        self._table_depth = 0
        self._table_rows: list[tuple[bool, list[str]]] = []
        self._in_thead = False
        self._in_tr = False
        self._current_row: list[str] = []
        self._current_row_all_th = True
        self._current_row_has_cell = False
        self._in_cell = False
        self._cell_text: list[str] = []

    def _flush_text(self) -> None:
        raw = "".join(self._text)
        self._text.clear()
        self._after_block_break = False
        self._after_br = False
        if self._preserve_raw_text:
            value = raw.strip("\n") if raw.strip() else ""
        else:
            value = clean_text(raw)
        if not value:
            return
        if self.blocks and self.blocks[-1].kind == "text":
            self.blocks[-1] = PostBlock("text", f"{self.blocks[-1].value}\n{value}")
        else:
            self.blocks.append(PostBlock("text", value))

    def _flush_heading(self, *, reset: bool = True) -> None:
        value = clean_text("".join(self._heading_text))
        kind = self._heading_kind
        self._heading_text.clear()
        if reset:
            self._heading_tag = None
            self._heading_kind = None
        if value and kind is not None:
            self.blocks.append(PostBlock(kind, value))

    def _flush_quote(self) -> None:
        value = clean_text("".join(self._quote_text))
        self._quote_text.clear()
        self._quote_after_block_break = False
        self._quote_after_br = False
        if value:
            self.blocks.append(PostBlock("quote", value))

    def _flush_code(self) -> None:
        value = _clean_code("".join(self._code_text))
        lang = self._code_lang
        self._code_text.clear()
        self._code_lang = ""
        if value.strip():
            self.blocks.append(PostBlock("code", value, extra=lang))

    def _close_table_cell(self) -> None:
        if not self._in_cell:
            return
        self._current_row.append("".join(self._cell_text))
        self._cell_text.clear()
        self._in_cell = False

    def _close_table_row(self) -> None:
        self._close_table_cell()
        if not self._in_tr:
            return
        if self._current_row:
            is_header = self._in_thead or (self._current_row_has_cell and self._current_row_all_th)
            self._table_rows.append((is_header, list(self._current_row)))
        self._current_row.clear()
        self._in_tr = False
        self._current_row_all_th = True
        self._current_row_has_cell = False

    def _flush_table(self) -> None:
        self._close_table_row()
        table_block = _build_table_block(self._table_rows)
        self._table_rows.clear()
        self._in_thead = False
        if table_block is not None:
            self.blocks.append(table_block)

    def _flush_before_media(self) -> None:
        if self._heading_tag is not None:
            self._flush_heading(reset=False)
        elif self._quote_depth:
            self._flush_quote()
        else:
            self._flush_text()

    def _push_image(self, value: str) -> None:
        value = normalize_image_url(value, self.base_url)
        if not value:
            return
        key = value.split("?", 1)[0]
        if key in self._seen_images:
            return
        self._seen_images.add(key)
        self._flush_before_media()
        self.blocks.append(PostBlock("image", value))

    def _append_body_data(self, data: str) -> None:
        if self._after_block_break and not data.strip():
            return
        if self._after_br:
            if data.startswith("\r\n"):
                data = data[2:]
            elif data.startswith("\n"):
                data = data[1:]
            if not data:
                return
            self._after_br = False
        if data.strip():
            self._after_block_break = False
        self._text.append(data)

    def _append_quote_data(self, data: str) -> None:
        if self._quote_after_block_break and not data.strip():
            return
        if self._quote_after_br:
            if data.startswith("\r\n"):
                data = data[2:]
            elif data.startswith("\n"):
                data = data[1:]
            if not data:
                return
            self._quote_after_br = False
        if data.strip():
            self._quote_after_block_break = False
        self._quote_text.append(data)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lowered = tag.lower()
        if lowered in _IGNORED_TAGS:
            self._ignored += 1
            return
        if self._ignored:
            return

        if self._pre_depth:
            if lowered == "pre":
                self._pre_depth += 1
            elif lowered == "br":
                self._code_text.append("\n")
            elif lowered == "code" and not self._code_lang:
                self._code_lang = _extract_code_language(attrs)
            return

        if self._table_depth:
            if lowered == "table":
                self._table_depth += 1
            elif self._table_depth == 1:
                if lowered == "thead":
                    self._in_thead = True
                elif lowered == "tr":
                    self._close_table_row()
                    self._in_tr = True
                    self._current_row = []
                    self._current_row_all_th = True
                    self._current_row_has_cell = False
                elif lowered in {"th", "td"}:
                    if not self._in_tr:
                        self._in_tr = True
                    self._close_table_cell()
                    self._in_cell = True
                    self._current_row_has_cell = True
                    if lowered == "td":
                        self._current_row_all_th = False
                elif lowered == "br" and self._in_cell:
                    self._cell_text.append(" ")
            return

        if self._figcaption_depth:
            if lowered == "figcaption":
                self._figcaption_depth += 1
            elif lowered == "br":
                self._figcaption_text.append("\n")
            return

        if lowered == "pre":
            self._flush_heading()
            self._flush_quote()
            self._flush_text()
            self._pre_depth = 1
            self._code_text.clear()
            self._code_lang = _extract_code_language(attrs)
            return

        if lowered == "table":
            self._flush_heading()
            self._flush_quote()
            self._flush_text()
            self._table_depth = 1
            self._table_rows.clear()
            self._in_thead = False
            self._in_tr = False
            self._in_cell = False
            return

        if lowered == "figcaption":
            self._flush_heading()
            self._flush_quote()
            self._flush_text()
            self._figcaption_depth = 1
            self._figcaption_text.clear()
            return

        if lowered == "img":
            self._push_image(_source_from_attrs(attrs))
            return

        if lowered == "a":
            href = _attr_value(attrs, "href")
            if href and any(ext in (urlparse(href).path or "").lower() for ext in _IMAGE_EXTENSIONS):
                self._push_image(href)
            return

        if lowered == "blockquote":
            if self._quote_depth == 0:
                self._flush_heading()
                self._flush_text()
                self._quote_text.clear()
                self._quote_after_block_break = False
                self._quote_after_br = False
            else:
                _ensure_newline(self._quote_text)
                self._quote_after_block_break = True
                self._quote_after_br = False
            self._quote_depth += 1
            return

        if self._quote_depth:
            if lowered == "br":
                self._quote_text.append("\n")
                self._quote_after_br = True
                self._quote_after_block_break = False
            elif lowered in _BLOCK_BREAK_TAGS or lowered in _HEADING_TAGS:
                _ensure_newline(self._quote_text)
                self._quote_after_block_break = True
                self._quote_after_br = False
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
            self._after_br = True
            self._after_block_break = False
        elif lowered in _BLOCK_BREAK_TAGS:
            _ensure_newline(self._text)
            self._after_block_break = True
            self._after_br = False

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.lower()
        if lowered in _IGNORED_TAGS:
            self._ignored = max(0, self._ignored - 1)
            return
        if self._ignored:
            return

        if self._pre_depth:
            if lowered == "pre":
                self._pre_depth -= 1
                if self._pre_depth == 0:
                    self._flush_code()
            return

        if self._table_depth:
            if lowered == "table":
                self._table_depth -= 1
                if self._table_depth == 0:
                    self._flush_table()
            elif self._table_depth == 1:
                if lowered == "thead":
                    self._in_thead = False
                elif lowered in {"th", "td"}:
                    self._close_table_cell()
                elif lowered == "tr":
                    self._close_table_row()
            return

        if self._figcaption_depth:
            if lowered == "figcaption":
                self._figcaption_depth -= 1
                if self._figcaption_depth == 0:
                    caption = clean_text("".join(self._figcaption_text))
                    self._figcaption_text.clear()
                    if caption and self.blocks and self.blocks[-1].kind == "image":
                        prev = self.blocks[-1]
                        self.blocks[-1] = PostBlock("image", prev.value, extra=caption)
            return

        if self._quote_depth:
            if lowered == "blockquote":
                self._quote_depth -= 1
                if self._quote_depth == 0:
                    self._flush_quote()
                else:
                    _ensure_newline(self._quote_text)
                    self._quote_after_block_break = True
                    self._quote_after_br = False
            elif lowered in _BLOCK_BREAK_TAGS or lowered in _HEADING_TAGS:
                _ensure_newline(self._quote_text)
                self._quote_after_block_break = True
                self._quote_after_br = False
            return

        if self._heading_tag is not None:
            if lowered == self._heading_tag:
                self._flush_heading()
            return

        if lowered in _BLOCK_BREAK_TAGS:
            _ensure_newline(self._text)
            self._after_block_break = True
            self._after_br = False

    def handle_data(self, data: str) -> None:
        if self._ignored:
            return
        if self._pre_depth:
            self._code_text.append(data)
        elif self._table_depth:
            if self._in_cell:
                self._cell_text.append(data)
        elif self._figcaption_depth:
            self._figcaption_text.append(data)
        elif self._quote_depth:
            self._append_quote_data(data)
        elif self._heading_tag is not None:
            self._heading_text.append(data)
        else:
            self._append_body_data(data)

    def finish(self) -> list[PostBlock]:
        if self._pre_depth:
            self._pre_depth = 0
            self._flush_code()
        if self._table_depth:
            self._table_depth = 0
            self._flush_table()
        if self._figcaption_depth:
            self._figcaption_depth = 0
            self._figcaption_text.clear()
        if self._heading_tag is not None:
            self._flush_heading()
        if self._quote_depth:
            self._quote_depth = 0
            self._flush_quote()
        self._flush_text()
        return self.blocks


def _parse_html_blocks_internal(source: str, base_url: str, *, preserve_raw_text: bool) -> list[PostBlock]:
    parser = _NGABodyParser(base_url, preserve_raw_text=preserve_raw_text)
    parser.feed(source)
    parser.close()
    return parser.finish()


def parse_html_blocks(source: str, base_url: str) -> list[PostBlock]:
    return _merge_blocks(_parse_html_blocks_internal(source, base_url, preserve_raw_text=False))


def parse_html_segments(source: str, base_url: str) -> list[Segment]:
    return blocks_to_segments(parse_html_blocks(source, base_url))


def _find_matching_bbcode_end(source: str, tag: str, content_start: int) -> tuple[int, int] | None:
    if tag in {"code", "img"}:
        close_match = re.search(rf"\[/{re.escape(tag)}\]", source[content_start:], re.IGNORECASE)
        if not close_match:
            return None
        return content_start + close_match.start(), content_start + close_match.end()

    token_re = re.compile(
        rf"\[(?P<close>/)?{re.escape(tag)}(?:=[^\]]*)?\]",
        re.IGNORECASE,
    )
    depth = 1
    for match in token_re.finditer(source, content_start):
        if match.group("close"):
            depth -= 1
            if depth == 0:
                return match.start(), match.end()
        else:
            depth += 1
    return None


def _clean_inline_bbcode(source: str) -> str:
    text = re.sub(r"\[br\s*/?\]", "\n", source, flags=re.IGNORECASE)
    text = re.sub(r"\[pid(?:=[^\]]*)?\]\s*Reply\s*\[/pid\]", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\[url=[^\]]*\](.*?)\[/url\]", r"\1", text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"\[url\](.*?)\[/url\]", r"\1", text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"\[(?:uid|pid|tid)=[^\]]*\](.*?)\[/(?:uid|pid|tid)\]", r"\1", text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"\[s:[^\[\]]+\]", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\[/?[a-zA-Z][a-zA-Z0-9_-]*(?:=[^\[\]]*|\s+[^\[\]]*)?\]", "", text)
    return text


def _extract_images_from_bbcode(source: str, base_url: str) -> tuple[str, list[str]]:
    images: list[str] = []

    def _replace(match: re.Match[str]) -> str:
        url = normalize_image_url(match.group(1), base_url)
        if url:
            images.append(url)
        return "\n"

    stripped = re.sub(
        r"\[img(?:=[^\]]*)?\](.*?)\[/img\]",
        _replace,
        source,
        flags=re.IGNORECASE | re.DOTALL,
    )
    return stripped, images


def _format_bbcode_list(inner: str) -> str:
    body = re.sub(r"\[/\*\]", "", inner, flags=re.IGNORECASE)
    parts = re.split(r"\[\*\]", body)
    lines: list[str] = []
    for index, part in enumerate(parts):
        item = clean_text(_clean_inline_bbcode(part))
        if not item:
            continue
        item = re.sub(r"\n+", "\n  ", item)
        if index == 0 and "[*]" in body:
            lines.append(item)
        else:
            lines.append(f"- {item}")
    return "\n".join(lines)


def _format_bbcode_quote_body(inner: str, base_url: str) -> tuple[str, list[str]]:
    stripped, images = _extract_images_from_bbcode(inner, base_url)
    # 嵌套 quote/collapse 边界转为单换行，list 转为紧凑列表，再剥离行内标签
    stripped = re.sub(
        r"\s*\[list(?:=[^\]]*)?\](.*?)\[/list\]\s*",
        lambda m: f"\n{_format_bbcode_list(m.group(1))}\n",
        stripped,
        flags=re.IGNORECASE | re.DOTALL,
    )
    stripped = re.sub(r"\s*\[/?(?:quote|collapse|h)(?:=[^\]]*)?\]\s*", "\n", stripped, flags=re.IGNORECASE)
    return clean_text(_clean_inline_bbcode(stripped)), images


def _parse_bbcode_table(inner: str) -> PostBlock | None:
    tagged_rows: list[tuple[bool, list[str]]] = []
    for row_match in _BBCODE_TABLE_ROW_RE.finditer(inner):
        row_body = row_match.group(1)
        cells: list[str] = []
        all_th = True
        for cell_match in _BBCODE_TABLE_CELL_RE.finditer(row_body):
            tag = cell_match.group(1).lower()
            if tag == "td":
                all_th = False
            cells.append(_clean_inline_bbcode(cell_match.group(2)))
        if cells:
            tagged_rows.append((all_th, cells))
    return _build_table_block(tagged_rows)


def parse_bbcode_blocks(source: str, base_url: str) -> list[PostBlock]:
    text = html.unescape(source.replace("\xa0", " "))
    blocks: list[PostBlock] = []
    cursor = 0
    length = len(text)

    def push_plain(chunk: str) -> None:
        cleaned = clean_text(_clean_inline_bbcode(chunk))
        if cleaned:
            blocks.append(PostBlock("text", cleaned))

    while cursor < length:
        match = _BBCODE_BLOCK_OPEN_RE.search(text, cursor)
        if not match:
            push_plain(text[cursor:])
            break

        if match.start() > cursor:
            push_plain(text[cursor : match.start()])

        tag = match.group(1).lower()
        arg = (match.group(2) or "").strip()
        end_span = _find_matching_bbcode_end(text, tag, match.end())
        if end_span is None:
            cursor = match.end()
            continue

        close_start, close_end = end_span
        inner = text[match.end() : close_start]
        cursor = close_end

        if tag == "img":
            image_url = normalize_image_url(inner, base_url)
            if image_url:
                blocks.append(PostBlock("image", image_url))
        elif tag == "h":
            heading = clean_text(_clean_inline_bbcode(inner))
            if heading:
                blocks.append(PostBlock("heading2", heading))
        elif tag == "code":
            code_value = _clean_code(inner)
            if code_value.strip():
                blocks.append(PostBlock("code", code_value, extra=arg))
        elif tag == "quote":
            quote_text, embedded_images = _format_bbcode_quote_body(inner, base_url)
            if quote_text:
                blocks.append(PostBlock("quote", quote_text))
            for img_url in embedded_images:
                blocks.append(PostBlock("image", img_url))
        elif tag == "collapse":
            label = clean_text(_clean_inline_bbcode(arg)) or "折叠内容"
            collapse_text, embedded_images = _format_bbcode_quote_body(inner, base_url)
            if collapse_text:
                blocks.append(PostBlock("quote", collapse_text, extra=label, tone="note"))
            for img_url in embedded_images:
                blocks.append(PostBlock("image", img_url))
        elif tag == "list":
            stripped_list, embedded_images = _extract_images_from_bbcode(inner, base_url)
            list_text = _format_bbcode_list(stripped_list)
            if list_text:
                blocks.append(PostBlock("text", list_text))
            for img_url in embedded_images:
                blocks.append(PostBlock("image", img_url))
        elif tag == "table":
            table_block = _parse_bbcode_table(inner)
            if table_block is not None:
                blocks.append(table_block)

    return _merge_blocks(blocks)


def parse_bbcode_segments(source: str, base_url: str) -> list[Segment]:
    return blocks_to_segments(parse_bbcode_blocks(source, base_url))


def _merge_blocks(blocks: Sequence[PostBlock]) -> list[PostBlock]:
    merged: list[PostBlock] = []
    seen_images: set[str] = set()
    for block in blocks:
        if block.kind == "image":
            if not block.value:
                continue
            key = block.value.split("?", 1)[0]
            if key in seen_images:
                continue
            seen_images.add(key)
            merged.append(block)
            continue
        if block.kind == "text":
            if not block.value:
                continue
            if merged and merged[-1].kind == "text":
                merged[-1] = PostBlock("text", f"{merged[-1].value}\n{block.value}")
            else:
                merged.append(block)
            continue
        if block.kind == "table":
            if block.headers or block.rows:
                merged.append(block)
            continue
        if block.value or block.extra:
            merged.append(block)
    return merged


def _block_to_plain_text(block: PostBlock) -> str:
    if block.kind == "table":
        lines: list[str] = []
        if block.headers:
            lines.append(" | ".join(block.headers))
        for row in block.rows:
            lines.append(" | ".join(row))
        if block.truncated_rows > 0:
            lines.append(f"… 其余 {block.truncated_rows} 行已省略")
        return "\n".join(lines).strip()
    if block.kind == "quote" and block.extra:
        if block.value:
            return f"【{block.extra}】\n{block.value}"
        return f"【{block.extra}】"
    return block.value


def blocks_to_segments(blocks: Sequence[PostBlock]) -> list[Segment]:
    segments: list[Segment] = []
    seen_images: set[str] = set()
    for block in blocks:
        if block.kind == "image":
            if not block.value:
                continue
            key = block.value.split("?", 1)[0]
            if key in seen_images:
                continue
            seen_images.add(key)
            segments.append(("image", block.value))
            continue
        text = _block_to_plain_text(block)
        if not text:
            continue
        if segments and segments[-1][0] == "text":
            segments[-1] = ("text", f"{segments[-1][1]}\n{text}")
        else:
            segments.append(("text", text))
    return segments


def extract_blocks(raw_content: str, base_url: str) -> list[PostBlock]:
    value = raw_content.strip()
    if not value:
        return []
    if _HTML_TAG_HINT_RE.search(value):
        html_blocks = _parse_html_blocks_internal(value, base_url, preserve_raw_text=True)
        if html_blocks:
            expanded: list[PostBlock] = []
            for block in html_blocks:
                if block.kind == "text":
                    expanded.extend(parse_bbcode_blocks(block.value, base_url))
                else:
                    expanded.append(block)
            return _merge_blocks(expanded)
    return parse_bbcode_blocks(value, base_url)


def extract_segments(raw_content: str, base_url: str) -> list[Segment]:
    return blocks_to_segments(extract_blocks(raw_content, base_url))


@dataclass(slots=True)
class NgaPost:
    title: str | None
    author: str | None
    author_uid: str | None
    timestamp: int | None
    segments: list[Segment]
    floor_label: str | None = None
    body_text: str = field(default="")
    blocks: list[PostBlock] = field(default_factory=list)
    image_urls: list[str] = field(default_factory=list)


def _find_tag_by_id(source: str, element_id: str) -> str | None:
    open_re = re.compile(
        rf"<(?P<tag>[a-z][a-z0-9]*)\b[^>]*\bid\s*=\s*['\"]{re.escape(element_id)}['\"][^>]*>",
        flags=re.IGNORECASE | re.DOTALL,
    )
    open_match = open_re.search(source)
    if not open_match:
        return None
    if open_match.group(0).rstrip().endswith("/>"):
        return open_match.group(0)

    tag_name = open_match.group("tag")
    token_re = re.compile(
        rf"<(?P<close>/)?{re.escape(tag_name)}\b[^>]*>",
        flags=re.IGNORECASE | re.DOTALL,
    )
    depth = 1
    for match in token_re.finditer(source, open_match.end()):
        token = match.group(0)
        if match.group("close"):
            depth -= 1
            if depth == 0:
                return source[open_match.start() : match.end()]
        elif not token.rstrip().endswith("/>"):
            depth += 1
    return None


def _tag_text(fragment: str) -> str:
    value = re.sub(r"<br\s*/?>", "\n", fragment, flags=re.IGNORECASE)
    value = re.sub(r"<[^>]+>", "", value)
    return clean_text(html.unescape(value))


def _parse_timestamp(value: str) -> int | None:
    value = clean_text(value)
    value = re.sub(r"\s+", " ", value)
    for pattern, fmt in (
        (r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2})", "%Y-%m-%d %H:%M"),
        (r"(\d{4}-\d{2}-\d{2})", "%Y-%m-%d"),
        (r"(\d{4}/\d{2}/\d{2} \d{2}:\d{2})", "%Y/%m/%d %H:%M"),
        (r"(\d{4}/\d{2}/\d{2})", "%Y/%m/%d"),
    ):
        match = re.search(pattern, value)
        if not match:
            continue
        try:
            parsed = datetime.strptime(match.group(1), fmt)
            return int(parsed.replace(tzinfo=_NGA_TIMEZONE).timestamp())
        except ValueError:
            continue
    return None


def parse_post_html(
    source: str,
    *,
    page_url: str,
    pid: str | None = None,
) -> NgaPost:
    title_tag = _find_tag_by_id(source, "postsubject0")
    content_tag = _find_tag_by_id(source, "postcontent0")
    author_tag = _find_tag_by_id(source, "postauthor0")
    date_tag = _find_tag_by_id(source, "postdate0")

    title = _tag_text(title_tag) if title_tag else None
    title = re.sub(r"^\[[^\]]+\]\s*", "", title or "").strip() or None

    body = ""
    if content_tag:
        match = re.search(r">(?P<body>.*)</[a-z][^>]*>$", content_tag, re.DOTALL)
        body = match.group("body") if match else content_tag
    blocks = extract_blocks(body, page_url)
    segments = blocks_to_segments(blocks)
    image_urls = [block.value for block in blocks if block.kind == "image"]

    author = None
    author_uid = None
    if author_tag:
        author_link = re.search(r"href\s*=\s*(['\"])(.*?)\1", author_tag, re.I | re.S)
        if author_link:
            uid_match = re.search(r"[?&]uid=(\d+)", author_link.group(2))
            if uid_match:
                author_uid = uid_match.group(1)
        author = _tag_text(author_tag)
        if not author or author.startswith(("UID", "用户")):
            author = None
    if author is None and author_uid:
        author_match = re.search(
            rf"[\"']?{re.escape(author_uid)}[\"']?\s*:\s*\{{[^{{}}]*?"
            rf"[\"']username[\"']\s*:\s*[\"']([^\"']+)",
            source,
            re.DOTALL,
        )
        if author_match:
            author = html.unescape(author_match.group(1)).strip() or None

    timestamp = _parse_timestamp(_tag_text(date_tag)) if date_tag else None
    floor_label = None
    if pid:
        floor_match = re.search(
            r"id\s*=\s*['\"]post(\d+)['\"]",
            source,
            re.IGNORECASE,
        )
        if floor_match:
            floor_label = f"楼层 {floor_match.group(1)}"

    return NgaPost(
        title=title,
        author=author,
        author_uid=author_uid,
        timestamp=timestamp,
        segments=segments,
        floor_label=floor_label,
        body_text=_segments_text(segments),
        blocks=blocks,
        image_urls=image_urls,
    )


def _segments_text(segments: list[Segment]) -> str:
    return "\n".join(value for kind, value in segments if kind == "text")


def extract_guest_js(source: str) -> str | None:
    patterns = (
        r"document\.cookie\s*=\s*['\"]guestJs=([^;'\"]+)",
        r"guestJs=([^;'\"]+)",
    )
    for pattern in patterns:
        match = re.search(pattern, source, re.IGNORECASE)
        if match:
            value = match.group(1).strip()
            if value and not value.startswith("document"):
                return value
    return None


def is_blocked_page(source: str) -> bool:
    return "访客不能直接访问" in source
