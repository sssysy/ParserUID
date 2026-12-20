"""微博正文与文章 HTML 富文本清洗工具。"""

from __future__ import annotations

import re
import html
from typing import Literal
from dataclasses import dataclass

from bs4 import Tag, BeautifulSoup
from bs4.element import Comment, PageElement, NavigableString

ArticleBlockKind = Literal["text", "heading1", "heading2", "heading3", "quote", "code", "image"]
HeadingBlockKind = Literal["heading1", "heading2", "heading3"]

_NEWLINE_TAGS = frozenset({"br", "p", "div", "li", "blockquote"})
_SKIP_TAGS = frozenset({"script", "style", "noscript", "iframe", "svg", "template"})
_HEADING_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_CONTAINER_BREAK_TAGS = frozenset({"p", "div", "section", "article", "header", "footer", "aside", "main"})
_CAPTION_CLASSES = frozenset({"pic-desc", "pic_desc", "img-desc", "img_desc", "image-desc", "image_desc"})
_TRAILING_SHORT_URL = re.compile(r"\s*https?://t\.cn/\S+\s*$")
_WHITESPACE = re.compile(r"[ \t\f\v]+")
_INLINE_WHITESPACE = re.compile(r"\s+")
_MULTI_NEWLINE = re.compile(r"\n{3,}")
_BROKEN_NBSP = re.compile(r"(?m)^\s*xa0\s*$")


@dataclass(frozen=True, slots=True)
class ArticleBlock:
    """微博头条文章的结构化正文块。"""

    kind: ArticleBlockKind
    value: str
    caption: str = ""


def _attr(value: object) -> str:
    if isinstance(value, list) and value:
        return str(value[0])
    return str(value or "")


def _unescape(value: str) -> str:
    current = value
    for _ in range(2):
        unescaped = html.unescape(current)
        if unescaped == current:
            break
        current = unescaped
    return current


def html_to_text(value: str) -> str:
    """将微博富文本 HTML 转换为排版清晰的纯文本。"""
    if not value:
        return ""
    soup = BeautifulSoup(value, "html.parser")
    for br in soup.find_all("br"):
        br.replace_with("\n")
    parts: list[str] = []

    def walk(node: BeautifulSoup | PageElement) -> None:
        if isinstance(node, Comment):
            return
        if isinstance(node, NavigableString):
            parts.append(_unescape(str(node)))
            return
        if not isinstance(node, Tag):
            return
        if node.name in _NEWLINE_TAGS:
            parts.append("\n")
        if node.name == "img":
            parts.append(_attr(node.get("alt")))
            return
        if node.name == "a":
            label = node.get_text(" ", strip=True)
            href = _attr(node.get("href"))
            if label:
                parts.append(label)
            elif href:
                parts.append(href)
            return
        for child in node.children:
            walk(child)

    walk(soup)
    text = "".join(parts).replace("\u200b", "").replace("\xa0", " ")
    text = _BROKEN_NBSP.sub("", text)
    text = _WHITESPACE.sub(" ", text)
    text = "\n".join(line.strip() for line in text.splitlines())
    return _MULTI_NEWLINE.sub("\n\n", text).strip()


def clean_status_text(html_text: str, raw_text: str) -> str:
    """清洗微博文本并去除末尾自动追加的短链接。"""
    text = html_to_text(html_text) or html_to_text(raw_text)
    return _TRAILING_SHORT_URL.sub("", text).strip()


def _heading_kind(tag_name: str) -> HeadingBlockKind:
    if tag_name == "h1":
        return "heading1"
    if tag_name == "h2":
        return "heading2"
    return "heading3"


def _tag_classes(tag: Tag) -> set[str]:
    raw = tag.get("class")
    if isinstance(raw, list):
        return {str(item).strip().lower() for item in raw if str(item).strip()}
    if isinstance(raw, str):
        return {item.lower() for item in raw.split() if item}
    return set()


def _is_caption_tag(tag: Tag) -> bool:
    name = (tag.name or "").lower()
    if name == "figcaption":
        return True
    return bool(_tag_classes(tag) & _CAPTION_CLASSES)


def _normalize_inline_string(value: str) -> str:
    text = _unescape(value).replace("\u200b", "").replace("\xa0", " ")
    return _INLINE_WHITESPACE.sub(" ", text)


def _clean_article_text(value: str) -> str:
    text = value.replace("\u200b", "").replace("\xa0", " ")
    text = _BROKEN_NBSP.sub("", text)
    text = _WHITESPACE.sub(" ", text)
    text = "\n".join(line.strip() for line in text.splitlines())
    return _MULTI_NEWLINE.sub("\n\n", text).strip()


