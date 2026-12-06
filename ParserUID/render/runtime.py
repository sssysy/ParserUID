"""ParserUID 统一卡片渲染运行时、5 级模板路由与并发资产管线。"""

from __future__ import annotations

import io
import re
import sys
import asyncio
import inspect
import importlib
import threading
import importlib.util
from types import ModuleType
from typing import TYPE_CHECKING, Final, Literal
from pathlib import Path
from dataclasses import dataclass
from collections.abc import Mapping, Callable, Awaitable

import httpx
import aiofiles.ospath
from PIL import Image, ImageDraw
from jinja2 import Template, Environment, FileSystemLoader, select_autoescape

from gsuid_core.pool import to_thread

from .models import (
    VIDEO_DARK_PROFILE,
    COMMON_LIGHT_PROFILE,
    Author,
    Comment,
    CardAsset,
    CardBlock,
    ImageBlock,
    Renderable,
    PreviewCard,
    CommentReply,
    RawImageCard,
    ResolvedRenderProfile,
    merge_render_profile,
)
from .helpers import (
    MAX_RENDER_EDGE,
    circle,
    data_uri,
    fit_width,
    read_rgba,
    encode_png,
)
from .registry import (
    SkinPackage,
    SkinManifest,
    resolve_skin_pack,
    metric_color_from_maps,
    load_parser_template_bundle,
)
from ..core.paths import (
    BUILTIN_SKINS_DIR,
    BUILTIN_PARSERS_DIR,
    THIRDPARTY_PARSERS_DIR,
)
from ..core.config import parser_config
from ..core.exceptions import DownloadException
from ..media.downloader import download_image

if TYPE_CHECKING:
    import pytakumi

CARD_WIDTH: Final = 620
CARD_OUTPUT_WIDTH: Final = 1000
VIDEO_WIDTH: Final = 1000
PREVIEW_LIGHT_BACKGROUND: Final = (248, 250, 252)
PREVIEW_DARK_BACKGROUND: Final = (8, 9, 11)
_ASSET_FETCH_CONCURRENCY: Final = 4

_configured_families: tuple[str, ...] = ()

type SkinContextCallable = Callable[..., Awaitable[Mapping[str, object]] | Mapping[str, object]]


@dataclass(frozen=True, slots=True)
class _ResolvedTemplate:
    """5 级模板路由命中的具体模板包、文件与渲染参数。"""

    source: Literal["skin", "parser"]
    package_name: str
    is_thirdparty_skin: bool
    template_dir: Path
    template_name: str
    metric_color: str
    profile: ResolvedRenderProfile


def configure_render_fonts(
    fonts: list[tuple[str, bytes]],
    families: tuple[str, ...],
) -> None:
    """启动时注册自定义字体，并记录 CSS 优先使用的字体栈。"""
    global _configured_families
    _configured_families = families
    if not fonts:
        return
    from gsuid_core.utils.html_render import _ensure_renderer

    _ensure_renderer(extra_fonts=[(data, name) for name, data in fonts], force=True)


def _render_font_stack() -> list[str]:
    stack = list(_configured_families)
    for name in ("MiSans", "Twemoji Mozilla"):
        if name not in stack:
            stack.append(name)
    return stack


def _with_render_font_css(html: str) -> str:
    """覆盖模板中的 body 字体声明；同名规则后写者胜出。"""
    if not _configured_families:
        return html
    names = ", ".join(f'"{name}"' for name in _configured_families)
    rule = f'body{{font-family:{names},"MiSans"}}'
    closing = html.lower().rfind("</style>")
    if closing < 0:
        return f"<style>{rule}</style>{html}"
    return f"{html[:closing]} {rule}{html[closing:]}"


def _base_profile_for_template(card: PreviewCard, template_key: str) -> ResolvedRenderProfile:
    if template_key == "video" or (template_key in {"default", "common"} and card.is_video):
        return VIDEO_DARK_PROFILE
    return COMMON_LIGHT_PROFILE


