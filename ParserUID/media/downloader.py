"""跨平台通用文件与多媒体流式下载工具。"""

from __future__ import annotations

import io
import os
import time
import uuid
import errno
import shutil
import hashlib
from typing import Final, TypeAlias
from pathlib import Path
from urllib.parse import urlparse, urlsplit
from collections.abc import Mapping, Callable, Sequence

import httpx
import aiofiles
import aiofiles.os
from PIL import Image, UnidentifiedImageError

from gsuid_core.pool import to_thread
from gsuid_core.logger import logger

from .ffmpeg import FFmpegUnavailable, exec_ffmpeg_cmd, get_ffmpeg_path
from ..core.paths import DOWNLOAD_TEMP_DIR, DOWNLOAD_CACHE_DIR
from ..core.config import max_file_size_bytes
from ..core.exceptions import DownloadException, FileSizeLimitException, sanitize_error_text
from ..core.text_utils import format_size_bytes

DEFAULT_IMAGE_MAX_BYTES: Final = 20 * 1024 * 1024
DEFAULT_CACHE_MAX_AGE_SECONDS: Final = 7 * 24 * 60 * 60
_USER_AGENT: Final = "ParserUID/1.0 (+https://github.com/Genshin-bots/gsuid_core)"
_IMAGE_SIGNATURES: Final = (
    b"\x89PNG\r\n\x1a\n",
    b"\xff\xd8\xff",
    b"GIF87a",
    b"GIF89a",
    b"RIFF",
    b"BM",
)

YtdlpRawInfo: TypeAlias = dict[str, object]
YtdlpRangeFilter: TypeAlias = Callable[..., object]


def _validate_http_url(url: str) -> str:
    """校验下载地址协议与主机，拒绝非 HTTP(S) 或畸形地址。"""
    candidate = url.strip()
    try:
        parsed = urlsplit(candidate)
        _ = parsed.port
    except ValueError as exc:
        raise DownloadException("下载地址无效") from exc
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise DownloadException("下载地址协议或主机无效")
    return candidate


