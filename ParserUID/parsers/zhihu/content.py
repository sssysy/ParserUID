from __future__ import annotations

import re
import html
from urllib.parse import unquote, urljoin, parse_qs, urlparse

from bs4 import Tag, BeautifulSoup
from bs4.element import NavigableString

from ...core.models import ContentItem, TextContent

_BLOCK_TAGS = frozenset(
    {
        "address",
        "article",
        "aside",
        "blockquote",
        "div",
        "figcaption",
        "figure",
        "footer",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "hr",
        "li",
        "main",
        "ol",
        "p",
        "pre",
        "section",
        "table",
        "tbody",
        "td",
        "tfoot",
        "th",
        "thead",
        "tr",
        "ul",
    }
)
_SKIP_TAGS = frozenset({"audio", "iframe", "noscript", "script", "style", "svg", "video", "source"})
_VIDEO_MARKERS = (
    "video.zhihu.com",
    "/playback/",
    "/playlist.m3u8",
    "/stream/",
    ".vod.",
)
_IMAGE_HOSTS = ("zhimg.com",)


def clean_text(value: object, *, keep_newlines: bool = True) -> str:
    if value is None:
        return ""
    text = html.unescape(str(value))
    text = text.replace("\xa0", " ").replace("\u3000", " ")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t\f\v]+", " ", text)
    if keep_newlines:
        text = re.sub(r" *\n *", "\n", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
    else:
        text = re.sub(r"\s+", " ", text)
    return text.strip()


def normalize_url(value: object, page_url: str | None = None) -> str:
    if value is None:
        return ""
    text = html.unescape(str(value)).strip().strip("\"'")
    text = text.replace("\\u002F", "/").replace("\\/", "/")
    text = text.rstrip(".,);")
    if not text or text.startswith(("data:", "blob:")):
        return ""
    if text.startswith("//"):
        text = f"https:{text}"
    elif page_url and not re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", text):
        text = urljoin(page_url, text)
    if not text.startswith(("http://", "https://")):
        return ""
    return text


def looks_like_image_url(url: str) -> bool:
    lowered = url.lower()
    if re.search(r"\.(mp4|m4v|mov|webm|m3u8)(?:$|[?#])", lowered):
        return False
    if re.search(r"\.(jpg|jpeg|png|webp|gif|bmp|avif)(?:$|[?#])", lowered):
        return True
    return any(host in lowered for host in _IMAGE_HOSTS)


def looks_like_video_url(url: str) -> bool:
    lowered = url.lower()
    if looks_like_image_url(lowered):
        return False
    if re.search(r"\.(mp4|m4v|mov|webm|m3u8)(?:$|[?#])", lowered):
        return True
    return any(marker in lowered for marker in _VIDEO_MARKERS)


def media_key(url: str) -> str:
    normalized = normalize_url(url)
    if not normalized:
        return ""
    value = normalized.split("#", 1)[0]
    if looks_like_image_url(value) or looks_like_video_url(value):
        value = value.split("?", 1)[0]
    return value.replace("http://", "https://")


def _iter_attr_strings(value: object):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _iter_attr_strings(item)
    elif isinstance(value, (list, tuple, set)):
        for item in value:
            yield from _iter_attr_strings(item)


def extract_image_url(tag: Tag, page_url: str) -> str | None:
    values = [
        tag.get("data-original"),
        tag.get("data-actualsrc"),
        tag.get("data-src"),
        tag.get("data-default-watermark-src"),
        tag.get("src"),
        tag.get("srcset"),
    ]
    for value in values:
        for raw in _iter_attr_strings(value):
            candidates = re.findall(r"https?://[^\s,'\"<>]+|//[^\s,'\"<>]+", raw)
            if not candidates and raw:
                candidates = [raw.split()[0]]
            for candidate in candidates:
                normalized = normalize_url(candidate, page_url)
                if normalized and looks_like_image_url(normalized):
                    return normalized
    for raw in _iter_attr_strings(tag.attrs):
        for candidate in re.findall(r"https?://[^\s,'\"<>]+|//[^\s,'\"<>]+", raw):
            normalized = normalize_url(candidate, page_url)
            if normalized and looks_like_image_url(normalized):
                return normalized
    return None


def extract_video_url(tag: Tag, page_url: str) -> tuple[str, str | None] | None:
    keys = (
        "data-url",
        "data-video-url",
        "data-src",
        "src",
        "href",
        "poster",
    )
    for key in keys:
        for raw in _iter_attr_strings(tag.get(key)):
            for candidate in re.findall(
                r"https?://[^\s,'\"<>]+|//[^\s,'\"<>]+",
                raw,
            ):
                normalized = normalize_url(candidate, page_url)
                if normalized and looks_like_video_url(normalized):
                    cover = normalize_url(tag.get("poster"), page_url)
                    return normalized, cover or None
    return None


def _unwrap_zhihu_link(url: str) -> str:
    parsed = urlparse(url)
    if (parsed.hostname or "").lower() == "link.zhihu.com":
        target = (parse_qs(parsed.query).get("target") or [""])[0]
        if target:
            unwrapped = unquote(target).strip()
            if unwrapped.startswith(("http://", "https://")):
                return unwrapped
    return url


def _inline_text(tag: Tag) -> str:
    parts: list[str] = []

    def collect(node: Tag | NavigableString) -> None:
        if isinstance(node, NavigableString):
            parts.append(str(node))
            return
        if not isinstance(node, Tag):
            return
        tag_name = (node.name or "").lower()
        if tag_name in _SKIP_TAGS:
            return
        if tag_name == "br":
            parts.append("\n")
            return
        if tag_name == "code":
            code = clean_text(node.get_text("", strip=False), keep_newlines=False)
            if code:
                parts.append(f"`{code}`")
            return
        if tag_name == "span" and "ztext-math" in (node.get("class") or []):
            tex = str(node.get("data-tex") or "").strip()
            if tex:
                parts.append(tex)
                return
        for child in node.children:
            collect(child)

    collect(tag)
    return clean_text("".join(parts), keep_newlines=False)


def _link_text(tag: Tag) -> str | None:
    if tag.find("img"):
        return None
    label = _inline_text(tag)
    if not label:
        return None
    href = tag.get("href")
    if not isinstance(href, str) or not href or href.startswith("#"):
        return label
    resolved = _unwrap_zhihu_link(normalize_url(href, "https://www.zhihu.com/"))
    if not resolved:
        return label
    if label.rstrip("/") == resolved.rstrip("/") or resolved.rstrip("/").endswith(f"://{label.rstrip('/')}"):
        return resolved
    return f"{label} ({resolved})"


def _needs_separator(previous: str, current: str) -> bool:
    left = previous[-1:] if previous else ""
    right = current[:1] if current else ""
    if not left or not right:
        return False
    if left.isspace() or right.isspace():
        return False
    if left in "([{（【《“‘":
        return False
    if right in ")]}）】》”’，。！？、；：,!?;:%-/":
        return False
    return bool(re.match(r"[A-Za-z0-9]", left) and re.match(r"[A-Za-z0-9]", right))


def _normalize_inline_text(value: str) -> str:
    text = value.replace("\xa0", " ").replace("\u3000", " ")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"\s+", " ", text)


