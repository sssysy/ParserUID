"""FFmpeg 与多媒体合成工具链。"""

from __future__ import annotations

import os
import uuid
import errno
import shutil
import asyncio
from pathlib import Path
from collections.abc import Sequence

import msgspec

from gsuid_core.pool import to_thread
from gsuid_core.logger import logger

from ..core.paths import DOWNLOAD_TEMP_DIR, DOWNLOAD_CACHE_DIR
from ..core.exceptions import sanitize_error_text

_FFMPEG_PATH: str | None = None


class FFmpegUnavailable(RuntimeError):
    """未找到可用的 FFmpeg 可执行文件。"""


class _FfprobeFormat(msgspec.Struct):
    duration: float | int | str | None = None


class _FfprobePayload(msgspec.Struct):
    format: _FfprobeFormat | None = None


def _imageio_ffmpeg_path() -> str | None:
    """查找 imageio-ffmpeg 捆绑的二进制。"""
    try:
        import imageio_ffmpeg
    except ImportError:
        return None
    try:
        candidate = imageio_ffmpeg.get_ffmpeg_exe()
        return candidate if isinstance(candidate, str) else None
    except (OSError, RuntimeError, ValueError):
        return None


def get_ffmpeg_path() -> str:
    """获取 FFmpeg 可执行路径，优先系统路径，降级到 imageio-ffmpeg。"""
    global _FFMPEG_PATH
    if _FFMPEG_PATH is not None:
        return _FFMPEG_PATH

    system = shutil.which("ffmpeg")
    if system is not None:
        _FFMPEG_PATH = system
        return system

    bundled = _imageio_ffmpeg_path()
    if bundled is not None and Path(bundled).is_file():
        _FFMPEG_PATH = bundled
        return bundled

    raise FFmpegUnavailable("未检测到 FFmpeg，请安装 FFmpeg 或 imageio-ffmpeg")


def get_ffprobe_path() -> str | None:
    """获取系统 ffprobe 可执行路径。"""
    return shutil.which("ffprobe")


async def exec_ffmpeg_cmd(
    cmd: Sequence[str],
    *,
    timeout: float = 120.0,
) -> tuple[int, bytes, bytes]:
    """异步执行 FFmpeg 命令。"""
    ffmpeg_exe = get_ffmpeg_path()
    full_cmd = [ffmpeg_exe, *cmd[1:]] if cmd and cmd[0] == "ffmpeg" else list(cmd)
    proc = await asyncio.create_subprocess_exec(
        *full_cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except TimeoutError as exc:
        proc.kill()
        await proc.wait()
        raise TimeoutError(f"FFmpeg 执行超时：{timeout}s") from exc
    return proc.returncode or 0, stdout, stderr


async def probe_duration(path: Path) -> float | None:
    """用 ffprobe 读取媒体时长；未安装 ffprobe 时返回未知。"""
    ffprobe = get_ffprobe_path()
    if ffprobe is None:
        return None
    proc = await asyncio.create_subprocess_exec(
        ffprobe,
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "json",
        str(path),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=30.0)
    if proc.returncode != 0:
        return None
    try:
        payload = msgspec.json.decode(stdout, type=_FfprobePayload)
    except (msgspec.DecodeError, msgspec.ValidationError):
        return None
    if payload.format is None or payload.format.duration is None:
        return None
    try:
        value = float(payload.format.duration)
    except ValueError:
        return None
    return value if value >= 0 else None


@to_thread
def _prepare_temp_output_path(target_path: Path) -> Path:
    temp_dir = DOWNLOAD_TEMP_DIR if target_path.parent == DOWNLOAD_CACHE_DIR else target_path.parent
    temp_dir.mkdir(parents=True, exist_ok=True)
    return temp_dir / f".{target_path.stem}.{uuid.uuid4().hex}.tmp{target_path.suffix}"


@to_thread
def _move_into_place(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(source, target)
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
        shutil.move(str(source), str(target))


@to_thread
def _unlink_safely(path: Path) -> None:
    path.unlink(missing_ok=True)


@to_thread
def _has_nonempty_file(path: Path) -> bool:
    return path.is_file() and path.stat().st_size > 0


async def merge_av(
    *,
    video_path: Path,
    audio_path: Path,
    output_path: Path,
) -> Path:
    """合并音视频为单个媒体文件。"""
    temp_path = await _prepare_temp_output_path(output_path)
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(video_path),
        "-i",
        str(audio_path),
        "-c",
        "copy",
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        str(temp_path),
    ]
    try:
        code, _, stderr = await exec_ffmpeg_cmd(cmd)
        if code != 0:
            detail = sanitize_error_text(stderr.decode("utf-8", errors="ignore"))[:300]
            logger.warning(f"[Parser·媒体] 音视频合并失败 | code={code} | detail={detail}")
            raise RuntimeError(f"音视频合并失败，退出码：{code}")
        await _move_into_place(temp_path, output_path)
        return output_path
    finally:
        await _unlink_safely(temp_path)


async def merge_to_live_mp4(
    *,
    image_path: Path,
    video_path: Path,
    output_path: Path,
    bgm_path: Path | None = None,
) -> Path:
    """将静态封面与实况片段合成可播放的 Live Photo MP4。"""
    temp_path = await _prepare_temp_output_path(output_path)
    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(video_path),
        "-loop",
        "1",
        "-i",
        str(image_path),
    ]
    if bgm_path is not None:
        cmd.extend(("-i", str(bgm_path)))
    cmd.extend(
        [
            "-map",
            "2:a:0" if bgm_path is not None else "0:a?",
            "-filter_complex",
            "[1:v][0:v]scale2ref=iw:ih[bg][fg];[bg][fg]overlay=shortest=1,format=yuv420p[v]",
            "-map",
            "[v]",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-c:a",
            "aac",
            "-shortest",
            "-movflags",
            "+faststart",
            str(temp_path),
        ]
    )
    try:
        code, _, stderr = await exec_ffmpeg_cmd(cmd)
        if code != 0:
            detail = sanitize_error_text(stderr.decode("utf-8", errors="ignore"))[:300]
            logger.warning(f"[Parser·媒体] 实况合成失败 | code={code} | detail={detail}")
            raise RuntimeError(f"实况合成失败，退出码：{code}")
        await _move_into_place(temp_path, output_path)
        return output_path
    finally:
        await _unlink_safely(temp_path)


async def video_to_gif(
    *,
    video_path: Path,
    output_path: Path,
) -> Path:
    """保留原分辨率与帧率，将短视频转换为循环播放的 GIF 动图。"""
    if await _has_nonempty_file(output_path):
        return output_path
    temp_path = await _prepare_temp_output_path(output_path)
    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(video_path),
        "-filter_complex",
        "[0:v]split[a][b];[a]palettegen[p];[b][p]paletteuse",
        "-loop",
        "0",
        str(temp_path),
    ]
    try:
        code, _, stderr = await exec_ffmpeg_cmd(cmd)
        if code != 0:
            detail = sanitize_error_text(stderr.decode("utf-8", errors="ignore"))[:300]
            logger.warning(f"[Parser·媒体] 视频转 GIF 失败 | code={code} | detail={detail}")
            raise RuntimeError(f"视频转 GIF 失败，退出码：{code}")
        await _move_into_place(temp_path, output_path)
        return output_path
    finally:
        await _unlink_safely(temp_path)
