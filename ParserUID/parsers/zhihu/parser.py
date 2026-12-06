"""知乎平台文章、问答与想法链接解析器。"""

from __future__ import annotations

import re
import json
from typing import ClassVar
from datetime import datetime
from collections.abc import Sequence

import msgspec
from bs4 import BeautifulSoup

from gsuid_core.logger import logger

from ..base import BaseParser, handle
from .models import (
    ANSWER_DECODER,
    ARTICLE_DECODER,
    COMMENT_DECODER,
    QUESTION_DECODER,
    Answer,
    Author as ZAuthor,
    Article,
    Question,
    Reaction,
    Statistics,
    RootComment,
    PlaylistItem,
    QuestionSummary,
)
from .content import (
    clean_text,
    normalize_url,
    blocks_to_contents,
    parse_rich_content,
    looks_like_video_url,
)
from .request import ZhihuClient, initial_entities
from ...core.models import Platform, ContentItem, TextContent
from ...render.models import (
    Author,
    Metric,
    Comment,
    CardBlock,
    CodeBlock,
    TextBlock,
    ImageBlock,
    QuoteBlock,
    TableBlock,
    TextBlockStyle,
)
from ...core.exceptions import ParseException

_ZHIHU_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/132.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9",
}


def _count(value: object) -> str | None:
    try:
        number = int(str(value or 0))
    except (TypeError, ValueError):
        return None
    if abs(number) >= 100_000_000:
        text = f"{number / 100_000_000:.1f}".rstrip("0").rstrip(".")
        return f"{text}亿"
    if abs(number) >= 10_000:
        text = f"{number / 10_000:.1f}".rstrip("0").rstrip(".")
        return f"{text}万"
    return str(number)


def _timestamp(value: object) -> int | None:
    try:
        number = int(str(value or 0))
    except (TypeError, ValueError):
        return None
    if number <= 0:
        return None
    return number // 1000 if number >= 10**12 else number


def _metrics(*items: tuple[str | None, object]) -> tuple[Metric, ...]:
    result: list[Metric] = []
    for label, value in items:
        formatted = _count(value)
        if label and formatted is not None:
            result.append(Metric(label=label, value=formatted))
    return tuple(result)


def _summary(*values: object, limit: int = 80) -> str | None:
    for value in values:
        text = _plain_text(str(value or ""))
        text = clean_text(text, keep_newlines=False)
        if not text:
            continue
        if len(text) <= limit:
            return text
        return text[:limit].rstrip("，,；;。！!？?") + "…"
    return None


def _card_text(plain_text: str, *fallbacks: object) -> str:
    text = clean_text(plain_text)
    if text:
        return text
    for value in fallbacks:
        text = clean_text(_plain_text(str(value or "")))
        if text:
            return text
    return ""


def _plain_text(value: str) -> str:
    if not value:
        return ""
    soup = BeautifulSoup(value, "html.parser")
    for node in soup.find_all(["script", "style", "noscript", "img", "video"]):
        node.decompose()
    return soup.get_text("\n", strip=False)


def _heading_style(level: object) -> TextBlockStyle:
    if isinstance(level, int):
        if level <= 1:
            return "heading1"
        if level == 2:
            return "heading2"
    return "heading3"