def _resolve_skin_platform_template(card: PreviewCard, manifest: SkinManifest) -> tuple[str, str] | None:
    """检查皮肤包是否显式覆写了当前平台或平台子视图（优先级 1 & 2）。"""
    if card.view:
        view_key = f"{card.platform_name}:{card.view}"
        if view_key in manifest.templates:
            return view_key, manifest.templates[view_key]
    if card.platform_name in manifest.templates:
        return card.platform_name, manifest.templates[card.platform_name]
    platform_file = f"{card.platform_name}.html"
    for key, filename in manifest.templates.items():
        if filename == platform_file:
            return key, filename
    return None


_CONTEXT_LOCK: Final = threading.Lock()
_CONTEXT_CACHE: dict[Path, tuple[int, int, SkinContextCallable]] = {}


def _safe_module_segment(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]", "_", name)
    if not cleaned or cleaned[0].isdigit():
        return f"_{cleaned}"
    return cleaned


def _resolve_render_target(
    card: PreviewCard,
    package: SkinPackage,
) -> _ResolvedTemplate:
    """按 5 级路由确定最终渲染模板包、文件名与画布配置。"""
    manifest = package.manifest

    # 1 & 2. 皮肤包显式覆写 <platform>:<view> 或 <platform>
    skin_override = _resolve_skin_platform_template(card, manifest)
    if skin_override is not None:
        key, template_name = skin_override
        base = _base_profile_for_template(card, key)
        manifest_profile = manifest.profiles[template_name] if template_name in manifest.profiles else None
        return _ResolvedTemplate(
            source="skin",
            package_name=package.name,
            is_thirdparty_skin=package.source == "thirdparty",
            template_dir=package.pack_dir,
            template_name=template_name,
            metric_color=metric_color_from_maps(manifest.metric_colors, manifest.templates, template_name),
            profile=merge_render_profile(base, manifest_profile, card.render_profile),
        )

    # 3. 解析器随包自带 templates/（单包自包含）
    if card.template_dir is not None:
        bundle = load_parser_template_bundle(
            card.template_dir,
            card.platform_name,
            allowed_roots=(BUILTIN_PARSERS_DIR, THIRDPARTY_PARSERS_DIR),
        )
        selected_key: str | None = None
        if card.view and card.view in bundle.templates:
            selected_key = card.view
        elif "default" in bundle.templates:
            selected_key = "default"
        elif "card" in bundle.templates:
            selected_key = "card"
        if selected_key is not None:
            template_name = bundle.templates[selected_key]
            base = _base_profile_for_template(card, selected_key)
            bundle_profile = bundle.profiles[template_name] if template_name in bundle.profiles else None
            return _ResolvedTemplate(
                source="parser",
                package_name=bundle.name,
                is_thirdparty_skin=False,
                template_dir=bundle.templates_dir,
                template_name=template_name,
                metric_color=metric_color_from_maps(bundle.metric_colors, bundle.templates, template_name),
                profile=merge_render_profile(base, bundle_profile, card.render_profile),
            )

    # 4 & 5. 皮肤包通用卡型（显式非默认 card_type / video / common） -> default 兜底
    selected_key = "default"
    if card.card_type != "common" and card.card_type in manifest.templates:
        selected_key = card.card_type
    elif card.is_video and "video" in manifest.templates:
        selected_key = "video"
    elif card.card_type in manifest.templates:
        selected_key = card.card_type
    template_name = manifest.templates[selected_key]
    base = _base_profile_for_template(card, selected_key)
    manifest_profile = manifest.profiles[template_name] if template_name in manifest.profiles else None
    return _ResolvedTemplate(
        source="skin",
        package_name=package.name,
        is_thirdparty_skin=package.source == "thirdparty",
        template_dir=package.pack_dir,
        template_name=template_name,
        metric_color=metric_color_from_maps(manifest.metric_colors, manifest.templates, template_name),
        profile=merge_render_profile(base, manifest_profile, card.render_profile),
    )


def _skin_environment(pack_dir: Path) -> Environment:
    return Environment(
        loader=FileSystemLoader(pack_dir),
        autoescape=select_autoescape(("html", "xml")),
        trim_blocks=True,
        lstrip_blocks=True,
    )


