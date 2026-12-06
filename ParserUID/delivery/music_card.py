"""QQ 音乐卡片签名客户端。"""

from __future__ import annotations

from urllib.parse import urlsplit

import httpx
import msgspec
from msgspec import Struct, field

from gsuid_core.logger import logger

from ..core.config import proxy_url, music_sign_api_url, music_sign_custom_params
from ..core.models import MusicCardInfo
from ..core.exceptions import MusicCardException


class _CardConfig(Struct, frozen=True):
    token: str = ""


class _MusicMeta(Struct, frozen=True):
    musicUrl: str = ""
    jumpUrl: str = ""
    preview: str = ""
    title: str = ""
    desc: str = ""


class _CardMeta(Struct, frozen=True):
    music: _MusicMeta = field(default_factory=_MusicMeta)


class _SignedCard(Struct, frozen=True):
    app: str = ""
    view: str = ""
    config: _CardConfig = field(default_factory=_CardConfig)
    meta: _CardMeta = field(default_factory=_CardMeta)


class _CardResponse(Struct, frozen=True):
    code: int = 0
    msg: str = ""
    message: str = ""
    data: msgspec.Raw = msgspec.Raw()


async def sign_music_card(info: MusicCardInfo) -> str:
    """请求签名服务并返回原样可发送的 QQ 音乐卡片 JSON。"""
    _validate_info(info)
    api_url = music_sign_api_url()
    if not api_url:
        logger.warning("[Parser·音乐卡片] 未配置音乐签名 API 地址")
        raise MusicCardException("未配置音乐签名 API 地址")
    if not _is_http_url(api_url):
        logger.warning("[Parser·音乐卡片] 音乐签名 API 地址无效")
        raise MusicCardException("音乐签名 API 地址无效")

    params: dict[str, str] = {
        "url": info.audio_url,
        "jump": info.source_url,
        "format": "qq",
    }
    if info.title:
        params["song"] = info.title
    if info.artist:
        params["singer"] = info.artist
    if info.cover_url:
        params["cover"] = info.cover_url
    params.update(music_sign_custom_params())

    try:
        request_url = httpx.URL(api_url).copy_merge_params(params)
    except httpx.InvalidURL as exc:
        logger.warning("[Parser·音乐卡片] 音乐签名 API 地址无效")
        raise MusicCardException("音乐签名 API 地址无效") from exc

    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(20.0, connect=10.0),
            follow_redirects=False,
            proxy=proxy_url(),
        ) as client:
            response = await client.get(request_url)
    except (httpx.HTTPError, OSError, TimeoutError) as exc:
        logger.warning(f"[Parser·音乐卡片] 签名请求失败 | error_type={type(exc).__name__}")
        raise MusicCardException("QQ 音乐卡片签名服务不可用") from exc

    if response.status_code != 200:
        logger.warning(f"[Parser·音乐卡片] 签名服务状态异常 | status={response.status_code}")
        raise MusicCardException("QQ 音乐卡片签名服务返回错误")
    if len(response.content) > 1024 * 1024:
        logger.warning("[Parser·音乐卡片] 签名响应超过大小限制")
        raise MusicCardException("QQ 音乐卡片签名响应过大")

    try:
        payload = msgspec.json.decode(response.content, type=_CardResponse)
    except (msgspec.DecodeError, msgspec.ValidationError, ValueError) as exc:
        logger.warning(f"[Parser·音乐卡片] 签名响应解析失败 | error_type={type(exc).__name__}")
        raise MusicCardException("QQ 音乐卡片签名响应无效") from exc

    if not 0 <= payload.code <= 200:
        logger.warning(f"[Parser·音乐卡片] 签名服务拒绝请求 | code={payload.code}")
        raise MusicCardException("QQ 音乐卡片签名失败")

    card, signed_json = _extract_signed_card(payload.data, payload.message)
    _validate_card(
        card,
        expected_audio_url=params["url"],
        expected_source_url=params["jump"],
    )
    return signed_json


def _extract_signed_card(raw_data: msgspec.Raw, message: str) -> tuple[_SignedCard, str]:
    raw_bytes = bytes(raw_data).strip()
    if raw_bytes and raw_bytes != b"null":
        try:
            if raw_bytes.startswith(b'"'):
                signed_json = msgspec.json.decode(raw_bytes, type=str)
                card = msgspec.json.decode(signed_json, type=_SignedCard)
            elif raw_bytes.startswith(b"{"):
                card = msgspec.json.decode(raw_bytes, type=_SignedCard)
                signed_json = raw_bytes.decode("utf-8")
            else:
                raise MusicCardException("QQ 音乐卡片内容无效")
        except (msgspec.DecodeError, msgspec.ValidationError, UnicodeDecodeError, ValueError) as exc:
            logger.warning(f"[Parser·音乐卡片] 签名卡片解析失败 | error_type={type(exc).__name__}")
            raise MusicCardException("QQ 音乐卡片内容无效") from exc
        return card, signed_json

    fallback_json = message.strip()
    if not fallback_json:
        logger.warning("[Parser·音乐卡片] 签名服务未返回卡片内容")
        raise MusicCardException("QQ 音乐卡片签名失败")
    try:
        card = msgspec.json.decode(fallback_json, type=_SignedCard)
    except (msgspec.DecodeError, msgspec.ValidationError, ValueError) as exc:
        logger.warning(f"[Parser·音乐卡片] 签名卡片解析失败 | error_type={type(exc).__name__}")
        raise MusicCardException("QQ 音乐卡片内容无效") from exc
    return card, fallback_json


def _validate_info(info: MusicCardInfo) -> None:
    if not info.title.strip():
        raise MusicCardException("QQ 音乐卡片缺少歌曲标题")
    if not _is_http_url(info.audio_url) or not _is_http_url(info.source_url):
        raise MusicCardException("QQ 音乐卡片链接无效")
    if info.cover_url and not _is_http_url(info.cover_url):
        raise MusicCardException("QQ 音乐卡片封面链接无效")


def _validate_card(
    card: _SignedCard,
    *,
    expected_audio_url: str,
    expected_source_url: str,
) -> None:
    if card.app != "com.tencent.music.lua" or card.view != "music":
        raise MusicCardException("QQ 音乐卡片类型无效")
    if not card.config.token:
        raise MusicCardException("QQ 音乐卡片缺少签名")
    music = card.meta.music
    if music.musicUrl != expected_audio_url and music.musicUrl.replace(" ", "+") != expected_audio_url:
        raise MusicCardException("QQ 音乐卡片播放地址不一致")
    if music.jumpUrl != expected_source_url:
        raise MusicCardException("QQ 音乐卡片跳转地址不一致")


def _is_http_url(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        parsed.port
    except ValueError:
        return False
    return (
        parsed.scheme.lower() in {"http", "https"}
        and bool(parsed.hostname)
        and parsed.username is None
        and parsed.password is None
    )