def _card_blocks(
    blocks: list[dict[str, object]],
    *,
    limit: int,
) -> tuple[CardBlock, ...]:
    """知乎富文本按语义转为卡片块，保留标题、代码、引用、表格与图片顺序。"""
    result: list[CardBlock] = []
    pending_texts: list[str] = []
    images = 0

    def flush_text() -> None:
        if pending_texts:
            result.append(TextBlock("\n\n".join(pending_texts)))
            pending_texts.clear()

    for block in blocks:
        kind = block.get("kind")
        if kind == "text":
            value = str(block.get("value") or "").strip()
            if value:
                pending_texts.append(value)
            continue
        if kind == "heading":
            value = str(block.get("value") or "").strip()
            if value:
                flush_text()
                result.append(TextBlock(value, style=_heading_style(block.get("level"))))
            continue
        if kind == "code":
            value = str(block.get("value") or "").strip("\n")
            if value.strip():
                flush_text()
                language = str(block.get("language") or "").strip()
                result.append(CodeBlock(code=value, language=language))
            continue
        if kind == "quote":
            value = str(block.get("value") or "").strip()
            if value:
                flush_text()
                result.append(QuoteBlock(text=value))
            continue
        if kind == "table":
            raw_headers = block.get("headers")
            raw_rows = block.get("rows")
            headers = tuple(str(h) for h in raw_headers) if isinstance(raw_headers, (list, tuple)) else ()
            rows = (
                tuple(tuple(str(c) for c in row) for row in raw_rows if isinstance(row, (list, tuple)))
                if isinstance(raw_rows, (list, tuple))
                else ()
            )
            if headers or rows:
                flush_text()
                max_rows = 12
                result.append(
                    TableBlock(
                        headers=headers,
                        rows=rows[:max_rows],
                        truncated_rows=max(0, len(rows) - max_rows),
                    )
                )
            continue
        if kind == "image":
            value = str(block.get("value") or "").strip()
            if not value or (0 < limit <= images):
                continue
            flush_text()
            images += 1
            caption = str(block.get("caption") or "").strip() or None
            result.append(ImageBlock(url=value, caption=caption))
    flush_text()
    return tuple(result)


def _comment_images(content: str) -> list[str]:
    soup = BeautifulSoup(content, "html.parser")
    urls: list[str] = []
    for anchor in soup.find_all("a", class_="comment_img"):
        href = anchor.get("href")
        if isinstance(href, str) and href.startswith(("http://", "https://")):
            urls.append(href)
    return urls


