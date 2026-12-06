"""Instagram 原生异步接口客户端（基于 curl_cffi TLS 伪装）。"""

from __future__ import annotations

import json
from typing import Final, Protocol, runtime_checkable
from urllib.parse import urlparse

import msgspec
from curl_cffi.requests.exceptions import RequestException

from gsuid_core.logger import logger

from .media import InstagramTarget
from .models import (
    InstagramProduct,
    InstagramRulingResponse,
    InstagramGraphqlResponse,
    InstagramMediaInfoResponse,
    extract_lsd_token,
    extract_sjs_product,
    shortcode_to_media_id,
)
from ...core.exceptions import ParseException

_BASE_URL: Final = "https://www.instagram.com/"
_API_BASE_URL: Final = "https://www.instagram.com/api/v1"
_GRAPHQL_URL: Final = "https://www.instagram.com/api/graphql"
_WEB_APP_ID: Final = "936619743392459"
_ASBD_ID: Final = "359341"
_GRAPHQL_DOC_ID: Final = "27130156389949648"
_GRAPHQL_FRIENDLY_NAME: Final = "PolarisLoggedOutDesktopWWWPostRootContentQuery"


@runtime_checkable
class CookieJarLike(Protocol):
    def get(self, name: str) -> str | None: ...


class HttpResponseLike(Protocol):
    status_code: int
    url: object
    text: str
    cookies: CookieJarLike


@runtime_checkable
class AsyncCurlClientLike(Protocol):
    cookies: CookieJarLike

    async def get(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        params: dict[str, str] | None = None,
        allow_redirects: bool = True,
        timeout: float = 30.0,
    ) -> HttpResponseLike: ...

    async def post(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        data: dict[str, str] | None = None,
        allow_redirects: bool = True,
        timeout: float = 30.0,
    ) -> HttpResponseLike: ...


def parse_cookie_map(cookie: str) -> dict[str, str]:
    """解析配置中的 Cookie 字符串为键值映射。"""
    result: dict[str, str] = {}
    for raw_pair in cookie.split(";"):
        name, separator, value = raw_pair.strip().partition("=")
        if separator and name and value:
            result[name.strip()] = value.strip()
    return result


def is_login_redirect(url: object) -> bool:
    """判断响应最终地址是否被重定向到登录页或首页。"""
    path = urlparse(str(url)).path
    return path.startswith("/accounts/login") or path == "/"


def _read_cookie(jar: CookieJarLike, name: str) -> str | None:
    value = jar.get(name)
    return value if isinstance(value, str) and value else None


