"""ParserUID 平台解析器基类契约与 @handle 装饰器。"""

from __future__ import annotations

import re
import inspect
from types import FunctionType
from typing import Literal, ClassVar, TypeAlias
from pathlib import Path
from contextvars import ContextVar
from collections.abc import Mapping, Callable, Sequence, Awaitable, Coroutine

import httpx

from .config import ParserItemConfig
from ..core.config import (
    MAX_CARD_IMAGE_BLOCKS,
    proxy_url,
    parser_config,
)
from ..core.models import (
    Platform,
    PathLoader,
    ContentItem,
    FileContent,
    TextContent,
    AudioContent,
    ImageContent,
    LyricContent,
    VideoContent,
    MusicCardInfo,
    ResultSummary,
    DynamicContent,
    LivePhotoContent,
)
from ..media.ffmpeg import merge_to_live_mp4
from ..render.models import (
    Author,
    Metric,
    Comment,
    CardAsset,
    CardBlock,
    Renderable,
    PreviewCard,
    RenderProfile,
)
from ..core.exceptions import ParseException, RedirectException
from ..delivery.models import (
    DeliveryPlan,
    DeliveryEntry,
    DeliveryStage,
    RenderCardItem,
    MediaOrTextItem,
    AlternativeGroup,
    NativeMusicCardItem,
    entries_from_legacy_contents,
)
from ..delivery.sender import send_proxy_context
from ..media.downloader import Downloader, download_image
from ..integrations.ai_models import AiToolSpec

DescriptionSink = Callable[[PreviewCard], Awaitable[None]]
HandlerKind: TypeAlias = Literal["url", "redirect", "text"]
HandlerResult: TypeAlias = DeliveryPlan | Sequence[ContentItem]
HandlerFunc = Callable[[re.Match[str]], Coroutine[object, object, HandlerResult]]
AvatarLoader = Callable[[str], Awaitable[Path]]

_CURRENT_DESC_SINK: ContextVar[tuple[DescriptionSink | None, str | None]] = ContextVar(
    "parser_uid_desc_sink",
    default=(None, None),
)
_COLLECTING_PLAN: ContextVar[bool] = ContextVar("parser_uid_collecting_plan", default=False)
_HANDLER_SPECS_ATTR = "_parser_handler_specs"


def handle(
    keyword: str,
    pattern: str,
    *,
    kind: HandlerKind = "url",
) -> Callable[[HandlerFunc], HandlerFunc]:
    """为解析器处理方法注册关键词、正则表达式与匹配类别。"""
    compiled = re.compile(pattern)

    def decorator(func: HandlerFunc) -> HandlerFunc:
        specs = getattr(func, _HANDLER_SPECS_ATTR, None)
        if specs is None:
            specs = []
            setattr(func, _HANDLER_SPECS_ATTR, specs)
        if isinstance(specs, list):
            specs.append((keyword, compiled, kind))
        return func

    return decorator