def _ensure_namespace_package(parent_name: str, module_name: str, search_dir: Path) -> None:
    """为第三方皮肤或解析器模板目录建立受控命名空间，支持相对导入。"""
    if parent_name not in sys.modules:
        parent_mod = ModuleType(parent_name)
        parent_mod.__path__ = []
        parent_mod.__package__ = parent_name
        sys.modules[parent_name] = parent_mod
    if module_name in sys.modules:
        sys.modules[module_name].__path__ = [str(search_dir)]
        return
    module = ModuleType(module_name)
    module.__path__ = [str(search_dir)]
    module.__package__ = module_name
    sys.modules[module_name] = module
    setattr(sys.modules[parent_name], module_name.rsplit(".", 1)[-1], module)


@to_thread
def _load_context_callable(target: _ResolvedTemplate) -> SkinContextCallable | None:
    """在工作线程中加载皮肤包或解析器模板包的可选 context.py。"""
    context_file = target.template_dir / "context.py"
    if not context_file.is_file():
        return None
    stat = context_file.stat()
    cache_key = context_file.resolve()
    safe_pkg = _safe_module_segment(target.package_name)

    with _CONTEXT_LOCK:
        if cache_key in _CONTEXT_CACHE:
            mtime_ns, size, cached_func = _CONTEXT_CACHE[cache_key]
            if mtime_ns == stat.st_mtime_ns and size == stat.st_size:
                return cached_func

        if target.source == "skin":
            if target.is_thirdparty_skin:
                # 与内置 pack.<name> 保持相同三层深度，避免污染内置 render.pack 命名空间。
                parent_name = f"{__package__}._thirdparty_skins"
                pkg_name = f"{parent_name}.{safe_pkg}"
                _ensure_namespace_package(parent_name, pkg_name, target.template_dir)
            else:
                parent_name = f"{__package__}.pack"
                importlib.import_module(parent_name)
                pkg_name = f"{parent_name}.{safe_pkg}"
                if safe_pkg != target.package_name:
                    _ensure_namespace_package(parent_name, pkg_name, target.template_dir)
        else:
            parent_name = f"{__package__}._parser_templates"
            pkg_name = f"{parent_name}.{safe_pkg}"
            _ensure_namespace_package(parent_name, pkg_name, target.template_dir)

        module_name = f"{pkg_name}.context"
        spec = importlib.util.spec_from_file_location(module_name, context_file)
        if spec is None or spec.loader is None:
            raise ValueError(f"无法加载模板 context.py：{target.template_dir.name}")
        module = importlib.util.module_from_spec(spec)
        had_previous = module_name in sys.modules
        previous_module = sys.modules[module_name] if had_previous else None
        sys.modules[module_name] = module
        try:
            spec.loader.exec_module(module)
            if "prepare_context" not in module.__dict__:
                raise ValueError(f"模板 context.py 缺少 prepare_context：{target.template_dir.name}")
            function = module.__dict__["prepare_context"]
            if not callable(function):
                raise ValueError(f"prepare_context 不可调用：{target.template_dir.name}")
        except Exception:
            if previous_module is not None:
                sys.modules[module_name] = previous_module
            else:
                sys.modules.pop(module_name, None)
            raise
        _CONTEXT_CACHE[cache_key] = (stat.st_mtime_ns, stat.st_size, function)
        return function


def _build_prepare_kwargs(
    prepare: SkinContextCallable,
    *,
    proxy: str | None,
    metric_color: str,
    data: object,
    assets: Mapping[str, str],
    template_name: str,
) -> dict[str, object]:
    params = inspect.signature(prepare).parameters
    available: dict[str, object] = {
        "proxy": proxy,
        "metric_color": metric_color,
        "data": data,
        "assets": assets,
        "template_name": template_name,
    }
    return {key: value for key, value in available.items() if key in params}


@to_thread
def _invoke_sync_prepare(
    prepare: SkinContextCallable,
    card: PreviewCard,
    kwargs: Mapping[str, object],
) -> Mapping[str, object] | Awaitable[Mapping[str, object]]:
    return prepare(card, **kwargs)