class InstagramClient:
    """实现 Instagram 登录 API、未登录 GraphQL 与网页回退提取。"""

    def __init__(self) -> None:
        self._lsd_token: str | None = None

    @staticmethod
    def _api_headers() -> dict[str, str]:
        return {
            "X-IG-App-ID": _WEB_APP_ID,
            "X-ASBD-ID": _ASBD_ID,
            "X-IG-WWW-Claim": "0",
            "Origin": "https://www.instagram.com",
            "Referer": _BASE_URL,
            "Accept": "*/*",
        }

    async def fetch_product(
        self,
        session: AsyncCurlClientLike,
        target: InstagramTarget,
        *,
        cookie: str = "",
    ) -> InstagramProduct:
        """按登录态接口 → 未登录 GraphQL → 作品页 data-sjs 顺序提取作品数据。"""
        try:
            media_id = shortcode_to_media_id(target.shortcode)
        except ValueError as exc:
            raise ParseException("Instagram 链接作品 ID 无效") from exc

        cookie_map = parse_cookie_map(cookie)
        if "sessionid" in cookie_map:
            logged_in = await self._fetch_logged_in(session, media_id, cookie)
            if logged_in is not None:
                return logged_in

        return await self._fetch_logged_out(session, target, media_id)

    async def _fetch_logged_in(
        self,
        session: AsyncCurlClientLike,
        media_id: str,
        cookie: str,
    ) -> InstagramProduct | None:
        headers = self._api_headers()
        headers["Cookie"] = cookie
        try:
            response = await session.get(
                f"{_API_BASE_URL}/media/{media_id}/info/",
                headers=headers,
                allow_redirects=True,
                timeout=30.0,
            )
        except (RequestException, TimeoutError, OSError) as exc:
            logger.warning(f"[Parser·Instagram] 登录接口请求失败，降级未登录提取 | error_type={type(exc).__name__}")
            return None

        if is_login_redirect(response.url) or response.status_code in {401, 403}:
            logger.warning("[Parser·Instagram] 配置的 Cookie 已失效，降级未登录提取")
            return None
        if response.status_code >= 400:
            logger.warning(f"[Parser·Instagram] 登录接口返回异常状态码 | status={response.status_code}")
            return None

        try:
            payload = msgspec.json.decode(response.text, type=InstagramMediaInfoResponse)
        except (msgspec.DecodeError, msgspec.ValidationError):
            return None
        return payload.items[0] if payload.items else None

    async def _ensure_lsd_token(self, session: AsyncCurlClientLike) -> str:
        if self._lsd_token:
            return self._lsd_token
        try:
            response = await session.get(
                _BASE_URL,
                headers={"Referer": _BASE_URL},
                allow_redirects=True,
                timeout=30.0,
            )
        except (RequestException, TimeoutError, OSError) as exc:
            logger.warning(f"[Parser·Instagram] 初始化会话失败 | error_type={type(exc).__name__}")
            raise ParseException("Instagram 会话初始化失败") from exc

        token = extract_lsd_token(response.text)
        if not token:
            raise ParseException("Instagram 会话令牌获取失败")
        self._lsd_token = token
        return token

    async def _fetch_logged_out(
        self,
        session: AsyncCurlClientLike,
        target: InstagramTarget,
        media_id: str,
    ) -> InstagramProduct:
        lsd_token = await self._ensure_lsd_token(session)

        ruling, response_csrf = await self._check_ruling(session, media_id)
        csrf_token = None
        if ruling.status == "ok":
            csrf_token = response_csrf or _read_cookie(session.cookies, "csrftoken")

        product = await self._fetch_graphql(session, target, media_id, lsd_token=lsd_token, csrf_token=csrf_token)
        if product is not None:
            return product

        # GraphQL 未返回数据时清空缓存令牌，避免后续请求复用到期 LSD。
        self._lsd_token = None

        ruling_error = ": ".join(part for part in (ruling.title.strip(), ruling.description.strip()) if part)
        if "Restricted Video" in ruling_error:
            raise ParseException("该 Instagram 作品受限，需要配置 Cookie 后查看")
        if ruling_error:
            raise ParseException(f"Instagram 作品受限：{ruling_error}")
        if len(target.shortcode) > 28:
            raise ParseException("该 Instagram 作品为私密内容，需要配置已关注账号的 Cookie")

        return await self._fetch_webpage_fallback(session, target)

    async def _check_ruling(
        self,
        session: AsyncCurlClientLike,
        media_id: str,
    ) -> tuple[InstagramRulingResponse, str | None]:
        try:
            response = await session.get(
                f"{_API_BASE_URL}/web/get_ruling_for_content/",
                headers=self._api_headers(),
                params={"content_type": "MEDIA", "target_id": media_id},
                allow_redirects=True,
                timeout=30.0,
            )
        except (RequestException, TimeoutError, OSError) as exc:
            logger.debug(f"[Parser·Instagram] 可访问性预检失败 | error_type={type(exc).__name__}")
            return InstagramRulingResponse(), None
        csrf = _read_cookie(response.cookies, "csrftoken")
        if response.status_code >= 400:
            return InstagramRulingResponse(), csrf
        try:
            return msgspec.json.decode(response.text, type=InstagramRulingResponse), csrf
        except (msgspec.DecodeError, msgspec.ValidationError):
            return InstagramRulingResponse(), csrf

    async def _fetch_graphql(
        self,
        session: AsyncCurlClientLike,
        target: InstagramTarget,
        media_id: str,
        *,
        lsd_token: str,
        csrf_token: str | None,
    ) -> InstagramProduct | None:
        headers = self._api_headers()
        headers["X-FB-Friendly-Name"] = _GRAPHQL_FRIENDLY_NAME
        headers["X-FB-LSD"] = lsd_token
        headers["X-Requested-With"] = "XMLHttpRequest"
        headers["Referer"] = target.url
        if csrf_token:
            headers["X-CSRFToken"] = csrf_token

        form_data = {
            "lsd": lsd_token,
            "fb_api_caller_class": "RelayModern",
            "fb_api_req_friendly_name": _GRAPHQL_FRIENDLY_NAME,
            "server_timestamps": "true",
            "variables": json.dumps({"media_id": media_id}, separators=(",", ":")),
            "doc_id": _GRAPHQL_DOC_ID,
        }
        try:
            response = await session.post(
                _GRAPHQL_URL,
                headers=headers,
                data=form_data,
                allow_redirects=True,
                timeout=30.0,
            )
        except (RequestException, TimeoutError, OSError) as exc:
            logger.warning(f"[Parser·Instagram] GraphQL 请求失败 | error_type={type(exc).__name__}")
            return None

        if response.status_code >= 400:
            return None
        try:
            payload = msgspec.json.decode(response.text, type=InstagramGraphqlResponse)
        except (msgspec.DecodeError, msgspec.ValidationError):
            return None
        if payload.data is None or payload.data.xig_polaris_media is None:
            return None
        return payload.data.xig_polaris_media.if_not_gated_logged_out

    async def _fetch_webpage_fallback(
        self,
        session: AsyncCurlClientLike,
        target: InstagramTarget,
    ) -> InstagramProduct:
        try:
            response = await session.get(
                f"https://www.instagram.com/p/{target.shortcode}/",
                headers={"Referer": _BASE_URL},
                allow_redirects=True,
                timeout=30.0,
            )
        except (RequestException, TimeoutError, OSError) as exc:
            logger.warning(f"[Parser·Instagram] 作品页兜底请求失败 | error_type={type(exc).__name__}")
            raise ParseException("Instagram 作品信息获取失败") from exc

        if is_login_redirect(response.url):
            raise ParseException("Instagram 匿名访问受限，请配置 Cookie 或稍后再试")
        product = extract_sjs_product(response.text)
        if product is None:
            raise ParseException("Instagram 未返回有效作品数据，请检查作品是否公开或配置 Cookie")
        return product