class ZhihuParser(BaseParser):
    platform: ClassVar[Platform] = Platform(name="zhihu", display_name="知乎")
    HOMEPAGE: ClassVar[str] = "https://www.zhihu.com/"

    def __init__(self, *args: object, **kwargs: object) -> None:
        self._client_instance: ZhihuClient | None = None
        super().__init__(*args, **kwargs)

    @property
    def client(self) -> ZhihuClient:
        if self._client_instance is None:
            client = self._client
            if client is None:
                raise RuntimeError("知乎 HTTP 会话尚未初始化")
            self._client_instance = ZhihuClient(
                client=client,
                cookie_str=self.get_config_value("cookie"),
                headers=_ZHIHU_HEADERS,
                retries=2,
            )
        return self._client_instance

    async def _get_client(self) -> ZhihuClient:
        await self.get_client()
        return self.client

    async def close(self) -> None:
        if self._client_instance is not None:
            await self._client_instance.close()
            self._client_instance = None
        await super().close()

    @property
    def media_headers(self) -> dict[str, str]:
        headers = {
            **_ZHIHU_HEADERS,
            "Referer": "https://www.zhihu.com/",
        }
        cookie = self.get_config_value("cookie")
        if cookie:
            headers["Cookie"] = cookie
        return headers

    @handle(
        "zhuanlan.zhihu.com/p/",
        r"zhuanlan\.zhihu\.com/p/(?P<article_id>\d+)(?:[/?#][^\s]*)?",
    )
    async def _parse_article(self, searched: re.Match[str]) -> Sequence[ContentItem]:
        return await self.parse_article(searched.group("article_id"))

    @handle(
        "/answer/",
        r"www\.zhihu\.com/question/(?P<question_id>\d+)/answer/(?P<answer_id>\d+)(?:[/?#][^\s]*)?",
    )
    async def _parse_answer(self, searched: re.Match[str]) -> Sequence[ContentItem]:
        return await self.parse_answer(
            searched.group("question_id"),
            searched.group("answer_id"),
        )

    @handle(
        "www.zhihu.com/question/",
        r"www\.zhihu\.com/question/(?P<question_id>\d+)(?!\d)(?!/answer)(?:[/?#][^\s]*)?",
    )
    async def _parse_question(self, searched: re.Match[str]) -> Sequence[ContentItem]:
        return await self.parse_question(searched.group("question_id"))

    @handle(
        "www.zhihu.com/pin/",
        r"www\.zhihu\.com/pin/(?P<pin_id>\d+)(?:[/?#][^\s]*)?",
    )
    async def _parse_pin(self, searched: re.Match[str]) -> Sequence[ContentItem]:
        return await self.parse_pin(searched.group("pin_id"))

    async def parse_article(self, article_id: str) -> Sequence[ContentItem]:
        url = f"https://zhuanlan.zhihu.com/p/{article_id}"
        article = await self._load_article(article_id)
        bodies, text = await self._content(article.content, url, "article")
        comments = await self._load_comments(f"articles/{article_id}", url)
        author = self._author(article.author)
        blocks = _card_blocks(bodies, limit=self.card_image_limit)
        metrics = _metrics(
            ("赞同", article.reaction.statistics.up_vote_count),
            ("评论", article.reaction.statistics.comment_count),
            ("收藏", article.reaction.statistics.favorites),
        )
        contents = self._contents(
            bodies,
            header_text=self._header(
                title=None,
                author=author,
                timestamp=article.created,
                label="作者",
            ),
        )
        column_title = str(article.column.get("title") or "") if isinstance(article.column, dict) else ""
        prefix = self._meta_header(
            title=article.title,
            kind="文章",
            column=column_title,
        )
        contents = _prepend_text(contents, prefix)
        await self.send_info(
            title=article.title or "知乎文章",
            card_type="common",
            author=author,
            text="" if blocks else _card_text(text, article.excerpt),
            url=url,
            metrics=metrics,
            comments=comments,
            blocks=blocks,
        )
        return self.result(contents)

    async def parse_answer(self, question_id: str, answer_id: str) -> Sequence[ContentItem]:
        url = f"https://www.zhihu.com/question/{question_id}/answer/{answer_id}"
        answer = await self._load_answer(answer_id)
        bodies, text = await self._content(answer.content, url, "answer")
        comments = await self._load_comments(f"answers/{answer_id}", url)
        author = self._author(answer.author)
        blocks = _card_blocks(bodies, limit=self.card_image_limit)
        metrics = _metrics(
            ("赞同", answer.reaction.statistics.up_vote_count),
            ("评论", answer.reaction.statistics.comment_count),
            ("收藏", answer.reaction.statistics.favorites),
        )
        title = answer.question.title or "知乎回答"
        contents = self._contents(
            bodies,
            header_text=self._header(
                title=None,
                author=author,
                timestamp=answer.created_time,
                label="答主",
            ),
        )
        contents = _prepend_text(
            contents,
            self._meta_header(title=title, kind="回答"),
        )
        await self.send_info(
            title=title,
            card_type="common",
            author=author,
            text="" if blocks else _card_text(text, answer.excerpt),
            url=url,
            metrics=metrics,
            comments=comments,
            blocks=blocks,
        )
        return self.result(contents)

    async def parse_question(self, question_id: str) -> Sequence[ContentItem]:
        url = f"https://www.zhihu.com/question/{question_id}"
        question = await self._load_question(question_id)
        bodies, text = await self._content(question.detail, url, "question")
        comments = await self._load_comments(f"questions/{question_id}", url)
        author = self._author(question.author)
        first_answer: Answer | None = None
        answer_blocks: list[dict[str, object]] = []
        answer_text = ""
        if bool(self.get_config_value("question_first_answer", "true").lower() == "true"):
            first_answer = await self._first_answer(question_id)
            if first_answer is not None:
                answer_blocks, answer_text = await self._content(
                    first_answer.content,
                    f"https://www.zhihu.com/question/{question_id}/answer/{first_answer.id}",
                    "answer",
                )
        metrics = _metrics(
            ("回答", question.answer_count),
            ("关注", question.follower_count),
            ("浏览", question.visit_count),
        )
        blocks = _card_blocks([*bodies, *answer_blocks], limit=self.card_image_limit)
        contents = self._contents(
            [
                *bodies,
                *(
                    [{"kind": "text", "value": "默认推荐的第一条回答:"}, *answer_blocks]
                    if first_answer is not None
                    else []
                ),
            ],
            header_text=self._header(
                title=None,
                author=author if first_answer is None else self._author(first_answer.author),
                timestamp=(question.created if first_answer is None else first_answer.created_time),
                label="提问者" if first_answer is None else "精选回答者",
            ),
        )
        contents = _prepend_text(
            contents,
            self._meta_header(title=question.title, kind="问题"),
        )
        await self.send_info(
            title=question.title or "知乎问题",
            card_type="common",
            author=author if first_answer is None else self._author(first_answer.author),
            text="" if blocks else _card_text(text, question.detail, question.excerpt, answer_text),
            url=url,
            metrics=metrics,
            comments=comments,
            blocks=blocks,
        )
        return self.result(contents)

    async def parse_pin(self, pin_id: str) -> Sequence[ContentItem]:
        url = f"https://www.zhihu.com/pin/{pin_id}"
        payload = await (await self._get_client()).fetch_api(
            "https://www.zhihu.com/api/v4/pins/"
            f"{pin_id}?include=content,content_html,created_time,updated_time,"
            "author,origin_pin"
        )
        author_data = payload.get("author")
        author = self._author(author_data if isinstance(author_data, dict) else {})
        body_html = str(payload.get("content_html") or payload.get("contentHtml") or payload.get("content") or "")
        bodies, text = await self._content(body_html, url, "pin")
        card_title = "知乎想法"
        blocks = _card_blocks(bodies, limit=self.card_image_limit)
        contents = self._contents(
            bodies,
            header_text=self._header(
                title=None,
                author=author,
                timestamp=payload.get("created_time") or payload.get("updated_time"),
                label="作者",
            ),
        )
        contents = _prepend_text(
            contents,
            self._meta_header(title=card_title, kind="想法"),
        )
        await self.send_info(
            title=card_title,
            card_type="common",
            author=author,
            text="" if blocks else _card_text(text, body_html),
            url=url,
            metrics=_metrics(
                ("赞同", payload.get("voteup_count") or payload.get("voteupCount")),
                ("评论", payload.get("comment_count") or payload.get("commentCount")),
            ),
            blocks=blocks,
        )
        return self.result(contents)

    async def _load_article(self, article_id: str) -> Article:
        url = (
            f"https://www.zhihu.com/api/v4/articles/{article_id}?"
            "include=content,topics,paid_info,can_comment,excerpt,thanks_count,"
            "voteup_count,comment_count,visited_count,relationship,ip_info,"
            "relationship.vote,author.badge_v2"
        )
        try:
            return ARTICLE_DECODER.decode(await self._fetch_api_bytes(url))
        except ParseException:
            initial, _ = await (await self._get_client()).fetch_page(
                f"https://zhuanlan.zhihu.com/p/{article_id}",
                validator=lambda data: article_id in (initial_entities(data).get("articles") or {}),
            )
            raw_arts = initial_entities(initial).get("articles")
            arts = raw_arts if isinstance(raw_arts, dict) else {}
            article = arts.get(article_id)
            if not isinstance(article, dict):
                raise ParseException("知乎文章内容不存在")
            return _article_from_legacy({str(k): v for k, v in article.items()})

    async def _load_answer(self, answer_id: str) -> Answer:
        url = (
            f"https://www.zhihu.com/api/v4/answers/{answer_id}?"
            "include=content,paid_info,can_comment,excerpt,thanks_count,"
            "voteup_count,comment_count,visited_count,attachment,reaction,ip_info,"
            "pagination_info,question.topics,reaction.relation.voting,author.badge_v2"
        )
        try:
            return ANSWER_DECODER.decode(await self._fetch_api_bytes(url))
        except ParseException:
            initial, _ = await (await self._get_client()).fetch_page(
                f"https://www.zhihu.com/api/v4/answers/{answer_id}",
                validator=lambda data: answer_id in (initial_entities(data).get("answers") or {}),
            )
            raw_ans = initial_entities(initial).get("answers")
            ans_dict = raw_ans if isinstance(raw_ans, dict) else {}
            answer = ans_dict.get(answer_id)
            if not isinstance(answer, dict):
                raise ParseException("知乎回答内容不存在")
            return _answer_from_legacy({str(k): v for k, v in answer.items()})

    async def _load_question(self, question_id: str) -> Question:
        url = (
            f"https://www.zhihu.com/api/v4/questions/{question_id}?"
            "include=read_count,visit_count,answer_count,voteup_count,"
            "comment_count,follower_count,detail,excerpt,author,"
            "relationship.is_following,topics"
        )
        try:
            return QUESTION_DECODER.decode(await self._fetch_api_bytes(url))
        except ParseException:
            initial, _ = await (await self._get_client()).fetch_page(
                f"https://www.zhihu.com/question/{question_id}",
                validator=lambda data: self._has_question(data, question_id),
            )
            raw_q = initial_entities(initial).get("questions")
            q_dict = raw_q if isinstance(raw_q, dict) else {}
            question = q_dict.get(question_id)
            if not isinstance(question, dict):
                raise ParseException("知乎问题内容不存在")
            return _question_from_legacy({str(k): v for k, v in question.items()})

    async def _first_answer(self, question_id: str) -> Answer | None:
        try:
            initial, _ = await (await self._get_client()).fetch_page(
                f"https://www.zhihu.com/question/{question_id}",
                validator=lambda data: self._pick_answer_id(data, question_id) is not None,
            )
            answer_id = self._pick_answer_id(initial, question_id)
            if answer_id is None:
                return None
            raw_ans = initial_entities(initial).get("answers")
            ans_dict = raw_ans if isinstance(raw_ans, dict) else {}
            answer = ans_dict.get(answer_id)
            if isinstance(answer, dict) and answer.get("content"):
                return _answer_from_legacy({str(k): v for k, v in answer.items()})
            return await self._load_answer(answer_id)
        except ParseException:
            return None

    async def _load_comments(self, path: str, url: str) -> tuple[Comment, ...]:
        limit = max(0, min(self.config.get_int("comment_limit", 20), 20))
        if limit == 0 or not self.config.get_bool("include_comments", True):
            return ()
        try:
            payload = await (await self._get_client()).fetch_api(
                f"https://www.zhihu.com/api/v4/comment_v5/{path}/root_comment?order_by=score&limit={limit}"
            )
            page = COMMENT_DECODER.decode(self._json_bytes(payload))
        except Exception as exc:
            logger.warning(f"[知乎] 评论获取失败 | error={exc}")
            return ()
        result: list[Comment] = []
        for item in page.data:
            c_author = self._author(item.author)
            result.append(
                Comment(
                    author_name=c_author.name,
                    text=clean_text(_plain_text(item.content)),
                    avatar_url=c_author.avatar_url,
                    timestamp=str(item.created_time) if item.created_time > 0 else None,
                    location=self._comment_location(item),
                    like_count=_count(item.like_count),
                    reply_count=_count(item.child_comment_count),
                )
            )
        return tuple(result)

    async def _fetch_api_bytes(self, url: str) -> bytes:
        payload = await (await self._get_client()).fetch_api(url)
        return self._json_bytes(payload)

    @staticmethod
    def _json_bytes(payload: dict[str, object]) -> bytes:
        return json.dumps(payload, ensure_ascii=False).encode()

    @staticmethod
    def _has_question(initial: dict[str, object], question_id: str) -> bool:
        question = initial_entities(initial).get("questions") or {}
        return isinstance(question, dict) and question_id in question

    @staticmethod
    def _pick_answer_id(initial: dict[str, object], question_id: str) -> str | None:
        state = initial.get("initialState")
        state_dict = state if isinstance(state, dict) else {}
        q_data = state_dict.get("question")
        q_dict = q_data if isinstance(q_data, dict) else {}
        answers = q_dict.get("answers")
        ans_map = answers if isinstance(answers, dict) else {}
        target_ans = ans_map.get(question_id)
        target_dict = target_ans if isinstance(target_ans, dict) else {}
        ids = target_dict.get("ids")
        if not isinstance(ids, list) or not ids or not isinstance(ids[0], dict):
            return None
        value = ids[0].get("target")
        return str(value) if value else None

    def _author(self, data: object) -> Author:
        if isinstance(data, msgspec.Struct):
            data = msgspec.to_builtins(data)
        d = {str(k): v for k, v in data.items()} if isinstance(data, dict) else {}
        raw_name = clean_text(d.get("name"), keep_newlines=False)
        token = clean_text(d.get("url_token"), keep_newlines=False)
        uid = str(d.get("id") or "").strip()
        if raw_name and raw_name != "知乎用户":
            name = raw_name
        elif raw_name:
            suffix = uid[-4:] if uid else token[-8:]
            name = f"匿名知乎用户 {suffix}" if suffix else "匿名知乎用户"
        elif token:
            name = f"知乎用户 {token}"
        else:
            name = "匿名知乎用户"
        avatar = normalize_url(d.get("avatar_url") or d.get("avatarUrl"))
        headline = clean_text(d.get("headline") or d.get("description"), keep_newlines=False)
        return self.create_author(
            name,
            avatar_url=avatar or None,
            description=headline or None,
            uid=uid or token or None,
        )

    async def _content(
        self,
        html_text: str,
        page_url: str,
        content_type: str,
    ) -> tuple[list[dict[str, object]], str]:
        blocks, text = parse_rich_content(html_text, page_url, content_type)
        resolved: list[dict[str, object]] = []
        for block in blocks:
            if block.get("kind") != "video_placeholder":
                resolved.append(block)
                continue
            video = await self._resolve_video(
                str(block.get("value") or ""),
                str(block.get("content_type") or content_type),
            )
            if video is not None:
                resolved.append(
                    {
                        "kind": "video",
                        "url": video.url[0] if video.url else "",
                        "duration": video.duration,
                        "quality": video.quality,
                    }
                )
        return resolved, text

    def _contents(
        self,
        blocks: list[dict[str, object]],
        *,
        header_text: str,
    ) -> list[ContentItem]:
        prefix: list[dict[str, object]] = [{"kind": "text", "value": header_text}] if header_text else []
        contents = blocks_to_contents(
            [*prefix, *blocks],
            image_loader=lambda u: (
                self.create_image_contents([u], headers=self.media_headers, proxy=self.proxy)[0] if u else None
            ),
        )
        videos = self._video_contents(blocks)
        contents.extend(videos)
        return contents

    def _video_contents(
        self,
        blocks: list[dict[str, object]],
    ) -> list[ContentItem]:
        result: list[ContentItem] = []
        seen: set[str] = set()
        for block in blocks:
            if block.get("kind") != "video":
                continue
            url = str(block.get("url") or "")
            if not url or url in seen or not looks_like_video_url(url):
                continue
            seen.add(url)
            result.append(
                self.create_video_content(
                    url,
                    duration=float(str(block.get("duration") or 0)),
                    headers=self.media_headers,
                    proxy=self.proxy,
                )
            )
        return result

    async def _resolve_video(
        self,
        video_id: str,
        content_type: str,
    ) -> PlaylistItem | None:
        if not video_id:
            return None
        try:
            payload = await (await self._get_client()).fetch_api(
                "https://www.zhihu.com/api/v4/video/play_info",
                method="POST",
                json_body={
                    "content_id": video_id,
                    "video_id": video_id,
                    "content_type_str": content_type,
                    "is_only_video": True,
                    "scene_code": "answer_detail_web",
                },
            )
        except ParseException:
            return None
        raw_vp = payload.get("video_play")
        vp_dict = raw_vp if isinstance(raw_vp, dict) else {}
        raw_pl = vp_dict.get("playlist")
        playlist = raw_pl if isinstance(raw_pl, dict) else {}
        mp4 = playlist.get("mp4") if isinstance(playlist, dict) else None
        if not isinstance(mp4, list):
            return None
        preference = self.get_config_value("video_quality", "auto")
        rank = {"FHD": 3, "HD": 2, "SD": 1}
        candidates = [
            item
            for item in mp4
            if isinstance(item, dict)
            and isinstance(item.get("url"), list)
            and item["url"]
            and isinstance(item["url"][0], str)
        ]
        if not candidates:
            return None
        if preference == "auto":
            candidates.sort(
                key=lambda item: rank.get(str(item.get("quality") or "").upper(), 0),
                reverse=True,
            )
        else:
            candidates.sort(key=lambda item: str(item.get("quality") or "").upper() != preference.upper())
        item = candidates[0]
        return PlaylistItem(
            quality=str(item.get("quality") or ""),
            url=[str(item["url"][0])],
            duration=float(str(item.get("duration") or 0)),
        )

    @staticmethod
    def _comment_location(comment: RootComment) -> str | None:
        for tag in comment.comment_tag:
            if tag.type == "ip_info" and tag.text:
                return tag.text
        return None

    @staticmethod
    def _header(
        *,
        title: str | None,
        author: Author | None,
        timestamp: object,
        label: str,
    ) -> str:
        sections: list[str] = []
        if title:
            sections.append(f"标题: {clean_text(title, keep_newlines=False)}")
        if author:
            sections.append(f"{label}: {author.name}")
        stamp = _timestamp(timestamp)
        if stamp:
            sections.append(datetime.fromtimestamp(stamp).strftime("发布时间: %Y-%m-%d %H:%M:%S"))
        return "\n\n".join(sections)

    @staticmethod
    def _meta_header(
        *,
        title: str | None,
        kind: str,
        column: str = "",
    ) -> str:
        tokens = [kind]
        if column:
            tokens.append(column)
        text = " · ".join(token for token in tokens if token)
        if title:
            return f"标题: {clean_text(title, keep_newlines=False)}\n\n{text}"
        return text