async def _prepare_context(
    card: PreviewCard,
    target: _ResolvedTemplate,
    *,
    proxy: str | None,
    asset_uris: Mapping[str, str],
) -> Mapping[str, object]:
    """执行模板包可选的 context.py 数据准备；HTML 始终保留在 Jinja 模板中。"""
    base_context: dict[str, object] = {
        "card": card,
        "data": card.view_data,
        "assets": asset_uris,
        "footer": target.profile.footer,
        "metric_color": target.metric_color,
        "template_name": target.template_name,
    }
    prepare = await _load_context_callable(target)
    if prepare is None:
        return base_context
    kwargs = _build_prepare_kwargs(
        prepare,
        proxy=proxy,
        metric_color=target.metric_color,
        data=card.view_data,
        assets=asset_uris,
        template_name=target.template_name,
    )
    if inspect.iscoroutinefunction(prepare):
        result = await prepare(card, **kwargs)
    else:
        raw_result = await _invoke_sync_prepare(prepare, card, kwargs)
        result = await raw_result if inspect.isawaitable(raw_result) else raw_result
    if not isinstance(result, Mapping):
        raise ValueError(f"prepare_context 必须返回映射：{target.template_dir.name}")
    return {**base_context, **result, "metric_color": target.metric_color, "template_name": target.template_name}


async def _download_asset_safely(
    url: str | None,
    current_path: Path | None,
    *,
    proxy: str | None,
    semaphore: asyncio.Semaphore,
    headers: Mapping[str, str] | None = None,
) -> Path | None:
    if current_path is not None and await aiofiles.ospath.isfile(current_path):
        return current_path
    if url is None:
        return None
    async with semaphore:
        try:
            return await download_image(
                url,
                headers=dict(headers) if headers else None,
                proxy=proxy,
            )
        except (httpx.HTTPError, DownloadException, OSError, ValueError):
            return None


async def _ensure_card_assets_with_sem(
    card: PreviewCard,
    *,
    proxy: str | None,
    semaphore: asyncio.Semaphore,
) -> PreviewCard:
    async def fetch_cover() -> Path | None:
        return await _download_asset_safely(
            card.cover_url,
            card.cover_path,
            proxy=proxy,
            semaphore=semaphore,
            headers=card.cover_headers,
        )

    async def fetch_author() -> Author | None:
        author = card.author
        if author is None:
            return None
        avatar_path = await _download_asset_safely(
            author.avatar_url,
            author.avatar_path,
            proxy=proxy,
            semaphore=semaphore,
            headers=author.avatar_headers,
        )
        return Author(
            name=author.name,
            description=author.description,
            uid=author.uid,
            avatar_path=avatar_path,
            avatar_url=author.avatar_url,
            avatar_headers=author.avatar_headers,
            metrics=author.metrics,
        )

    async def fetch_block(block: CardBlock) -> CardBlock:
        if not isinstance(block, ImageBlock):
            return block
        block_path = await _download_asset_safely(
            block.url,
            block.path,
            proxy=proxy,
            semaphore=semaphore,
            headers=block.headers,
        )
        return ImageBlock(path=block_path, caption=block.caption) if block_path is not None else block

    async def fetch_reply(reply: CommentReply) -> CommentReply:
        r_avatar = await _download_asset_safely(
            reply.avatar_url,
            reply.avatar_path,
            proxy=proxy,
            semaphore=semaphore,
        )
        return CommentReply(
            author_name=reply.author_name,
            text=reply.text,
            avatar_path=r_avatar,
            avatar_url=reply.avatar_url,
            parent_author=reply.parent_author,
        )

    async def fetch_comment(comment: Comment) -> Comment:
        c_avatar, replies = await asyncio.gather(
            _download_asset_safely(comment.avatar_url, comment.avatar_path, proxy=proxy, semaphore=semaphore),
            asyncio.gather(*(fetch_reply(reply) for reply in comment.replies)),
        )
        return Comment(
            author_name=comment.author_name,
            text=comment.text,
            avatar_path=c_avatar,
            avatar_url=comment.avatar_url,
            location=comment.location,
            timestamp=comment.timestamp,
            like_count=comment.like_count,
            reply_count=comment.reply_count,
            replies=tuple(replies),
        )

    async def fetch_view_asset(asset: CardAsset) -> CardAsset:
        asset_path = await _download_asset_safely(
            asset.url,
            asset.path,
            proxy=proxy,
            semaphore=semaphore,
            headers=asset.headers,
        )
        return CardAsset(
            key=asset.key,
            path=asset_path,
            url=asset.url,
            headers=asset.headers,
            circle_size=asset.circle_size,
            width=asset.width,
            max_width=asset.max_width,
            max_height=asset.max_height,
        )

    async def fetch_repost() -> PreviewCard | None:
        if card.repost is None:
            return None
        return await _ensure_card_assets_with_sem(card.repost, proxy=proxy, semaphore=semaphore)

    cover_path, author, blocks, comments, view_assets, repost = await asyncio.gather(
        fetch_cover(),
        fetch_author(),
        asyncio.gather(*(fetch_block(block) for block in card.blocks)),
        asyncio.gather(*(fetch_comment(comment) for comment in card.comments)),
        asyncio.gather(*(fetch_view_asset(asset) for asset in card.view_assets)),
        fetch_repost(),
    )

    return PreviewCard(
        platform_name=card.platform_name,
        platform_display_name=card.platform_display_name,
        platform_logo_path=card.platform_logo_path,
        title=card.title,
        text=card.text,
        author=author,
        timestamp=card.timestamp,
        source_url=card.source_url,
        cover_path=cover_path,
        cover_url=card.cover_url,
        cover_headers=card.cover_headers,
        blocks=tuple(blocks),
        metrics=card.metrics,
        comments=tuple(comments),
        extra_info=card.extra_info,
        repost=repost,
        video_duration=card.video_duration,
        video_quality=card.video_quality,
        card_type=card.card_type,
        view=card.view,
        view_data=card.view_data,
        view_assets=tuple(view_assets),
        template_dir=card.template_dir,
        render_profile=card.render_profile,
    )