def _clean_code_text(value: str) -> str:
    text = _unescape(value).replace("\u200b", "").replace("\xa0", " ")
    return text.replace("\r\n", "\n").replace("\r", "\n").strip("\n")


def _extract_img_url(tag: Tag) -> str:
    for key in ("data-original", "data-actualsrc", "data-src", "src"):
        raw = _attr(tag.get(key)).strip()
        if not raw or raw.lower().startswith(("data:", "blob:", "javascript:")):
            continue
        if raw.startswith("//"):
            raw = f"https:{raw}"
        if raw.startswith(("http://", "https://")):
            return _unescape(raw)
    return ""


def _ensure_newline(buffer: list[str]) -> None:
    if not any(chunk.strip() for chunk in buffer):
        return
    if not "".join(buffer).rstrip(" \t\r\f\v").endswith("\n"):
        buffer.append("\n")


def _extract_node_text(node: Tag) -> str:
    parts: list[str] = []

    def walk(current: PageElement) -> None:
        if isinstance(current, Comment):
            return
        if isinstance(current, NavigableString):
            parts.append(_normalize_inline_string(str(current)))
            return
        if not isinstance(current, Tag):
            return
        name = (current.name or "").lower()
        if name in _SKIP_TAGS:
            return
        if name == "br":
            if any(chunk.strip() for chunk in parts):
                parts.append("\n")
            return
        if name == "img":
            alt = _attr(current.get("alt")).strip()
            if alt:
                parts.append(_normalize_inline_string(alt))
            return
        if name == "a":
            label = _extract_node_text(current) if current is not node else ""
            if label:
                parts.append(label)
                return
            href = _attr(current.get("href")).strip()
            if href and not href.startswith("#") and current is not node:
                parts.append(href)
                return
        is_break = current is not node and (
            name in _CONTAINER_BREAK_TAGS or name in _HEADING_TAGS or name in {"li", "ul", "ol", "blockquote"}
        )
        if is_break:
            _ensure_newline(parts)
        for child in current.children:
            walk(child)
        if is_break:
            _ensure_newline(parts)

    walk(node)
    return _clean_article_text("".join(parts))


def _extract_code_text(node: Tag) -> str:
    parts: list[str] = []

    def walk(current: PageElement) -> None:
        if isinstance(current, Comment):
            return
        if isinstance(current, NavigableString):
            parts.append(str(current))
            return
        if not isinstance(current, Tag):
            return
        name = (current.name or "").lower()
        if name in _SKIP_TAGS:
            return
        if name == "br":
            parts.append("\n")
            return
        is_line_block = current is not node and name in {"div", "p", "li"}
        if is_line_block and parts and not "".join(parts).endswith("\n"):
            parts.append("\n")
        for child in current.children:
            walk(child)
        if is_line_block and parts and not "".join(parts).endswith("\n"):
            parts.append("\n")

    walk(node)
    return _clean_code_text("".join(parts))