class RichContentParser:
    """按块级/行内语义提取知乎 HTML，避免每个 span 都被拆成新行。"""

    def __init__(self, page_url: str, content_type: str):
        self.page_url = page_url
        self.content_type = content_type
        self.blocks: list[dict[str, object]] = []
        self.text_parts: list[str] = []
        self.seen_images: set[str] = set()
        self.seen_videos: set[str] = set()

    def parse(self, html_text: str) -> list[dict[str, object]]:
        if not html_text.strip():
            return []
        soup = BeautifulSoup(html_text, "html.parser")
        self._walk(soup)
        self._flush()
        return self.blocks

    def plain_text(self) -> str:
        parts: list[str] = []
        for block in self.blocks:
            text = _block_to_plain_text(block)
            if text:
                parts.append(text)
        return clean_text("\n\n".join(parts))

    def _flush(self) -> None:
        if not self.text_parts:
            return
        text = clean_text("".join(self.text_parts))
        self.text_parts.clear()
        if text:
            self.blocks.append({"kind": "text", "value": text})

    def _append_image(self, url: str | None, *, caption: str | None = None) -> None:
        if not url:
            return
        key = media_key(url)
        if not key or key in self.seen_images:
            return
        self.seen_images.add(key)
        self._flush()
        block: dict[str, object] = {"kind": "image", "value": url}
        if caption:
            block["caption"] = caption
        self.blocks.append(block)

    def _append_video(self, url: str, cover: str | None) -> None:
        key = media_key(url)
        if not key or key in self.seen_videos:
            return
        self.seen_videos.add(key)
        self._flush()
        self.blocks.append({"kind": "video", "url": url, "cover_url": cover})

    def _append_video_placeholder(self, video_id: str) -> None:
        key = f"zhihu-video:{video_id}"
        if key in self.seen_videos:
            return
        self.seen_videos.add(key)
        self._flush()
        self.blocks.append(
            {
                "kind": "video_placeholder",
                "value": video_id,
                "content_type": self.content_type,
            }
        )

    def _walk(self, node: Tag | NavigableString) -> None:
        if isinstance(node, NavigableString):
            text = _normalize_inline_text(str(node))
            if not text:
                return
            if self.text_parts and _needs_separator(self.text_parts[-1], text):
                self.text_parts.append(" ")
            self.text_parts.append(text)
            return
        if not isinstance(node, Tag):
            return

        name = (node.name or "").lower()
        if not name or name in _SKIP_TAGS:
            return
        if name == "br":
            self.text_parts.append("\n")
            return
        if name == "span" and "ztext-math" in (node.get("class") or []):
            tex = str(node.get("data-tex") or "").strip()
            if tex:
                if self.text_parts and _needs_separator(self.text_parts[-1], tex):
                    self.text_parts.append(" ")
                self.text_parts.append(tex)
            return
        if name == "code" and node.parent is not None and (node.parent.name or "").lower() != "pre":
            code = clean_text(node.get_text("", strip=False), keep_newlines=False)
            if code:
                token = f"`{code}`"
                if self.text_parts and _needs_separator(self.text_parts[-1], token):
                    self.text_parts.append(" ")
                self.text_parts.append(token)
            return
        if name == "figure":
            img = node.find("img")
            if isinstance(img, Tag):
                caption_tag = node.find("figcaption")
                caption = _inline_text(caption_tag) if isinstance(caption_tag, Tag) else ""
                self._append_image(extract_image_url(img, self.page_url), caption=caption or None)
                return
        if name == "img":
            self._append_image(extract_image_url(node, self.page_url))
            return
        if name == "a":
            if "video-box" in (node.get("class") or []):
                lens_id = str(node.get("data-lens-id") or "").strip()
                if lens_id:
                    self._append_video_placeholder(lens_id)
                    return
            video = extract_video_url(node, self.page_url)
            if video:
                self._append_video(*video)
                return
            link = _link_text(node)
            if link:
                link = _normalize_inline_text(link)
                if self.text_parts and _needs_separator(self.text_parts[-1], link):
                    self.text_parts.append(" ")
                self.text_parts.append(link)
                return
        if name in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self._flush()
            heading = _inline_text(node)
            if heading:
                level = int(name[1])
                self.blocks.append({"kind": "heading", "level": level, "value": heading})
            return
        if name == "blockquote":
            self._flush()
            quote = clean_text(node.get_text("\n", strip=True))
            if quote:
                self.blocks.append({"kind": "quote", "value": quote})
            return
        if name in {"ul", "ol"}:
            self._flush()
            lines = []
            for index, item in enumerate(node.find_all("li", recursive=False), 1):
                value = _inline_text(item)
                if value:
                    prefix = f"{index}. " if name == "ol" else "- "
                    lines.append(prefix + value)
            if lines:
                self.blocks.append({"kind": "text", "value": "\n".join(lines)})
            return
        if (name == "div" and "highlight" in (node.get("class") or [])) or name == "pre":
            self._flush()
            pre_node = node.find("pre") if name != "pre" else node
            target = pre_node if isinstance(pre_node, Tag) else node
            code = target.get_text("", strip=False).strip("\n")
            if code.strip():
                language = _extract_code_language(node, target)
                self.blocks.append({"kind": "code", "value": code, "language": language})
            return
        if name == "table":
            self._flush()
            headers, rows = _extract_table(node)
            if headers or rows:
                self.blocks.append({"kind": "table", "headers": headers, "rows": rows})
            return
        if name == "hr":
            self._flush()
            self.blocks.append({"kind": "text", "value": "---"})
            return

        is_block = name in _BLOCK_TAGS
        if is_block:
            self._flush()
        for child in node.children:
            self._walk(child)
        if is_block:
            self._flush()