async def ensure_card_assets(card: PreviewCard, *, proxy: str | None = None) -> PreviewCard:
    """并发预取远程媒体资源，让皮肤与随包模板直接使用本地路径。"""
    semaphore = asyncio.Semaphore(_ASSET_FETCH_CONCURRENCY)
    return await _ensure_card_assets_with_sem(card, proxy=proxy, semaphore=semaphore)


def load_skin_pack(skin_name: str) -> tuple[Path, SkinManifest, Environment]:
    """加载内置或第三方皮肤目录、manifest 与 Jinja 环境。"""
    package = resolve_skin_pack(skin_name, builtin_dir=BUILTIN_SKINS_DIR)
    return package.pack_dir, package.manifest, _skin_environment(package.pack_dir)


@to_thread
def _resolve_skin_pack_in_thread(skin_name: str) -> SkinPackage:
    return resolve_skin_pack(skin_name, builtin_dir=BUILTIN_SKINS_DIR)


@to_thread
def _resolve_render_target_in_thread(card: PreviewCard, package: SkinPackage) -> _ResolvedTemplate:
    return _resolve_render_target(card, package)


@to_thread
def _render_template_html(
    template_dir: Path,
    template_name: str,
    context: Mapping[str, object],
) -> str:
    environment = _skin_environment(template_dir)
    template: Template = environment.get_template(template_name)
    return template.render(**context)


def _png_height(image_bytes: bytes) -> int:
    with Image.open(io.BytesIO(image_bytes)) as image:
        return image.height


def _html_exceeds_limit(
    html: str,
    *,
    renderer: pytakumi.Renderer,
    width: int,
    layout_width: int,
    ratio: float,
    max_height: int,
) -> bool:
    """测量未被截断的布局高度，避免恰好撑满时误加省略提示。"""
    import pytakumi
    from pytakumi.api import extract_styles_and_body

    styles, body = extract_styles_and_body(
        html,
        width,
        None,
        device_pixel_ratio=ratio,
    )
    measured = renderer.measure(
        pytakumi.from_html(body),
        width=layout_width,
        stylesheets=styles,
    )
    if "height" not in measured:
        raise ValueError("渲染器未返回有效布局高度")
    height = measured["height"]
    if isinstance(height, bool) or not isinstance(height, int | float):
        raise ValueError("渲染器未返回有效布局高度")
    return float(height) * ratio > max_height + 0.5