def _article_from_legacy(data: dict[str, object]) -> Article:
    author = data.get("author") if isinstance(data.get("author"), dict) else {}
    stats = data.get("reaction") if isinstance(data.get("reaction"), dict) else {}
    stats = stats.get("statistics") if isinstance(stats, dict) else {}
    return Article(
        id=str(data.get("id") or ""),
        title=str(data.get("title") or ""),
        content=str(data.get("content") or ""),
        excerpt=str(data.get("excerpt") or ""),
        created=int(str(data.get("created") or 0)),
        updated=int(str(data.get("updated") or 0)),
        ip_info=str(data.get("ip_info")) if data.get("ip_info") else None,
        author=ZAuthor(
            id=str(author.get("id") or ""),
            url_token=str(author.get("url_token") or author.get("urlToken") or ""),
            name=str(author.get("name") or ""),
            avatar_url=str(author.get("avatar_url") or author.get("avatarUrl") or ""),
            headline=str(author.get("headline") or ""),
        ),
        reaction=Reaction(
            statistics=Statistics(
                comment_count=int(str(stats.get("comment_count") or data.get("commentCount") or 0)),
                down_vote_count=int(str(stats.get("down_vote_count") or data.get("downVoteCount") or 0)),
                favorites=int(str(stats.get("favorites") or data.get("favlistsCount") or 0)),
                like_count=int(str(stats.get("like_count") or data.get("likedCount") or 0)),
                up_vote_count=int(str(stats.get("up_vote_count") or data.get("voteupCount") or 0)),
            )
        ),
        content_need_truncated=bool(data.get("contentNeedTruncated")),
        force_login_when_click_read_more=bool(data.get("forceLoginWhenClickReadMore")),
        column=data.get("column") if isinstance(data.get("column"), dict) else None,
    )