class _ArticleDOMParser:
    """按 DOM 顺序递归提取微博头条文章的结构化块。"""

    def __init__(self) -> None:
        self.blocks: list[ArticleBlock] = []
        self._text: list[str] = []

    def parse(self, content: str) -> list[ArticleBlock]:
        if not content:
            return []
        soup = BeautifulSoup(content, "html.parser")
        for child in soup.children:
            self._walk(child)
        self._flush_text()
        return self.blocks

    def _flush_text(self) -> None:
        text = _clean_article_text("".join(self._text))
        self._text.clear()
        if text:
            self.blocks.append(ArticleBlock("text", text))

    def _attach_caption_to_last_image(self, caption: str) -> bool:
        if not caption or "".join(self._text).strip():
            return False
        if not self.blocks or self.blocks[-1].kind != "image" or self.blocks[-1].caption:
            return False
        self._text.clear()
        prev = self.blocks[-1]
        self.blocks[-1] = ArticleBlock("image", prev.value, caption)
        return True

    def _append_image(self, src: str, caption: str = "") -> None:
        if not src:
            return
        self._flush_text()
        self.blocks.append(ArticleBlock("image", src, caption))

    def _walk_figure(self, node: Tag) -> bool:
        urls: list[str] = []
        for img in node.find_all("img"):
            if isinstance(img, Tag):
                src = _extract_img_url(img)
                if src:
                    urls.append(src)
        if not urls:
            return False
        captions: list[str] = []

        def collect_captions(current: Tag) -> None:
            for child in current.children:
                if not isinstance(child, Tag):
                    continue
                if _is_caption_tag(child):
                    text = _extract_node_text(child)
                    if text:
                        captions.append(text)
                    continue
                collect_captions(child)

        collect_captions(node)
        caption = "\n".join(captions).strip()
        for index, src in enumerate(urls):
            item_caption = caption if index == len(urls) - 1 else ""
            self._append_image(src, item_caption)
        return True

    def _walk_list(self, node: Tag, *, ordered: bool) -> None:
        _ensure_newline(self._text)
        items = [child for child in node.children if isinstance(child, Tag) and (child.name or "").lower() == "li"]
        if not items:
            for child in node.children:
                self._walk(child)
            _ensure_newline(self._text)
            return
        for index, item in enumerate(items, 1):
            prefix = f"{index}. " if ordered else "- "
            has_special = item.find(["img", "figure", "pre", "blockquote", "h1", "h2", "h3", "h4", "h5", "h6"])
            if has_special is not None:
                _ensure_newline(self._text)
                self._text.append(prefix)
                for child in item.children:
                    self._walk(child)
                _ensure_newline(self._text)
                continue
            item_text = _extract_node_text(item)
            if item_text:
                _ensure_newline(self._text)
                self._text.append(f"{prefix}{item_text}")
                _ensure_newline(self._text)

    def _walk_styled_container(self, node: Tag, kind: HeadingBlockKind | Literal["quote"]) -> None:
        if node.find("img") is None:
            self._flush_text()
            text = _extract_node_text(node)
            if text:
                self.blocks.append(ArticleBlock(kind, text))
            return
        self._flush_text()
        buf: list[str] = []

        def flush_styled() -> None:
            text = _clean_article_text("".join(buf))
            buf.clear()
            if text:
                self.blocks.append(ArticleBlock(kind, text))

        def walk_inner(current: PageElement) -> None:
            if isinstance(current, Comment):
                return
            if isinstance(current, NavigableString):
                buf.append(_normalize_inline_string(str(current)))
                return
            if not isinstance(current, Tag):
                return
            name = (current.name or "").lower()
            if name in _SKIP_TAGS:
                return
            if name == "br":
                if any(chunk.strip() for chunk in buf):
                    buf.append("\n")
                return
            if name == "figure":
                flush_styled()
                if not self._walk_figure(current):
                    for child in current.children:
                        walk_inner(child)
                return
            if name == "img":
                src = _extract_img_url(current)
                if src:
                    flush_styled()
                    self.blocks.append(ArticleBlock("image", src))
                return
            is_break = name in _CONTAINER_BREAK_TAGS or name in {"li", "ul", "ol"}
            if is_break:
                _ensure_newline(buf)
            for child in current.children:
                walk_inner(child)
            if is_break:
                _ensure_newline(buf)

        for child in node.children:
            walk_inner(child)
        flush_styled()

    def _walk(self, node: PageElement) -> None:
        if isinstance(node, Comment):
            return
        if isinstance(node, NavigableString):
            self._text.append(_normalize_inline_string(str(node)))
            return
        if not isinstance(node, Tag):
            return

        name = (node.name or "").lower()
        if not name or name in _SKIP_TAGS:
            return
        if name == "br":
            if any(chunk.strip() for chunk in self._text):
                self._text.append("\n")
            return
        if name == "figure":
            if self._walk_figure(node):
                return
        if name == "img":
            self._append_image(_extract_img_url(node))
            return
        if _is_caption_tag(node) and node.find("img") is None:
            caption = _extract_node_text(node)
            if self._attach_caption_to_last_image(caption):
                return
        if name == "pre":
            self._flush_text()
            code = _extract_code_text(node)
            if code.strip():
                self.blocks.append(ArticleBlock("code", code))
            return
        if name == "blockquote":
            self._walk_styled_container(node, "quote")
            return
        if name in _HEADING_TAGS:
            self._walk_styled_container(node, _heading_kind(name))
            return
        if name in {"ul", "ol"}:
            self._walk_list(node, ordered=(name == "ol"))
            return
        if name == "a":
            has_nested_block = node.find(["img", "figure", "pre", "blockquote", "p", "div", "ul", "ol"])
            if has_nested_block is None:
                label = _extract_node_text(node)
                if label:
                    self._text.append(label)
                    return
                href = _attr(node.get("href")).strip()
                if href and not href.startswith("#"):
                    self._text.append(href)
                return

        is_break = name in _CONTAINER_BREAK_TAGS or name == "li"
        if is_break:
            _ensure_newline(self._text)
        for child in node.children:
            self._walk(child)
        if is_break:
            _ensure_newline(self._text)


def parse_article_blocks(content: str) -> tuple[list[ArticleBlock], str]:
    """将微博头条文章解析为有序的结构化正文与图片块。"""
    blocks = _ArticleDOMParser().parse(content)
    text = "\n".join(block.value for block in blocks if block.kind != "image" and block.value)
    return blocks, text


def comment_text(value: object) -> str:
    return html_to_text(str(value or ""))