def _apply_preview_cutoff(image_bytes: bytes, *, profile: ResolvedRenderProfile) -> bytes:
    """把超过渲染上限的卡片裁到上限像素，并在底部渐隐提示。"""
    with Image.open(io.BytesIO(image_bytes)) as source:
        image = source.convert("RGBA")
    if image.height > profile.max_height:
        image = image.crop((0, 0, image.width, profile.max_height))
    if image.height < profile.max_height:
        return image_bytes

    fade_height = min(320, image.height)
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    fade_top = image.height - fade_height
    for offset in range(fade_height):
        progress = (offset + 1) / fade_height
        alpha = round(255 * progress**1.8)
        draw.line((0, fade_top + offset, image.width, fade_top + offset), fill=(*profile.background_rgb, alpha))
    image = Image.alpha_composite(image, overlay)

    draw = ImageDraw.Draw(image)
    center_y = image.height - 48
    center_x = image.width // 2
    dot_radius = 8
    for index in (-1, 0, 1):
        x = center_x + index * 22
        draw.ellipse(
            (x - dot_radius, center_y - dot_radius, x + dot_radius, center_y + dot_radius),
            fill=(*profile.cutoff_dot_rgb, 255),
        )
    return encode_png(image)


@to_thread
def _render_prepared_html(html: str, *, profile: ResolvedRenderProfile) -> bytes:
    import pytakumi

    from gsuid_core.utils.html_render import _dpr_from_dpi, _ensure_renderer

    renderer = _ensure_renderer()
    width = profile.output_width
    layout_width = profile.layout_width
    dpi = 96.0 * (width / layout_width)
    ratio = _dpr_from_dpi(dpi) or 1.0
    max_css_height = profile.max_height / ratio
    max_height_css = f".pytakumi-root{{max-width:{layout_width}px;max-height:{max_css_height:g}px;overflow:hidden}}"
    prepared_html = _with_render_font_css(html)
    image_bytes = pytakumi.html_to_pic(
        prepared_html,
        width=width,
        height=None,
        format="png",
        css=max_height_css,
        renderer=renderer,
        device_pixel_ratio=ratio,
        font_families=_render_font_stack(),
        lang="zh",
    )
    if _png_height(image_bytes) < profile.max_height:
        return image_bytes
    if not _html_exceeds_limit(
        prepared_html,
        renderer=renderer,
        width=width,
        layout_width=layout_width,
        ratio=ratio,
        max_height=profile.max_height,
    ):
        return image_bytes
    return _apply_preview_cutoff(image_bytes, profile=profile)


@to_thread
def _apply_bottom_fade(image_bytes: bytes, *, profile: ResolvedRenderProfile) -> bytes:
    """内容截断时在页脚上方叠加平滑渐隐遮罩。"""
    with Image.open(io.BytesIO(image_bytes)) as source:
        image = source.convert("RGBA")
    footer_px = round(38 * (profile.output_width / profile.layout_width))
    fade_bottom = max(0, image.height - footer_px)
    fade_height = min(260, max(0, fade_bottom - 560))
    if fade_height <= 0:
        return image_bytes
    fade_top = fade_bottom - fade_height
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    for offset in range(fade_height):
        progress = (offset + 1) / fade_height
        alpha = round(255 * (progress**1.75))
        draw.line((0, fade_top + offset, image.width, fade_top + offset), fill=(*profile.background_rgb, alpha))
    image = Image.alpha_composite(image, overlay)
    return encode_png(image)


