"""Instagram 接口响应模型、短码解码与 DASH 清单解析。"""

from __future__ import annotations

import re
import json
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from urllib.parse import urlparse

import msgspec
from msgspec import Struct

_SHORTCODE_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
_SHORTCODE_INDEX = {char: idx for idx, char in enumerate(_SHORTCODE_ALPHABET)}
_EQMC_RE = re.compile(r'<script\b[^>]*\bid=["\']__eqmc["\'][^>]*>(.*?)</script>', re.DOTALL)
_LSD_FALLBACK_RE = re.compile(r'\["LSD",\[\],\{"token":"([^"]+)"')
_SJS_SCRIPT_RE = re.compile(r"<script\b[^>]+\bdata-sjs>(\{.+?\})</script>", re.DOTALL)
_ISO_DURATION_RE = re.compile(
    r"^P(?:(?P<days>\d+(?:\.\d+)?)D)?"
    r"(?:T(?:(?P<hours>\d+(?:\.\d+)?)H)?(?:(?P<minutes>\d+(?:\.\d+)?)M)?(?:(?P<seconds>\d+(?:\.\d+)?)S)?)?$"
)


class InstagramUser(Struct):
    username: str = ""
    full_name: str = ""
    pk: str | int | None = None
    id: str | int | None = None
    profile_pic_url: str = ""
    profile_image_uri: str = ""


class InstagramCaption(Struct):
    text: str = ""


class InstagramImageCandidate(Struct):
    url: str = ""
    width: int = 0
    height: int = 0


class InstagramImageVersions(Struct):
    candidates: list[InstagramImageCandidate] = []


class InstagramVideoVersion(Struct):
    url: str = ""
    width: int | None = None
    height: int | None = None
    type: int | None = None


class InstagramCarouselItem(Struct):
    pk: str | int | None = None
    id: str | int | None = None
    media_type: int | None = None
    video_versions: list[InstagramVideoVersion] = []
    video_dash_manifest: str | None = None
    video_duration: float | None = None
    has_audio: bool | None = None
    image_versions2: InstagramImageVersions | None = None
    display_url: str = ""
    display_uri: str = ""


class InstagramProduct(Struct):
    pk: str | int | None = None
    id: str | int | None = None
    code: str = ""
    title: str = ""
    caption: InstagramCaption | None = None
    user: InstagramUser | None = None
    taken_at: int | None = None
    view_count: int | None = None
    play_count: int | None = None
    ig_play_count: int | None = None
    like_count: int | None = None
    comment_count: int | None = None
    like_and_view_counts_disabled: bool = False
    video_versions: list[InstagramVideoVersion] = []
    video_dash_manifest: str | None = None
    video_duration: float | None = None
    has_audio: bool | None = None
    image_versions2: InstagramImageVersions | None = None
    display_url: str = ""
    display_uri: str = ""
    carousel_media: list[InstagramCarouselItem] = []


class InstagramMediaInfoResponse(Struct):
    items: list[InstagramProduct] = []


class InstagramRulingResponse(Struct):
    status: str = ""
    title: str = ""
    description: str = ""


class InstagramPolarisMedia(Struct):
    if_not_gated_logged_out: InstagramProduct | None = None


class InstagramGraphqlData(Struct):
    xig_polaris_media: InstagramPolarisMedia | None = None


class InstagramGraphqlResponse(Struct):
    data: InstagramGraphqlData | None = None


class _EqmcPayload(Struct):
    l: str = ""  # noqa: E741


@dataclass(frozen=True, slots=True)
class DashStream:
    url: str
    width: int = 0
    height: int = 0
    bandwidth: int = 0


@dataclass(frozen=True, slots=True)
class DashManifest:
    duration: float = 0.0
    video_streams: tuple[DashStream, ...] = ()
    audio_streams: tuple[DashStream, ...] = ()


def trusted_media_url(value: object) -> bool:
    """校验媒体与头像地址属于 Instagram/Meta 可信域名。"""
    if not isinstance(value, str) or not value:
        return False
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    return any(
        host == domain or host.endswith(f".{domain}") for domain in ("instagram.com", "cdninstagram.com", "fbcdn.net")
    )


def shortcode_to_media_id(shortcode: str) -> str:
    """将 Instagram 作品短码解码为数字 media_id。"""
    cleaned = shortcode.strip()
    if len(cleaned) > 28:
        cleaned = cleaned[:-28]
    if not cleaned:
        raise ValueError("Instagram 作品短码为空")
    value = 0
    for char in cleaned:
        if char not in _SHORTCODE_INDEX:
            raise ValueError("Instagram 作品短码包含非法字符")
        value = value * 64 + _SHORTCODE_INDEX[char]
    return str(value)