def _answer_from_legacy(data: dict[str, object]) -> Answer:
    author = data.get("author") if isinstance(data.get("author"), dict) else {}
    question = data.get("question") if isinstance(data.get("question"), dict) else {}
    reaction = data.get("reaction") if isinstance(data.get("reaction"), dict) else {}
    stats = reaction.get("statistics") if isinstance(reaction, dict) else {}
    return Answer(
        id=str(data.get("id") or ""),
        content=str(data.get("content") or ""),
        excerpt=str(data.get("excerpt") or ""),
        created_time=int(str(data.get("createdTime") or data.get("created_time") or 0)),
        updated_time=int(str(data.get("updatedTime") or data.get("updated_time") or 0)),
        comment_count=int(str(data.get("commentCount") or data.get("comment_count") or 0)),
        voteup_count=int(str(data.get("voteupCount") or data.get("voteup_count") or 0)),
        thanks_count=int(str(data.get("thanksCount") or data.get("thanks_count") or 0)),
        ip_info=str(data.get("ipInfo") or data.get("ip_info")) if (data.get("ipInfo") or data.get("ip_info")) else None,
        author=ZAuthor(
            id=str(author.get("id") or ""),
            url_token=str(author.get("url_token") or author.get("urlToken") or ""),
            name=str(author.get("name") or ""),
            avatar_url=str(author.get("avatar_url") or author.get("avatarUrl") or ""),
            headline=str(author.get("headline") or ""),
        ),
        question=QuestionSummary(
            id=str(question.get("id") or ""),
            title=str(question.get("title") or ""),
            created=int(str(question.get("created") or 0)),
            updated_time=int(str(question.get("updated_time") or 0)),
        ),
        reaction=Reaction(
            statistics=Statistics(
                comment_count=int(str(stats.get("comment_count") or 0)),
                down_vote_count=int(str(stats.get("down_vote_count") or 0)),
                favorites=int(str(stats.get("favorites") or 0)),
                like_count=int(str(stats.get("like_count") or 0)),
                up_vote_count=int(str(stats.get("up_vote_count") or 0)),
            )
        ),
        content_need_truncated=bool(data.get("contentNeedTruncated")),
        force_login_when_click_read_more=bool(data.get("forceLoginWhenClickReadMore")),
    )