@to_thread
def _prepare_asset_uris(assets: tuple[CardAsset, ...]) -> dict[str, str]:
    uris: dict[str, str] = {}
    for asset in assets:
        if asset.path is None or not asset.path.is_file():
            continue
        try:
            image = read_rgba(asset.path)
        except (OSError, ValueError):
            continue
        if asset.circle_size is not None:
            image = circle(image, asset.circle_size)
        else:
            if asset.width is not None and image.width != asset.width:
                image = fit_width(image, asset.width)
            elif asset.max_width is not None and image.width > asset.max_width:
                image = fit_width(image, asset.max_width)
            if asset.max_height is not None and image.height > asset.max_height:
                image = image.crop((0, 0, image.width, asset.max_height))
                fade_h = min(140, image.height // 4)
                if fade_h > 0:
                    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
                    draw = ImageDraw.Draw(overlay)
                    top = image.height - fade_h
                    for offset in range(fade_h):
                        alpha = round(255 * ((offset + 1) / fade_h) ** 1.6)
                        draw.line((0, top + offset, image.width, top + offset), fill=(255, 255, 255, alpha))
                    image = Image.alpha_composite(image, overlay)
        uris[asset.key] = data_uri(image)
    return uris


@to_thread
def _prepare_raw_image_card(card: RawImageCard, *, profile: ResolvedRenderProfile) -> bytes:
    """对直出图片卡执行统一格式归一与超高裁切渐隐。"""
    if card.image_bytes is not None:
        raw_bytes = card.image_bytes
    elif card.image_path is not None:
        raw_bytes = card.image_path.read_bytes()
    else:
        raise ValueError("RawImageCard 缺少可用图片数据")

    with Image.open(io.BytesIO(raw_bytes)) as source:
        rgba = source.convert("RGBA")
        if rgba.width > MAX_RENDER_EDGE:
            rgba = fit_width(rgba, MAX_RENDER_EDGE)
        png_bytes = encode_png(rgba)
        exceeds = rgba.height > profile.max_height
    if exceeds:
        return _apply_preview_cutoff(png_bytes, profile=profile)
    return png_bytes


@to_thread
def _compress_large_render(image_bytes: bytes, *, profile: ResolvedRenderProfile) -> bytes:
    """把超过 2 MB 的渲染图转换为渐进式 JPEG。"""
    if len(image_bytes) <= 2 * 1024 * 1024:
        return image_bytes
    with Image.open(io.BytesIO(image_bytes)) as source:
        image = source.convert("RGBA")
    canvas = Image.new("RGB", image.size, profile.background_rgb)
    canvas.paste(image, mask=image.getchannel("A"))
    output = io.BytesIO()
    canvas.save(
        output,
        format="JPEG",
        quality=90,
        subsampling=2,
        optimize=True,
        progressive=True,
    )
    return output.getvalue()


async def render_preview(
    card: Renderable,
    *,
    skin: str = "default",
    proxy: str | None = None,
) -> bytes:
    """准备资源，按 5 级模板路由渲染卡片或直出图片卡，并返回图片字节。"""
    if isinstance(card, RawImageCard):
        profile = merge_render_profile(COMMON_LIGHT_PROFILE, card.profile)
        image_bytes = await _prepare_raw_image_card(card, profile=profile)
        if bool(parser_config.get_config("compress_large_render").data):
            image_bytes = await _compress_large_render(image_bytes, profile=profile)
        return image_bytes

    package = await _resolve_skin_pack_in_thread(skin)
    ready_card = await ensure_card_assets(card, proxy=proxy)

    target = await _resolve_render_target_in_thread(ready_card, package)
    asset_uris = await _prepare_asset_uris(ready_card.view_assets) if ready_card.view_assets else {}
    context = await _prepare_context(
        ready_card,
        target,
        proxy=proxy,
        asset_uris=asset_uris,
    )
    html = await _render_template_html(target.template_dir, target.template_name, context)
    image_bytes = await _render_prepared_html(html, profile=target.profile)
    if target.profile.fade_bottom:
        image_bytes = await _apply_bottom_fade(image_bytes, profile=target.profile)
    if bool(parser_config.get_config("compress_large_render").data):
        image_bytes = await _compress_large_render(image_bytes, profile=target.profile)
    return image_bytes


async def close_render_assets() -> None:
    """在插件关闭时释放渲染器持有的资源。"""
    # 共享渲染器按进程复用，无需显式关闭。