def _extract_code_language(container: Tag, target: Tag) -> str:
    for node in (target, container):
        lang = str(node.get("data-language") or node.get("data-lang") or "").strip()
        if lang:
            return lang
    code_tag = target.find("code")
    if isinstance(code_tag, Tag):
        for cls in code_tag.get("class") or []:
            if isinstance(cls, str) and cls.startswith("language-"):
                return cls[9:].strip()
    return ""


def _extract_table(node: Tag) -> tuple[tuple[str, ...], tuple[tuple[str, ...], ...]]:
    thead_cells = tuple(_inline_text(th) for th in node.select("thead tr th"))
    body_rows_raw = node.select("tbody tr")
    if not body_rows_raw:
        body_rows_raw = node.find_all("tr")
    if not thead_cells and body_rows_raw:
        first_cells = body_rows_raw[0].find_all(["th", "td"])
        if any(cell.name == "th" for cell in first_cells):
            thead_cells = tuple(_inline_text(cell) for cell in first_cells)
            body_rows_raw = body_rows_raw[1:]
    rows: list[tuple[str, ...]] = []
    for tr in body_rows_raw:
        cells = tuple(_inline_text(cell) for cell in tr.find_all(["td", "th"]))
        if any(cells):
            rows.append(cells)
    return thead_cells, tuple(rows)