class BaseParser:
    """所有平台解析器必须继承的基类。"""

    platform: ClassVar[Platform]

    def __init__(self, config: ParserItemConfig | None = None) -> None:
        self.config = (
            config
            if config is not None
            else ParserItemConfig(
                name=self.platform.name,
                enabled=False,
                values={},
            )
        )
        self.downloader = Downloader()
        self.headers: dict[str, str] = {}
        self._client: httpx.AsyncClient | None = None
        self._client_proxy: str | None = None
        self._curl_client: object | None = None
        self._curl_client_proxy: str | None = None
        self._curl_client_impersonate: str | None = None
        self._handlers: dict[str, tuple[re.Pattern[str], HandlerFunc]] = {}
        self._handler_kinds: dict[str, HandlerKind] = {}
        self._logo_path: Path | None = None
        self._templates_dir: Path | None = None
        self._templates_dir_initialized = False
        self._collect_handlers()

    @property
    def logo_path(self) -> Path | None:
        """返回解析器包根目录中的 logo.png；未提供时为 None。"""
        return self._logo_path

    def set_logo_path(self, path: Path | None) -> None:
        """由注册表注入经校验的包内 logo 路径。"""
        self._logo_path = path

    @property
    def templates_dir(self) -> Path | None:
        """返回解析器包根目录中的 templates/；未注入时仅在包目录内懒探测一次。"""
        if not self._templates_dir_initialized:
            self._templates_dir_initialized = True
            try:
                module_file = inspect.getfile(type(self))
                candidate = Path(module_file).resolve().parent / "templates"
                if candidate.is_dir():
                    self._templates_dir = candidate
            except (TypeError, OSError):
                self._templates_dir = None
        return self._templates_dir

    def set_templates_dir(self, path: Path | None) -> None:
        """由注册表注入经校验的包内 templates/ 目录。"""
        self._templates_dir = path
        self._templates_dir_initialized = True

    def build_ai_tools(self) -> Sequence[AiToolSpec]:
        """声明本解析器提供给 AI 的工具；注册由插件统一完成。"""
        return ()

    def get_config_value(self, key: str, default: str = "") -> str:
        """安全读取解析器专属用户配置项字符串。"""
        raw = self.config.values.get(key)
        return str(raw) if raw is not None else default

    @property
    def proxy(self) -> str | None:
        """按解析器开关返回全局代理地址，关闭或未配置时直连。"""
        enabled = self.config.values.get("use_proxy")
        if enabled is not True:
            return None
        return proxy_url()

    @property
    def card_image_limit(self) -> int:
        """预览卡片正文图片数量上限，0 表示不限制。"""
        return MAX_CARD_IMAGE_BLOCKS

    def _collect_handlers(self) -> None:
        seen_names: set[str] = set()
        collected: list[tuple[str, re.Pattern[str], HandlerFunc, HandlerKind]] = []
        seen_keywords: dict[str, int] = {}
        for parser_type in type(self).__mro__:
            for attr_name, attr in vars(parser_type).items():
                if attr_name in seen_names or attr_name.startswith("_BaseParser__"):
                    continue
                seen_names.add(attr_name)
                if not isinstance(attr, FunctionType):
                    continue
                specs = attr.__dict__.get(_HANDLER_SPECS_ATTR)
                if not isinstance(specs, list):
                    continue
                handler = attr.__get__(self, type(self))
                for item in specs:
                    if not isinstance(item, tuple) or len(item) not in {2, 3}:
                        continue
                    keyword, pattern = item[0], item[1]
                    raw_kind = item[2] if len(item) == 3 else "url"
                    if not (isinstance(keyword, str) and isinstance(pattern, re.Pattern)):
                        continue
                    kind: HandlerKind = raw_kind if raw_kind in {"url", "redirect", "text"} else "url"
                    entry = (keyword, pattern, handler, kind)
                    existing_index = seen_keywords.get(keyword)
                    if existing_index is not None:
                        collected[existing_index] = entry
                    else:
                        seen_keywords[keyword] = len(collected)
                        collected.append(entry)
        collected.sort(key=lambda item: len(item[0]), reverse=True)
        for keyword, pattern, handler, kind in collected:
            self._handlers[keyword] = (pattern, handler)
            self._handler_kinds[keyword] = kind

    @classmethod
    def get_registered_specs(cls) -> list[tuple[str, re.Pattern[str]]]:
        """收集当前类声明的所有关键词与正则规则。"""
        results: list[tuple[str, re.Pattern[str]]] = []
        for attr_name in dir(cls):
            attr = getattr(cls, attr_name)
            if not callable(attr):
                continue
            specs = getattr(attr, _HANDLER_SPECS_ATTR, None)
            if not isinstance(specs, list):
                continue
            for item in specs:
                if isinstance(item, tuple) and len(item) in {2, 3}:
                    keyword, pattern = item[0], item[1]
                    if isinstance(keyword, str) and isinstance(pattern, re.Pattern):
                        results.append((keyword, pattern))
        return results

    @classmethod
    async def active_instance(cls) -> BaseParser | None:
        """返回注册表中该平台的实例，未启用时返回 None。"""
        from ..core.runtime import get_runtime

        runtime = await get_runtime()
        parser = runtime.registry.get(cls.platform.name)
        return parser if isinstance(parser, cls) else None

    async def get_client(self, proxy: str | None = None) -> httpx.AsyncClient:
        """获取或创建该解析器持有的标准异步 HTTP 会话。"""
        effective_proxy = self.proxy if proxy is None else proxy
        if self._client is not None and not self._client.is_closed and self._client_proxy != effective_proxy:
            await self._client.aclose()
            self._client = None
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(30.0, connect=10.0),
                follow_redirects=True,
                proxy=effective_proxy,
            )
            self._client_proxy = effective_proxy
        return self._client

    async def get_curl_client(self, impersonate: str = "chrome") -> object:
        """获取支持 TLS 指纹伪装的 curl_cffi 异步会话。"""
        effective_proxy = self.proxy
        if self._curl_client is not None and (
            self._curl_client_proxy != effective_proxy or self._curl_client_impersonate != impersonate
        ):
            await self._close_curl_client()
        if self._curl_client is None:
            try:
                from curl_cffi.requests import AsyncSession
            except ImportError as exc:
                raise RuntimeError(f"平台 {self.platform.name} 需要 TLS 指纹伪装，请先安装 curl_cffi") from exc
            self._curl_client = AsyncSession(
                impersonate=impersonate,
                proxy=effective_proxy,
            )
            self._curl_client_proxy = effective_proxy
            self._curl_client_impersonate = impersonate
        return self._curl_client

    async def get_redirect_url(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
    ) -> str:
        """追踪短链单次重定向并返回最终 URL。"""
        client = await self.get_client()
        try:
            response = await client.head(url, headers=headers)
            return str(response.url)
        except Exception as exc:
            raise RedirectException(f"重定向解析失败：{exc}") from exc

    async def get_final_url(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
    ) -> str:
        """追踪完整重定向链条获取最终有效 URL。"""
        chain = await self.get_redirect_chain(url, headers=headers)
        return chain[-1]

    async def get_redirect_chain(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
    ) -> list[str]:
        """返回包含入口与全部跳转页面的完整 URL 链。"""
        client = await self.get_client()
        try:
            response = await client.get(url, headers=headers)
        except Exception as exc:
            raise RedirectException(f"多次重定向解析失败：{exc}") from exc
        chain = [str(history.url) for history in response.history]
        final_url = str(response.url)
        if not chain or chain[-1] != final_url:
            chain.append(final_url)
        return chain

    def match_handler(
        self,
        text: str,
        *,
        include_redirect: bool = False,
        include_text: bool = False,
    ) -> tuple[str, re.Match[str], HandlerFunc] | None:
        """按关键词长度降序匹配处理器；默认仅匹配普通 URL 规则。"""
        for keyword, (pattern, handler) in self._handlers.items():
            kind = self._handler_kinds[keyword]
            if kind == "redirect" and not include_redirect:
                continue
            if kind == "text" and not include_text:
                continue
            if keyword in text:
                matched = pattern.search(text)
                if matched is not None:
                    return keyword, matched, handler
        return None

    async def dispatch_urls(
        self,
        urls: Sequence[str],
        *,
        include_redirect: bool = False,
        include_text: bool = False,
        not_found_error: str | None = None,
    ) -> HandlerResult:
        """按顺序在候选 URL 中匹配并执行首个命中的处理器。"""
        for candidate in urls:
            hit = self.match_handler(
                candidate,
                include_redirect=include_redirect,
                include_text=include_text,
            )
            if hit is not None:
                _keyword, matched, handler = hit
                return await handler(matched)
        if not_found_error is not None:
            raise ParseException(not_found_error)
        fallback = urls[0] if urls else ""
        raise ParseException(f"重定向后的 URL 未能匹配任何已知规则：{fallback}")

    async def parse_with_redirect(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        scan_chain: bool = False,
        not_found_error: str | None = None,
    ) -> HandlerResult:
        """追踪重定向并匹配当前解析器的普通 URL 规则。"""
        if scan_chain:
            chain = await self.get_redirect_chain(url, headers=headers)
            candidates: Sequence[str] = tuple(reversed(chain))
        else:
            candidates = (await self.get_final_url(url, headers=headers),)
        return await self.dispatch_urls(
            candidates,
            include_redirect=False,
            include_text=False,
            not_found_error=not_found_error,
        )

    async def download_image(self, url: str) -> Path:
        """复用插件统一缓存下载图片。"""
        return await download_image(url, proxy=self.proxy)

    def build_card(
        self,
        *,
        title: str,
        card_type: str = "common",
        author: Author | None = None,
        text: str = "",
        url: str | None = None,
        cover: Path | None = None,
        cover_url: str | None = None,
        cover_headers: Mapping[str, str] | None = None,
        blocks: tuple[CardBlock, ...] = (),
        metrics: tuple[Metric, ...] = (),
        comments: tuple[Comment, ...] = (),
        extra_info: str | None = None,
        timestamp: int | str | None = None,
        repost: PreviewCard | None = None,
        video_duration: str | None = None,
        video_quality: str | None = None,
        view: str | None = None,
        view_data: object | None = None,
        view_assets: tuple[CardAsset, ...] = (),
        render_profile: RenderProfile | None = None,
    ) -> PreviewCard:
        """构建带平台身份与随包模板目录的预览卡片数据对象。"""
        return PreviewCard(
            platform_name=self.platform.name,
            platform_display_name=self.platform.display_name,
            platform_logo_path=self.logo_path,
            title=title,
            text=text,
            author=author,
            source_url=url,
            timestamp=str(timestamp) if timestamp is not None else None,
            cover_path=cover,
            cover_url=cover_url,
            cover_headers=dict(cover_headers) if cover_headers else {},
            blocks=blocks,
            metrics=metrics,
            comments=comments,
            extra_info=extra_info,
            repost=repost,
            video_duration=video_duration,
            video_quality=video_quality,
            card_type=card_type,
            view=view,
            view_data=view_data,
            view_assets=view_assets,
            template_dir=self.templates_dir,
            render_profile=render_profile,
        )

    async def send_info(
        self,
        *,
        title: str,
        card_type: str = "common",
        author: Author | None = None,
        text: str = "",
        url: str | None = None,
        cover: Path | None = None,
        cover_url: str | None = None,
        cover_headers: dict[str, str] | None = None,
        blocks: tuple[CardBlock, ...] = (),
        metrics: tuple[Metric, ...] = (),
        comments: tuple[Comment, ...] = (),
        extra_info: str | None = None,
        timestamp: int | str | None = None,
        repost: PreviewCard | None = None,
        video_duration: str | None = None,
        video_quality: str | None = None,
        view: str | None = None,
        view_data: object | None = None,
        view_assets: tuple[CardAsset, ...] = (),
        render_profile: RenderProfile | None = None,
    ) -> None:
        """统一入口：构造预览卡片并通过调度上下文的 sink 发送。"""
        collecting = _COLLECTING_PLAN.get()
        if not collecting and not bool(parser_config.get_config("send_render_preview").data):
            return
        sink, proxy = _CURRENT_DESC_SINK.get()
        if sink is None:
            return
        card = self.build_card(
            title=title,
            card_type=card_type,
            author=author,
            text=text,
            url=url,
            cover=cover,
            cover_url=cover_url,
            cover_headers=cover_headers,
            blocks=blocks,
            metrics=metrics,
            comments=comments,
            extra_info=extra_info,
            timestamp=timestamp,
            repost=repost,
            video_duration=video_duration,
            video_quality=video_quality,
            view=view,
            view_data=view_data,
            view_assets=view_assets,
            render_profile=render_profile,
        )
        if collecting:
            await sink(card)
            return
        token = _CURRENT_DESC_SINK.set((sink, proxy))
        send_variable = send_proxy_context()
        send_token = send_variable.set(proxy)
        try:
            await sink(card)
        finally:
            send_variable.reset(send_token)
            _CURRENT_DESC_SINK.reset(token)

    def result(self, contents: Sequence[ContentItem]) -> list[ContentItem]:
        """按顺序返回最终内容队列。"""
        if not _COLLECTING_PLAN.get() and not bool(parser_config.get_config("send_parse_result").data):
            return []
        return list(contents)

    def plan(
        self,
        *,
        card: Renderable | None = None,
        cards: Sequence[Renderable] = (),
        items: Sequence[ContentItem | DeliveryEntry] = (),
        stages: Sequence[DeliveryStage] = (),
        summary: ResultSummary | None = None,
    ) -> DeliveryPlan:
        """构建声明式投递计划，自动绑定当前解析器代理。"""
        if stages:
            return DeliveryPlan(
                stages=tuple(stages),
                summary=summary,
                proxy=self.proxy,
            )

        built_stages: list[DeliveryStage] = []
        all_cards: list[Renderable] = []
        if card is not None:
            all_cards.append(card)
        all_cards.extend(cards)
        if all_cards:
            built_stages.append(
                DeliveryStage(
                    name="preview",
                    entries=tuple(RenderCardItem(card=item) for item in all_cards),
                    required_config_flag="send_render_preview",
                )
            )

        if items:
            normalized_entries: list[DeliveryEntry] = []
            pending_legacy: list[ContentItem] = []

            def flush_legacy() -> None:
                if pending_legacy:
                    normalized_entries.extend(entries_from_legacy_contents(pending_legacy))
                    pending_legacy.clear()

            for item in items:
                if isinstance(item, RenderCardItem | MediaOrTextItem | NativeMusicCardItem | AlternativeGroup):
                    flush_legacy()
                    normalized_entries.append(item)
                else:
                    pending_legacy.append(item)
            flush_legacy()
            if normalized_entries:
                built_stages.append(
                    DeliveryStage(
                        name="content",
                        entries=tuple(normalized_entries),
                        required_config_flag="send_parse_result",
                    )
                )

        return DeliveryPlan(
            stages=tuple(built_stages),
            summary=summary,
            proxy=self.proxy,
        )

    def card_only(
        self,
        card: Renderable,
        *,
        summary: ResultSummary | None = None,
    ) -> DeliveryPlan:
        """快捷构造仅包含单张预览卡片的投递计划。"""
        return self.plan(card=card, summary=summary)

    def build_music_entries(
        self,
        audio: AudioContent,
        *,
        music_card: MusicCardInfo | None = None,
        lyric: str = "",
    ) -> tuple[DeliveryEntry, ...]:
        """构建标准音乐投递项：可选原生音乐卡片 + 音频 + 条件跳过歌词。"""
        entries: list[DeliveryEntry] = []
        if music_card is not None:
            entries.append(NativeMusicCardItem(info=music_card))
        entries.append(MediaOrTextItem(content=audio))
        if lyric:
            entries.append(
                MediaOrTextItem(
                    content=self.create_lyric_content(lyric),
                    tags=frozenset({"lyric"}),
                    skip_if_delivered=("music_card",),
                )
            )
        return tuple(entries)

    def create_text_content(self, text: str) -> TextContent:
        return TextContent(text)

    def create_lyric_content(self, text: str) -> LyricContent:
        return LyricContent(text)

    def create_image_content(
        self,
        path: Path | None = None,
        loader: PathLoader | None = None,
    ) -> ImageContent:
        return ImageContent(path, loader)

    def create_image_contents(
        self,
        urls: Sequence[str],
        *,
        headers: dict[str, str] | None = None,
        proxy: str | None = None,
    ) -> list[ImageContent]:
        """批量构建延迟下载的图片内容列表。"""
        results: list[ImageContent] = []
        for target_url in urls:
            current_url = target_url

            async def _load_img(url: str = current_url) -> Path:
                return await self.downloader.download_image(url, headers=headers, proxy=proxy)

            results.append(ImageContent(None, _load_img))
        return results

    def create_dynamic_contents(
        self,
        urls: Sequence[str],
        *,
        headers: dict[str, str] | None = None,
        proxy: str | None = None,
    ) -> list[DynamicContent]:
        """批量构建动图/动态内容列表。"""
        results: list[DynamicContent] = []
        for target_url in urls:
            current_url = target_url

            async def _load_dynamic(url: str = current_url) -> Path:
                return await self.downloader.download_file(
                    url,
                    headers=headers,
                    proxy=proxy,
                )

            results.append(DynamicContent(None, _load_dynamic))
        return results

    def create_video_content(
        self,
        url_or_path: str | Path | None,
        loader: PathLoader | None = None,
        *,
        cover: Path | None = None,
        duration: float = 0.0,
        headers: dict[str, str] | None = None,
        proxy: str | None = None,
        fallback_urls: Sequence[str] | None = None,
    ) -> VideoContent:
        """构建延迟下载的视频内容。"""
        if loader is not None:
            return VideoContent(None, loader, cover=cover, duration=duration)
        if isinstance(url_or_path, Path):
            return VideoContent(url_or_path, cover=cover, duration=duration)
        if url_or_path is None:
            raise ValueError("视频内容必须提供 URL、本地路径或加载器")

        async def _load_video() -> Path:
            return await self.downloader.download_video(
                url_or_path,
                headers=headers,
                proxy=proxy,
                fallback_urls=fallback_urls,
            )

        return VideoContent(None, _load_video, cover=cover, duration=duration)

    def create_live_photo_content(
        self,
        video_url: str,
        image_url: str,
        *,
        cover: Path | None = None,
        duration: float = 0.0,
        bgm_url: str | None = None,
        headers: dict[str, str] | None = None,
        proxy: str | None = None,
        fallback_urls: Sequence[str] | None = None,
        loop: int = 3,
    ) -> LivePhotoContent | ImageContent:
        """构建实况内容：默认返回静态图片，开启配置后合成视频。"""
        if not bool(parser_config.get_config("send_live_photo_as_video").data):
            return self.create_image_contents([image_url], headers=headers, proxy=proxy)[0]

        async def _load_live() -> Path:
            video_path = await self.downloader.download_video(
                video_url,
                headers=headers,
                proxy=proxy,
                fallback_urls=fallback_urls,
            )
            try:
                image_path = await self.downloader.download_image(
                    image_url,
                    headers=headers,
                    proxy=proxy,
                )
                bgm_path = (
                    await self.downloader.download_audio(bgm_url, headers=headers, proxy=proxy)
                    if bgm_url is not None
                    else None
                )
                output = video_path.with_name(f"{video_path.stem}_live.mp4")
                if output.is_file():
                    return output
                return await merge_to_live_mp4(
                    image_path=image_path,
                    video_path=video_path,
                    output_path=output,
                    bgm_path=bgm_path,
                )
            except Exception:
                return video_path

        return LivePhotoContent(None, _load_live, cover=cover, duration=duration, loop=loop)

    def create_audio_content(
        self,
        path: Path | None = None,
        loader: PathLoader | None = None,
        *,
        duration: float = 0.0,
        music_card: MusicCardInfo | None = None,
    ) -> AudioContent:
        return AudioContent(path, loader, duration=duration, music_card=music_card)

    def create_file_content(
        self,
        path: Path | None = None,
        loader: PathLoader | None = None,
        *,
        name: str | None = None,
    ) -> FileContent:
        return FileContent(path, loader, name=name)

    def create_author(
        self,
        name: str,
        avatar_url: str | None = None,
        description: str | None = None,
        *,
        uid: str | None = None,
        avatar_headers: Mapping[str, str] | None = None,
        metrics: tuple[Metric, ...] = (),
    ) -> Author:
        """构建作者信息对象。"""
        return Author(
            name=name,
            description=description,
            uid=uid,
            avatar_url=avatar_url,
            avatar_headers=avatar_headers or {},
            metrics=metrics,
        )

    async def parse_plan(
        self,
        keyword: str,
        searched: re.Match[str],
    ) -> DeliveryPlan:
        """无副作用解析入口：统一返回声明式 DeliveryPlan。"""
        if keyword not in self._handlers:
            raise ParseException(f"未注册的关键词：{keyword}")
        _, handler = self._handlers[keyword]
        collected_cards: list[PreviewCard] = []

        async def collect_card(card: PreviewCard) -> None:
            collected_cards.append(card)

        sink_token = _CURRENT_DESC_SINK.set((collect_card, self.proxy))
        collect_token = _COLLECTING_PLAN.set(True)
        try:
            raw = await handler(searched)
        finally:
            _COLLECTING_PLAN.reset(collect_token)
            _CURRENT_DESC_SINK.reset(sink_token)

        if isinstance(raw, DeliveryPlan):
            stages = list(raw.stages)
            if collected_cards:
                stages.insert(
                    0,
                    DeliveryStage(
                        name="preview",
                        entries=tuple(RenderCardItem(card=item) for item in collected_cards),
                        required_config_flag="send_render_preview",
                    ),
                )
            return DeliveryPlan(
                stages=tuple(stages),
                summary=raw.summary,
                proxy=raw.proxy if raw.proxy is not None else self.proxy,
            )

        return self.plan(cards=collected_cards, items=raw)

    async def parse(
        self,
        keyword: str,
        searched: re.Match[str],
        *,
        desc_sink: DescriptionSink | None = None,
    ) -> Sequence[ContentItem]:
        """兼容入口：绑定 sink 调用处理器，并自动展平 DeliveryPlan 结果。"""
        if keyword not in self._handlers:
            raise ParseException(f"未注册的关键词：{keyword}")
        _, handler = self._handlers[keyword]
        token = _CURRENT_DESC_SINK.set((desc_sink, self.proxy))
        try:
            raw = await handler(searched)
        finally:
            _CURRENT_DESC_SINK.reset(token)

        if not isinstance(raw, DeliveryPlan):
            return raw

        contents: list[ContentItem] = []
        send_preview = bool(parser_config.get_config("send_render_preview").data)
        send_result = bool(parser_config.get_config("send_parse_result").data)
        for stage in raw.stages:
            if stage.required_config_flag == "send_render_preview" and not send_preview:
                continue
            if stage.required_config_flag == "send_parse_result" and not send_result:
                continue
            for entry in stage.entries:
                if isinstance(entry, RenderCardItem):
                    if desc_sink is not None and isinstance(entry.card, PreviewCard):
                        send_variable = send_proxy_context()
                        send_token = send_variable.set(raw.proxy if raw.proxy is not None else self.proxy)
                        try:
                            await desc_sink(entry.card)
                        finally:
                            send_variable.reset(send_token)
                elif isinstance(entry, MediaOrTextItem):
                    contents.append(entry.content)
                elif isinstance(entry, AlternativeGroup):
                    for candidate in entry.candidates:
                        if isinstance(candidate, MediaOrTextItem):
                            contents.append(candidate.content)
        return contents

    async def close(self) -> None:
        """释放网络会话等长生命周期资源。"""
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
            self._client = None
        self._client_proxy = None
        await self._close_curl_client()
        await self.downloader.close()

    async def _close_curl_client(self) -> None:
        if self._curl_client is not None and hasattr(self._curl_client, "close"):
            close_method = getattr(self._curl_client, "close")
            if callable(close_method):
                close_result = close_method()
                if hasattr(close_result, "__await__"):
                    await close_result
        self._curl_client = None
        self._curl_client_proxy = None
        self._curl_client_impersonate = None