def _move_to_cache_sync(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(source, target)
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
        shutil.move(str(source), str(target))


def _touch_cache_file_sync(path: Path) -> None:
    try:
        os.utime(path, None)
    except OSError:
        pass


@to_thread
def _probe_cached_file(path: Path, limit: int) -> Path | None:
    if not path.is_file():
        return None
    cached_size = path.stat().st_size
    if cached_size > limit:
        raise FileSizeLimitException(f"文件大小超出限制（上限 {format_size_bytes(limit)}）")
    if cached_size <= 0:
        return None
    _touch_cache_file_sync(path)
    return path


@to_thread
def _file_size_or_zero(path: Path) -> int:
    return path.stat().st_size if path.is_file() else 0


@to_thread
def _move_to_cache(source: Path, target: Path) -> None:
    _move_to_cache_sync(source, target)


@to_thread
def _unlink_safely(path: Path) -> None:
    path.unlink(missing_ok=True)


@to_thread
def _verify_image_file(path: Path) -> None:
    if not path.is_file() or path.stat().st_size == 0:
        raise DownloadException("图片文件不存在或为空")
    data = path.read_bytes()
    if not any(data.startswith(sig) for sig in _IMAGE_SIGNATURES):
        raise DownloadException("文件签名不是有效图片")
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.verify()
    except (UnidentifiedImageError, OSError) as exc:
        raise DownloadException("无法识别的图片文件") from exc


@to_thread
def _clean_cache_dir(cache_dir: Path, max_age_seconds: int) -> int:
    if not cache_dir.is_dir():
        return 0
    cutoff = time.time() - max(0, max_age_seconds)
    removed = 0
    for entry in cache_dir.iterdir():
        try:
            if entry.is_file() and entry.stat().st_mtime < cutoff:
                entry.unlink(missing_ok=True)
                removed += 1
        except FileNotFoundError:
            continue
    return removed


def _ytdlp_download_range(value: str) -> YtdlpRangeFilter:
    """把受控的 start-end 裁切字符串转换为 yt-dlp 回调。"""
    try:
        import yt_dlp
    except ImportError as exc:
        raise DownloadException("未安装 yt-dlp，无法解析此类视频") from exc
    try:
        callback = yt_dlp.utils.download_range_func(None, value)
    except (AttributeError, TypeError, ValueError) as exc:
        raise DownloadException("yt-dlp 下载裁切范围无效") from exc
    if not callable(callback):
        raise DownloadException("yt-dlp 下载裁切范围无效")
    return callback


def _parse_content_length(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        length = int(value.strip())
    except ValueError:
        return None
    return length if length > 0 else None


@to_thread
def _run_ytdlp_download(
    url: str,
    *,
    cache_dir: Path,
    temp_dir: Path,
    digest: str,
    run_prefix: str,
    proxy: str | None,
    custom_opts: Mapping[str, object] | None,
    cookiefile: Path | None,
    download_ranges: str | None,
    audio_only: bool,
    limit: int,
) -> Path:
    try:
        import yt_dlp
    except ImportError as exc:
        raise DownloadException("未安装 yt-dlp，无法解析此类视频") from exc

    cache_dir.mkdir(parents=True, exist_ok=True)
    temp_dir.mkdir(parents=True, exist_ok=True)
    opts: dict[str, object] = {
        "outtmpl": str(temp_dir / f"{run_prefix}.%(ext)s"),
        "format": "bestaudio/best" if audio_only else "bestvideo+bestaudio/best",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
    }
    try:
        opts["ffmpeg_location"] = get_ffmpeg_path()
    except FFmpegUnavailable:
        pass
    if proxy is not None:
        opts["proxy"] = proxy
    if cookiefile is not None and cookiefile.is_file():
        opts["cookiefile"] = str(cookiefile)
    if custom_opts is not None:
        opts.update(custom_opts)
    if download_ranges:
        opts["download_ranges"] = _ytdlp_download_range(download_ranges)
    opts["max_filesize"] = limit

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
            if info is None:
                raise DownloadException("yt-dlp 未返回媒体信息")
            result_path = Path(ydl.prepare_filename(info))
            if not result_path.is_file():
                for suffix in (".mp4", ".mkv"):
                    candidate = result_path.with_suffix(suffix)
                    if candidate.is_file():
                        result_path = candidate
                        break
            if not result_path.is_file():
                raise FileSizeLimitException(f"文件大小超出限制（上限 {format_size_bytes(limit)}）")
            if result_path.stat().st_size > limit:
                result_path.unlink(missing_ok=True)
                raise FileSizeLimitException(f"文件大小超出限制（上限 {format_size_bytes(limit)}）")
            if result_path.parent == temp_dir:
                target_path = cache_dir / f"{digest}{result_path.suffix}"
                _move_to_cache_sync(result_path, target_path)
                result_path = target_path
            _touch_cache_file_sync(result_path)
            return result_path
    finally:
        for leftover in temp_dir.glob(f"{run_prefix}.*"):
            leftover.unlink(missing_ok=True)


@to_thread
def _run_ytdlp_extract(
    url: str,
    *,
    proxy: str | None,
    cookiefile: Path | None,
    headers: Mapping[str, str] | None,
    ignore_no_formats_error: bool,
) -> YtdlpRawInfo:
    try:
        import yt_dlp
    except ImportError as exc:
        raise DownloadException("未安装 yt-dlp，无法获取媒体信息") from exc

    opts: dict[str, object] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
    }
    if proxy is not None:
        opts["proxy"] = proxy
    if headers:
        opts["http_headers"] = dict(headers)
    if cookiefile is not None and cookiefile.is_file():
        opts["cookiefile"] = str(cookiefile)
    if ignore_no_formats_error:
        opts["ignore_no_formats_error"] = True

    with yt_dlp.YoutubeDL(opts) as ydl:
        raw = ydl.extract_info(url, download=False)
        if not isinstance(raw, dict):
            raise DownloadException("yt-dlp 返回数据异常")
        return {str(key): value for key, value in raw.items()}


class Downloader:
    """流式网络下载器，支持缓存复用、多地址回退与 yt-dlp。"""

    def __init__(
        self,
        cache_dir: Path | None = None,
        temp_dir: Path | None = None,
    ) -> None:
        self._cache_dir = cache_dir
        self._temp_dir = temp_dir
        self._client: httpx.AsyncClient | None = None
        self._client_proxy: str | None = None

    @property
    def cache_dir(self) -> Path:
        return self._cache_dir if self._cache_dir is not None else DOWNLOAD_CACHE_DIR

    @property
    def temp_dir(self) -> Path:
        if self._temp_dir is not None:
            return self._temp_dir
        if self._cache_dir is not None and self._cache_dir != DOWNLOAD_CACHE_DIR:
            return self._cache_dir.parent / "temp"
        return DOWNLOAD_TEMP_DIR

    async def get_client(self, proxy: str | None = None) -> httpx.AsyncClient:
        """惰性创建或复用 HTTP 客户端。"""
        if self._client is not None and not self._client.is_closed and self._client_proxy != proxy:
            await self._client.aclose()
            self._client = None
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(60.0, connect=15.0),
                follow_redirects=True,
                proxy=proxy,
                headers={"User-Agent": _USER_AGENT},
            )
            self._client_proxy = proxy
        return self._client

    async def close(self) -> None:
        """释放持有的网络会话。"""
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
            self._client = None
        self._client_proxy = None

    def _url_to_filename(self, url: str, default_suffix: str = "") -> str:
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()
        suffix = Path(urlparse(url).path).suffix.lower()
        if not suffix:
            suffix = (
                default_suffix if default_suffix.startswith(".") else f".{default_suffix}" if default_suffix else ".bin"
            )
        return f"{digest}{suffix}"

    async def download_file(
        self,
        url: str,
        *,
        filename: str | None = None,
        headers: dict[str, str] | None = None,
        proxy: str | None = None,
        max_bytes: int | None = None,
        fallback_urls: Sequence[str] | None = None,
    ) -> Path:
        """流式分块下载文件到插件缓存目录。"""
        limit = max_file_size_bytes() if max_bytes is None else max_bytes
        primary_url = _validate_http_url(url)
        actual_name = filename if filename is not None else self._url_to_filename(primary_url)
        target = self.cache_dir / actual_name

        cached = await _probe_cached_file(target, limit)
        if cached is not None:
            return cached

        candidates = [primary_url, *(fallback_urls or ())]
        last_error: Exception | None = None

        for attempt, raw_candidate in enumerate(candidates, start=1):
            try:
                candidate_url = _validate_http_url(raw_candidate)
                return await self._stream_download(candidate_url, target, headers, proxy, limit)
            except FileSizeLimitException:
                logger.warning(
                    f"[Parser·下载] 文件超过大小限制 | host={urlparse(raw_candidate).hostname or 'unknown'} "
                    f"| limit={format_size_bytes(limit)}"
                )
                raise
            except (httpx.HTTPError, DownloadException, OSError, TimeoutError) as exc:
                last_error = exc
                status = f" | status={exc.message}" if isinstance(exc, DownloadException) else ""
                logger.warning(
                    f"[Parser·下载] 地址下载失败 | host={urlparse(raw_candidate).hostname or 'unknown'} "
                    f"| attempt={attempt}/{len(candidates)} | error_type={type(exc).__name__}{status}"
                )

        if isinstance(last_error, DownloadException):
            raise last_error
        if isinstance(last_error, (TimeoutError, httpx.TimeoutException)):
            raise DownloadException("下载超时") from last_error
        detail = sanitize_error_text(str(last_error or ""))
        raise DownloadException(f"文件下载失败：{detail}" if detail else "文件下载失败") from last_error

    async def _stream_download(
        self,
        url: str,
        target: Path,
        headers: dict[str, str] | None,
        proxy: str | None,
        max_bytes: int,
    ) -> Path:
        client = await self.get_client(proxy=proxy)
        req_headers = {"User-Agent": _USER_AGENT, **(headers or {})}
        await aiofiles.os.makedirs(self.temp_dir, exist_ok=True)
        temporary = self.temp_dir / f".{target.name}.{uuid.uuid4().hex}.part"

        try:
            async with client.stream("GET", url, headers=req_headers) as response:
                if response.status_code >= 400:
                    raise DownloadException(f"HTTP 错误 {response.status_code}")

                content_length = _parse_content_length(response.headers.get("content-length"))
                if content_length is not None and content_length > max_bytes:
                    raise FileSizeLimitException(f"文件大小超出限制（上限 {format_size_bytes(max_bytes)}）")

                total_downloaded = 0
                async with aiofiles.open(temporary, "wb") as handle:
                    async for chunk in response.aiter_bytes(chunk_size=64 * 1024):
                        total_downloaded += len(chunk)
                        if total_downloaded > max_bytes:
                            raise FileSizeLimitException(f"文件大小超出限制（上限 {format_size_bytes(max_bytes)}）")
                        await handle.write(chunk)

            if total_downloaded == 0:
                raise DownloadException("下载得到 0 字节文件")

            await _move_to_cache(temporary, target)
            return target
        finally:
            await _unlink_safely(temporary)

    async def download_image(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        proxy: str | None = None,
        max_bytes: int = DEFAULT_IMAGE_MAX_BYTES,
    ) -> Path:
        """下载图片并校验格式合法性。"""
        target = await self.download_file(
            url,
            headers=headers,
            proxy=proxy,
            max_bytes=max_bytes,
        )
        try:
            await _verify_image_file(target)
        except (DownloadException, OSError):
            await _unlink_safely(target)
            raise
        return target

    async def download_video(
        self,
        url: str,
        *,
        filename: str | None = None,
        headers: dict[str, str] | None = None,
        proxy: str | None = None,
        fallback_urls: Sequence[str] | None = None,
        max_bytes: int | None = None,
    ) -> Path:
        """下载视频流文件。"""
        actual_name = filename if filename is not None else self._url_to_filename(url, default_suffix=".mp4")
        return await self.download_file(
            url,
            filename=actual_name,
            headers=headers,
            proxy=proxy,
            fallback_urls=fallback_urls,
            max_bytes=max_bytes,
        )

    async def download_audio(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        proxy: str | None = None,
        max_bytes: int | None = None,
    ) -> Path:
        """下载音频流文件。"""
        filename = self._url_to_filename(url, default_suffix=".mp3")
        return await self.download_file(
            url,
            filename=filename,
            headers=headers,
            proxy=proxy,
            max_bytes=max_bytes,
        )

    async def download_m3u8_video(
        self,
        url: str,
        *,
        filename: str | None = None,
        headers: dict[str, str] | None = None,
        proxy: str | None = None,
        fallback_urls: Sequence[str] | None = None,
        max_bytes: int | None = None,
        timeout: float = 300.0,
    ) -> Path:
        """通过 FFmpeg 下载 HLS 并封装为本地 MP4。"""
        limit = max_file_size_bytes() if max_bytes is None else max_bytes
        candidates = [item for item in (url, *(fallback_urls or ())) if item]
        if not candidates:
            raise DownloadException("HLS 地址为空")

        primary_url = _validate_http_url(candidates[0])
        actual_name = filename or self._url_to_filename(primary_url, default_suffix=".mp4")
        target = self.cache_dir / actual_name
        cached = await _probe_cached_file(target, limit)
        if cached is not None:
            return cached

        await aiofiles.os.makedirs(self.temp_dir, exist_ok=True)
        temporary = self.temp_dir / f".{target.stem}.{uuid.uuid4().hex}.tmp.mp4"
        last_error: Exception | None = None
        try:
            for raw_candidate in candidates:
                await _unlink_safely(temporary)
                try:
                    candidate_url = _validate_http_url(raw_candidate)
                    await self._download_hls_candidate(
                        candidate_url,
                        temporary,
                        headers=headers,
                        proxy=proxy,
                        max_bytes=limit,
                        timeout=timeout,
                    )
                    await _move_to_cache(temporary, target)
                    return target
                except FileSizeLimitException:
                    raise
                except (DownloadException, TimeoutError, OSError, RuntimeError) as exc:
                    last_error = exc
                    logger.warning(
                        f"[Parser·下载] HLS 地址失败，尝试备用地址 | "
                        f"host={urlparse(raw_candidate).hostname or 'unknown'} "
                        f"| error_type={type(exc).__name__}"
                    )
        finally:
            await _unlink_safely(temporary)
        if isinstance(last_error, DownloadException):
            raise last_error
        if isinstance(last_error, (TimeoutError, httpx.TimeoutException)):
            raise DownloadException("下载超时") from last_error
        detail = sanitize_error_text(str(last_error or ""))
        raise DownloadException(f"文件下载失败：{detail}" if detail else "文件下载失败") from last_error

    async def _download_hls_candidate(
        self,
        url: str,
        target: Path,
        *,
        headers: dict[str, str] | None,
        proxy: str | None,
        max_bytes: int,
        timeout: float,
    ) -> None:
        request_headers = {"User-Agent": _USER_AGENT, **(headers or {})}
        header_text = "\r\n".join(f"{name}: {value}" for name, value in request_headers.items())
        cmd = [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-headers",
            f"{header_text}\r\n",
        ]
        if proxy:
            cmd.extend(("-http_proxy", proxy))
        cmd.extend(("-i", url, "-c", "copy", "-movflags", "+faststart", str(target)))
        try:
            code, _, stderr = await exec_ffmpeg_cmd(cmd, timeout=timeout)
        except FFmpegUnavailable as exc:
            raise DownloadException("未检测到 FFmpeg，无法下载 HLS 视频") from exc
        if code != 0:
            detail = sanitize_error_text(stderr.decode("utf-8", errors="ignore"))[:200]
            raise DownloadException(f"FFmpeg 下载 HLS 失败（退出码 {code}）：{detail}")

        size = await _file_size_or_zero(target)
        if size <= 0:
            raise DownloadException("HLS 下载得到 0 字节文件")
        if size > max_bytes:
            raise FileSizeLimitException(f"文件大小超出限制（上限 {format_size_bytes(max_bytes)}）")

    async def download_with_ytdlp(
        self,
        url: str,
        *,
        proxy: str | None = None,
        custom_opts: Mapping[str, object] | None = None,
        cookiefile: Path | None = None,
        download_ranges: str | None = None,
        audio_only: bool = False,
        max_bytes: int | None = None,
    ) -> Path:
        """使用 yt-dlp 后台线程提取并下载多媒体。"""
        safe_url = _validate_http_url(url)
        limit = max_file_size_bytes() if max_bytes is None else max_bytes
        digest = hashlib.sha256(safe_url.encode("utf-8")).hexdigest()
        return await _run_ytdlp_download(
            safe_url,
            cache_dir=self.cache_dir,
            temp_dir=self.temp_dir,
            digest=digest,
            run_prefix=f"{digest}.{uuid.uuid4().hex}",
            proxy=proxy,
            custom_opts=custom_opts,
            cookiefile=cookiefile,
            download_ranges=download_ranges,
            audio_only=audio_only,
            limit=limit,
        )

    async def ytdlp_extract_raw(
        self,
        url: str,
        *,
        proxy: str | None = None,
        cookiefile: Path | None = None,
        headers: Mapping[str, str] | None = None,
        ignore_no_formats_error: bool = False,
    ) -> YtdlpRawInfo:
        """在后台线程读取 yt-dlp 原始元数据，不下载媒体。"""
        safe_url = _validate_http_url(url)
        return await _run_ytdlp_extract(
            safe_url,
            proxy=proxy,
            cookiefile=cookiefile,
            headers=headers,
            ignore_no_formats_error=ignore_no_formats_error,
        )

    async def clean_cache(self, max_age_seconds: int = DEFAULT_CACHE_MAX_AGE_SECONDS) -> int:
        """清理超过指定时长的缓存文件。"""
        return await _clean_cache_dir(self.cache_dir, max_age_seconds)


_GLOBAL_DOWNLOADER = Downloader()


async def download_image(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    proxy: str | None = None,
    max_bytes: int = DEFAULT_IMAGE_MAX_BYTES,
) -> Path:
    """使用共享下载器拉取并校验远程图片。"""
    return await _GLOBAL_DOWNLOADER.download_image(
        url,
        headers=headers,
        proxy=proxy,
        max_bytes=max_bytes,
    )