def _question_from_legacy(data: dict[str, object]) -> Question:
    author = data.get("author") if isinstance(data.get("author"), dict) else {}
    return Question(
        id=str(data.get("id") or ""),
        title=str(data.get("title") or ""),
        created=int(str(data.get("created") or 0)),
        updated_time=int(str(data.get("updated_time") or data.get("updatedTime") or 0)),
        detail=str(data.get("detail") or ""),
        excerpt=str(data.get("excerpt") or ""),
        answer_count=int(str(data.get("answerCount") or data.get("answer_count") or 0)),
        visit_count=int(str(data.get("visitCount") or data.get("visit_count") or 0)),
        comment_count=int(str(data.get("commentCount") or data.get("comment_count") or 0)),
        follower_count=int(str(data.get("followerCount") or data.get("follower_count") or 0)),
        voteup_count=int(str(data.get("voteupCount") or data.get("voteup_count") or 0)),
        author=ZAuthor(
            id=str(author.get("id") or ""),
            url_token=str(author.get("url_token") or author.get("urlToken") or ""),
            name=str(author.get("name") or ""),
            avatar_url=str(author.get("avatar_url") or author.get("avatarUrl") or ""),
            headline=str(author.get("headline") or ""),
        ),
    )


def _prepend_text(
    contents: list[ContentItem],
    text: str | None,
) -> list[ContentItem]:
    value = clean_text(text or "")
    if not value:
        return contents
    return [TextContent(value), *contents]