def extract_lsd_token(webpage: str) -> str | None:
    """从 Instagram 首页 HTML 提取未登录 GraphQL 所需的 LSD token。"""
    eqmc_match = _EQMC_RE.search(webpage)
    if eqmc_match is not None:
        try:
            payload = msgspec.json.decode(eqmc_match.group(1), type=_EqmcPayload)
            if payload.l:
                return payload.l
        except (msgspec.DecodeError, msgspec.ValidationError):
            pass
    fallback = _LSD_FALLBACK_RE.search(webpage)
    if fallback is not None and fallback.group(1):
        return fallback.group(1)
    return None


def extract_sjs_product(webpage: str) -> InstagramProduct | None:
    """从作品页内嵌的 data-sjs Relay 缓存提取作品信息。"""
    for raw_json in _SJS_SCRIPT_RE.findall(webpage):
        if "xig_polaris_media" not in raw_json:
            continue
        try:
            root = json.loads(raw_json)
        except json.JSONDecodeError:
            continue
        product_dict = _find_polaris_product_dict(root)
        if product_dict is None:
            continue
        try:
            return msgspec.convert(product_dict, type=InstagramProduct)
        except (msgspec.ValidationError, TypeError, ValueError):
            continue
    return None


def _find_polaris_product_dict(node: object) -> dict[str, object] | None:
    """在嵌套 JSON 树中查找 xig_polaris_media.if_not_gated_logged_out。"""
    stack: list[object] = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            if "xig_polaris_media" in current:
                polaris = current["xig_polaris_media"]
                if isinstance(polaris, dict) and "if_not_gated_logged_out" in polaris:
                    product = polaris["if_not_gated_logged_out"]
                    if isinstance(product, dict):
                        return {str(k): v for k, v in product.items()}
            stack.extend(current.values())
        elif isinstance(current, list):
            stack.extend(current)
    return None


def parse_iso_duration(raw: str | None) -> float:
    """解析 DASH 清单中的 ISO 8601 时长（如 PT17.566668S）。"""
    if not raw:
        return 0.0
    matched = _ISO_DURATION_RE.match(raw.strip())
    if matched is None:
        return 0.0
    days = float(matched.group("days") or 0.0)
    hours = float(matched.group("hours") or 0.0)
    minutes = float(matched.group("minutes") or 0.0)
    seconds = float(matched.group("seconds") or 0.0)
    total = days * 86400.0 + hours * 3600.0 + minutes * 60.0 + seconds
    return total if total > 0 else 0.0


def parse_dash_manifest(xml_text: str | None) -> DashManifest:
    """解析 Instagram DASH MPD XML，提取时长与音视频轨直链。"""
    if not xml_text or not xml_text.strip():
        return DashManifest()
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return DashManifest()

    raw_duration = root.attrib["mediaPresentationDuration"] if "mediaPresentationDuration" in root.attrib else None
    duration = parse_iso_duration(raw_duration)
    videos: list[DashStream] = []
    audios: list[DashStream] = []

    for adaptation in root.iter():
        if not adaptation.tag.endswith("AdaptationSet"):
            continue
        adaptation_mime = (adaptation.attrib["mimeType"] if "mimeType" in adaptation.attrib else "").lower()
        adaptation_type = (adaptation.attrib["contentType"] if "contentType" in adaptation.attrib else "").lower()
        for rep in adaptation:
            if not rep.tag.endswith("Representation"):
                continue
            mime = (rep.attrib["mimeType"] if "mimeType" in rep.attrib else adaptation_mime).lower()
            base_url = _find_base_url(rep)
            if not trusted_media_url(base_url):
                continue
            assert base_url is not None
            stream = DashStream(
                url=base_url,
                width=_parse_positive_int(rep.attrib["width"] if "width" in rep.attrib else None),
                height=_parse_positive_int(rep.attrib["height"] if "height" in rep.attrib else None),
                bandwidth=_parse_positive_int(rep.attrib["bandwidth"] if "bandwidth" in rep.attrib else None),
            )
            if mime.startswith("video/") or adaptation_type == "video" or stream.height > 0:
                videos.append(stream)
            elif mime.startswith("audio/") or adaptation_type == "audio":
                audios.append(stream)

    return DashManifest(
        duration=duration,
        video_streams=tuple(videos),
        audio_streams=tuple(audios),
    )


def _find_base_url(element: ET.Element) -> str | None:
    for child in element:
        if child.tag.endswith("BaseURL") and child.text:
            url = child.text.strip()
            if url:
                return url
    return None


def _parse_positive_int(raw: str | None) -> int:
    if not raw:
        return 0
    try:
        value = int(raw)
    except ValueError:
        return 0
    return value if value > 0 else 0
