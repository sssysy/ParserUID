"""ParserUID 卡片渲染运行时与皮肤/自定义模板调度。"""

from __future__ import annotations

import io
import sys
import inspect
import importlib.util
from types import ModuleType
from typing import TYPE_CHECKING, Final
from pathlib import Path
from collections.abc import Mapping, Callable, Awaitable

import httpx
import aiofiles.ospath
from PIL import Image, ImageDraw
from jinja2 import Template, Environment, FileSystemLoader, select_autoescape

from gsuid_core.pool import to_thread

from .models import (
    Author,
    Comment,
    CardBlock,
    TextBlock,
    ImageBlock,
    PreviewCard,
    CommentReply,
    CustomTemplateAsset,
    CustomTemplatePayload,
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
    metric_color_for,
    resolve_skin_pack,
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

_configured_families: tuple[str, ...] = ()

type SkinContextCallable = Callable[..., Awaitable[Mapping[str, object]] | Mapping[str, object]]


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


def _template_candidates(card: PreviewCard, manifest: SkinManifest) -> tuple[str, ...]:
    """按固定回退顺序返回候选模板文件名。"""
    requested: list[str] = []
    kind = "video" if card.is_video else "common"
    platform_template = f"{card.platform_name}.html"
    if platform_template in manifest.templates.values():
        requested.append(platform_template)
    if kind in manifest.templates:
        requested.append(manifest.templates[kind])
    requested.append(manifest.templates["default"])
    candidates: list[str] = []
    for template_name in requested:
        if template_name not in candidates:
            candidates.append(template_name)
    return tuple(candidates)


def _select_template(card: PreviewCard, manifest: SkinManifest) -> tuple[str, str]:
    template_name = _template_candidates(card, manifest)[0]
    return template_name, metric_color_for(manifest, template_name)


def _skin_environment(pack_dir: Path) -> Environment:
    return Environment(
        loader=FileSystemLoader(pack_dir),
        autoescape=select_autoescape(("html", "xml")),
        trim_blocks=True,
        lstrip_blocks=True,
    )


def _ensure_external_skin_package(package: SkinPackage) -> None:
    """为第三方皮肤建立受控包命名空间，支持 context.py 的相对导入。"""
    module_name = f"{__package__}.pack.{package.name}"
    if module_name in sys.modules:
        sys.modules[module_name].__path__ = [str(package.pack_dir)]
        return
    module = ModuleType(module_name)
    module.__path__ = [str(package.pack_dir)]
    module.__package__ = module_name
    sys.modules[module_name] = module
    parent_name = f"{__package__}.pack"
    if parent_name in sys.modules:
        setattr(sys.modules[parent_name], package.name, module)


@to_thread
def _load_skin_context_callable(package: SkinPackage) -> SkinContextCallable | None:
    """在工作线程中加载皮肤包可选的 context.py 并返回 prepare_context。"""
    pack_dir = package.pack_dir
    context_file = pack_dir / "context.py"
    if not context_file.is_file():
        return None
    if package.source == "thirdparty":
        _ensure_external_skin_package(package)
    module_name = f"{__package__}.pack.{package.name}.context"
    spec = importlib.util.spec_from_file_location(module_name, context_file)
    if spec is None or spec.loader is None:
        raise ValueError(f"无法加载皮肤 context.py：{pack_dir.name}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(module_name, None)
        raise
    if "prepare_context" not in module.__dict__:
        raise ValueError(f"皮肤 context.py 缺少 prepare_context：{pack_dir.name}")
    function = module.__dict__["prepare_context"]
    if not callable(function):
        raise ValueError(f"prepare_context 不可调用：{pack_dir.name}")
    return function


@to_thread
def _invoke_sync_prepare(
    prepare: SkinContextCallable,
    card: PreviewCard,
    *,
    accepts_proxy: bool,
    accepts_metric_color: bool,
    proxy: str | None,
    metric_color: str,
) -> Mapping[str, object] | Awaitable[Mapping[str, object]]:
    if accepts_proxy:
        return prepare(card, proxy=proxy, metric_color=metric_color)
    if accepts_metric_color:
        return prepare(card, metric_color=metric_color)
    return prepare(card)


async def _prepare_context(
    card: PreviewCard,
    package: SkinPackage,
    *,
    proxy: str | None,
    template_name: str,
    metric_color: str,
) -> Mapping[str, object]:
    """执行皮肤可选的 context.py 数据准备；HTML 始终保留在 Jinja 模板中。"""
    prepare = await _load_skin_context_callable(package)
    if prepare is None:
        return {"card": card, "metric_color": metric_color}
    params = inspect.signature(prepare).parameters
    accepts_proxy = "proxy" in params
    accepts_metric_color = "metric_color" in params
    if inspect.iscoroutinefunction(prepare):
        if accepts_proxy:
            result = await prepare(card, proxy=proxy, metric_color=metric_color)
        elif accepts_metric_color:
            result = await prepare(card, metric_color=metric_color)
        else:
            result = await prepare(card)
    else:
        raw_result = await _invoke_sync_prepare(
            prepare,
            card,
            accepts_proxy=accepts_proxy,
            accepts_metric_color=accepts_metric_color,
            proxy=proxy,
            metric_color=metric_color,
        )
        result = await raw_result if inspect.isawaitable(raw_result) else raw_result
    if not isinstance(result, Mapping):
        raise ValueError(f"prepare_context 必须返回映射：{package.pack_dir.name}")
    return {**result, "metric_color": metric_color, "template_name": template_name}


async def _download_asset_safely(
    url: str | None,
    current_path: Path | None,
    *,
    proxy: str | None,
    headers: Mapping[str, str] | None = None,
) -> Path | None:
    if current_path is not None and await aiofiles.ospath.isfile(current_path):
        return current_path
    if url is None:
        return None
    try:
        return await download_image(
            url,
            headers=dict(headers) if headers else None,
            proxy=proxy,
        )
    except (httpx.HTTPError, DownloadException, OSError, ValueError):
        return None


async def ensure_card_assets(card: PreviewCard, *, proxy: str | None = None) -> PreviewCard:
    """预取远程媒体资源，让皮肤模板直接使用本地路径。"""
    cover_path = await _download_asset_safely(
        card.cover_url,
        card.cover_path,
        proxy=proxy,
        headers=card.cover_headers,
    )

    author = card.author
    if author is not None:
        avatar_path = await _download_asset_safely(
            author.avatar_url,
            author.avatar_path,
            proxy=proxy,
            headers=author.avatar_headers,
        )
        author = Author(
            name=author.name,
            description=author.description,
            uid=author.uid,
            avatar_path=avatar_path,
            avatar_url=author.avatar_url,
            avatar_headers=author.avatar_headers,
            metrics=author.metrics,
        )

    blocks: list[CardBlock] = []
    for block in card.blocks:
        if isinstance(block, TextBlock):
            blocks.append(block)
        elif isinstance(block, ImageBlock):
            block_path = await _download_asset_safely(
                block.url,
                block.path,
                proxy=proxy,
                headers=block.headers,
            )
            blocks.append(ImageBlock(path=block_path, caption=block.caption) if block_path is not None else block)

    comments: list[Comment] = []
    for comment in card.comments:
        c_avatar = await _download_asset_safely(comment.avatar_url, comment.avatar_path, proxy=proxy)
        replies: list[CommentReply] = []
        for reply in comment.replies:
            r_avatar = await _download_asset_safely(reply.avatar_url, reply.avatar_path, proxy=proxy)
            replies.append(
                CommentReply(
                    author_name=reply.author_name,
                    text=reply.text,
                    avatar_path=r_avatar,
                    avatar_url=reply.avatar_url,
                    parent_author=reply.parent_author,
                )
            )
        comments.append(
            Comment(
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
        )

    repost = await ensure_card_assets(card.repost, proxy=proxy) if card.repost is not None else None

    custom_template = card.custom_template
    if custom_template is not None:
        custom_assets: list[CustomTemplateAsset] = []
        for asset in custom_template.assets:
            asset_path = await _download_asset_safely(
                asset.url,
                asset.path,
                proxy=proxy,
                headers=asset.headers,
            )
            custom_assets.append(
                CustomTemplateAsset(
                    key=asset.key,
                    path=asset_path,
                    url=asset.url,
                    headers=asset.headers,
                    circle_size=asset.circle_size,
                    width=asset.width,
                    max_width=asset.max_width,
                    max_height=asset.max_height,
                )
            )
        custom_template = CustomTemplatePayload(
            template_dir=custom_template.template_dir,
            template_name=custom_template.template_name,
            data=custom_template.data,
            assets=tuple(custom_assets),
            fade_bottom=custom_template.fade_bottom,
            footer=custom_template.footer,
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
        custom_template=custom_template,
    )


def load_skin_pack(skin_name: str) -> tuple[Path, SkinManifest, Environment]:
    """加载内置或第三方皮肤目录、manifest 与 Jinja 环境。"""
    package = resolve_skin_pack(skin_name, builtin_dir=BUILTIN_SKINS_DIR)
    return package.pack_dir, package.manifest, _skin_environment(package.pack_dir)


@to_thread
def _resolve_skin_pack_in_thread(skin_name: str) -> SkinPackage:
    return resolve_skin_pack(skin_name, builtin_dir=BUILTIN_SKINS_DIR)


@to_thread
def _render_skin_html(
    card: PreviewCard,
    manifest: SkinManifest,
    environment: Environment,
    context: Mapping[str, object],
) -> str:
    template_name, _ = _select_template(card, manifest)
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
    return float(height) * ratio > MAX_RENDER_EDGE + 0.5


def _apply_preview_cutoff(image_bytes: bytes, *, video: bool) -> bytes:
    """把超过渲染上限的卡片裁到 8192 像素，并在底部渐隐提示。"""
    with Image.open(io.BytesIO(image_bytes)) as source:
        image = source.convert("RGBA")
    if image.height > MAX_RENDER_EDGE:
        image = image.crop((0, 0, image.width, MAX_RENDER_EDGE))
    if image.height < MAX_RENDER_EDGE:
        return image_bytes

    background = PREVIEW_DARK_BACKGROUND if video else PREVIEW_LIGHT_BACKGROUND
    dot_color = (226, 232, 240) if video else (148, 163, 184)
    fade_height = min(320, image.height)
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    fade_top = image.height - fade_height
    for offset in range(fade_height):
        progress = (offset + 1) / fade_height
        alpha = round(255 * progress**1.8)
        draw.line((0, fade_top + offset, image.width, fade_top + offset), fill=(*background, alpha))
    image = Image.alpha_composite(image, overlay)

    draw = ImageDraw.Draw(image)
    center_y = image.height - 48
    center_x = image.width // 2
    dot_radius = 8
    for index in (-1, 0, 1):
        x = center_x + index * 22
        draw.ellipse(
            (x - dot_radius, center_y - dot_radius, x + dot_radius, center_y + dot_radius),
            fill=(*dot_color, 255),
        )
    return encode_png(image)


@to_thread
def _render_prepared_html(html: str, *, video: bool) -> bytes:
    import pytakumi

    from gsuid_core.utils.html_render import _dpr_from_dpi, _ensure_renderer

    renderer = _ensure_renderer()
    width = VIDEO_WIDTH if video else CARD_OUTPUT_WIDTH
    dpi = 96.0 if video else 96.0 * (CARD_OUTPUT_WIDTH / CARD_WIDTH)
    layout_width = VIDEO_WIDTH if video else CARD_WIDTH
    ratio = _dpr_from_dpi(dpi) or 1.0
    max_css_height = MAX_RENDER_EDGE / ratio
    max_height_css = f".pytakumi-root{{max-width:{layout_width}px;max-height:{max_css_height:g}px;overflow:hidden}}"
    prepared_html = _with_render_font_css(html)
    image_bytes = pytakumi.html_to_pic(
        prepared_html,
        width=width,
        height=None,
        format="png",
        css=max_height_css,
        renderer=renderer,
        device_pixel_ratio=_dpr_from_dpi(dpi),
        font_families=_render_font_stack(),
        lang="zh",
    )
    if _png_height(image_bytes) < MAX_RENDER_EDGE:
        return image_bytes
    if not _html_exceeds_limit(
        prepared_html,
        renderer=renderer,
        width=width,
        layout_width=layout_width,
        ratio=ratio,
    ):
        return image_bytes
    return _apply_preview_cutoff(image_bytes, video=video)


@to_thread
def _apply_bottom_fade(image_bytes: bytes) -> bytes:
    """内容截断时在页脚上方叠加平滑白色渐隐遮罩。"""
    with Image.open(io.BytesIO(image_bytes)) as source:
        image = source.convert("RGBA")
    footer_px = round(38 * (CARD_OUTPUT_WIDTH / CARD_WIDTH))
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
        draw.line((0, fade_top + offset, image.width, fade_top + offset), fill=(255, 255, 255, alpha))
    image = Image.alpha_composite(image, overlay)
    return encode_png(image)


def _resolve_custom_template(custom: CustomTemplatePayload[object]) -> tuple[Path, str]:
    """校验解析器自带模板必须位于内置或第三方解析器包目录内。"""
    relative = Path(custom.template_name)
    if (
        not custom.template_name
        or relative.is_absolute()
        or relative.suffix.lower() != ".html"
        or ".." in relative.parts
        or len(relative.parts) != 1
    ):
        raise ValueError(f"自定义模板文件名无效：{custom.template_name}")

    resolved_dir = custom.template_dir.resolve(strict=True)
    allowed_roots = (BUILTIN_PARSERS_DIR.resolve(), THIRDPARTY_PARSERS_DIR.resolve())
    if not any(resolved_dir != root and resolved_dir.is_relative_to(root) for root in allowed_roots):
        raise ValueError(f"自定义模板目录越界被拒绝：{custom.template_dir.name}")

    resolved_file = (resolved_dir / custom.template_name).resolve(strict=True)
    if resolved_file.parent != resolved_dir or not resolved_file.is_file():
        raise ValueError(f"自定义模板文件不存在：{custom.template_name}")
    return resolved_dir, custom.template_name


def _prepare_custom_asset_uris(assets: tuple[CustomTemplateAsset, ...]) -> dict[str, str]:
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
def _render_custom_html(custom: CustomTemplatePayload[object]) -> str:
    template_dir, template_name = _resolve_custom_template(custom)
    asset_uris = _prepare_custom_asset_uris(custom.assets)
    environment = _skin_environment(template_dir)
    template: Template = environment.get_template(template_name)
    return template.render(data=custom.data, assets=asset_uris, footer=custom.footer)


@to_thread
def _compress_large_render(image_bytes: bytes, *, video: bool) -> bytes:
    """把超过 2 MB 的渲染图转换为 JPEG。"""
    if len(image_bytes) <= 2 * 1024 * 1024:
        return image_bytes
    with Image.open(io.BytesIO(image_bytes)) as source:
        image = source.convert("RGBA")
    background = PREVIEW_DARK_BACKGROUND if video else PREVIEW_LIGHT_BACKGROUND
    canvas = Image.new("RGB", image.size, background)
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
    card: PreviewCard,
    *,
    skin: str = "default",
    proxy: str | None = None,
) -> bytes:
    """准备资源，用指定皮肤渲染卡片，并返回图片字节。"""
    dark = card.is_video
    package = await _resolve_skin_pack_in_thread(skin)
    ready_card = await ensure_card_assets(card, proxy=proxy)
    pack_dir = package.pack_dir
    manifest = package.manifest

    # 皮肤包显式声明了平台专属模板时优先使用皮肤包，否则回退解析器自带模板。
    platform_template = f"{ready_card.platform_name}.html"
    use_custom = ready_card.custom_template is not None and platform_template not in manifest.templates.values()
    if use_custom and ready_card.custom_template is not None:
        custom = ready_card.custom_template
        html = await _render_custom_html(custom)
        image_bytes = await _render_prepared_html(html, video=dark)
        if custom.fade_bottom:
            image_bytes = await _apply_bottom_fade(image_bytes)
    else:
        environment = _skin_environment(pack_dir)
        template_name, metric_color = _select_template(ready_card, manifest)
        context = await _prepare_context(
            ready_card,
            package,
            proxy=proxy,
            template_name=template_name,
            metric_color=metric_color,
        )
        html = await _render_skin_html(ready_card, manifest, environment, context)
        image_bytes = await _render_prepared_html(html, video=dark)
    if bool(parser_config.get_config("compress_large_render").data):
        image_bytes = await _compress_large_render(image_bytes, video=dark)
    return image_bytes


async def close_render_assets() -> None:
    """在插件关闭时释放渲染器持有的资源。"""
    # 共享渲染器按进程复用，无需显式关闭。