def _block_to_plain_text(block: dict[str, object]) -> str:
    kind = block.get("kind")
    value = str(block.get("value") or "").strip()
    if kind in {"text", "heading"}:
        return value
    if kind == "quote" and value:
        return "\n".join(f"> {line}" if line else ">" for line in value.splitlines())
    if kind == "code" and value:
        language = str(block.get("language") or "").strip()
        fence = f"```{language}" if language else "```"
        return f"{fence}\n{value}\n```"
    if kind == "table":
        raw_headers = block.get("headers")
        raw_rows = block.get("rows")
        headers = tuple(str(h) for h in raw_headers) if isinstance(raw_headers, (list, tuple)) else ()
        rows = (
            tuple(tuple(str(c) for c in row) for row in raw_rows if isinstance(row, (list, tuple)))
            if isinstance(raw_rows, (list, tuple))
            else ()
        )
        lines: list[str] = []
        if headers:
            lines.append(" | ".join(headers))
        for row in rows:
            lines.append(" | ".join(row))
        return "\n".join(lines)
    return ""


def parse_rich_content(
    html_text: str,
    page_url: str,
    content_type: str = "answer",
) -> tuple[list[dict[str, object]], str]:
    parser = RichContentParser(page_url, content_type)
    blocks = parser.parse(html_text)
    return blocks, parser.plain_text()


def blocks_to_contents(
    blocks: list[dict[str, object]],
    *,
    image_loader,
) -> list[ContentItem]:
    contents: list[ContentItem] = []
    pending: list[str] = []

    def flush() -> None:
        if not pending:
            return
        text = clean_text("\n\n".join(pending))
        pending.clear()
        if text:
            contents.append(TextContent(text))

    for block in blocks:
        kind = block.get("kind")
        if kind == "image":
            value = str(block.get("value") or "").strip()
            if not value:
                continue
            flush()
            image = image_loader(value)
            if image is not None:
                contents.append(image)
            caption = str(block.get("caption") or "").strip()
            if caption:
                pending.append(caption)
            continue
        text = _block_to_plain_text(block)
        if text:
            pending.append(text)
    flush()
    return contents
