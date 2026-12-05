"""GitHub 仓库、Issue、Pull Request 与 Release 链接解析器。"""

from __future__ import annotations

import re
from typing import ClassVar
from pathlib import Path
from urllib.parse import urlparse
from collections.abc import Sequence

import httpx

from .page import parse_repo_html, parse_thread_html, parse_release_html
from ..base import BaseParser, handle
from .models import GitHubCardPayload
from ...sender import ContentItem
from ...utils.models import Platform
from ...render.models import CustomTemplateAsset, CustomTemplatePayload
from ...utils.exceptions import ParseException, DownloadException

MAX_HTML_BYTES = 8 * 1024 * 1024
CARD_TEMPLATE_DIR = Path(__file__).resolve().parent
CARD_TEMPLATE_NAME = "card.html"
DEFAULT_HEADERS: dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}
RESERVED_OWNERS = frozenset(
    {
        "about",
        "account",
        "apps",
        "blog",
        "codespaces",
        "collections",
        "contact",
        "copilot",
        "customer-stories",
        "dashboard",
        "enterprise",
        "events",
        "explore",
        "features",
        "gist",
        "issues",
        "join",
        "login",
        "logout",
        "marketplace",
        "mobile",
        "new",
        "notifications",
        "organizations",
        "orgs",
        "pricing",
        "pulls",
        "readme",
        "search",
        "security",
        "sessions",
        "settings",
        "signup",
        "site",
        "solutions",
        "sponsors",
        "stars",
        "teams",
        "topics",
        "trending",
        "users",
        "watching",
    }
)
GITHUB_URL_PATTERN = (
    r"https?://(?:www\.)?github\.com/"
    r"(?P<owner>[A-Za-z0-9_.-]+)/(?P<repo>[A-Za-z0-9_.-]+)"
    r"(?:"
    r"/(?P<kind>issues|pull)/(?P<number>\d+)"
    r"|/(?P<releases>releases)(?:/tag/(?P<tag>[^\s/?#]+)|/latest)?"
    r"|/tree/(?P<branch>[^\s?#]+)"
    r")?"
    r"/?(?:[?#][^\s]*)?$"
)


class GitHubParser(BaseParser):
    """GitHub 官方预览卡与 README/讨论时间线解析器。"""

    platform: ClassVar[Platform] = Platform(
        name="github",
        display_name="GitHub",
    )

    async def _fetch_html(self, url: str) -> tuple[str, str]:
        client = await self.get_client()
        try:
            response = await client.get(url, headers=DEFAULT_HEADERS)
        except httpx.HTTPError as exc:
            raise ParseException("GitHub 页面请求失败，请检查网络或代理设置") from exc
        if response.status_code == 404:
            raise ParseException("GitHub 目标仓库或页面不存在")
        if response.status_code == 429:
            raise ParseException("GitHub 请求过于频繁，请稍后重试")
        if response.status_code >= 400:
            raise ParseException(f"GitHub 页面访问失败（HTTP {response.status_code}）")
        if len(response.content) > MAX_HTML_BYTES:
            raise ParseException("GitHub 页面体积过大，已跳过解析")
        return response.text, str(response.url)

    async def _download_og_cover(self, official_url: str, fallback_url: str | None) -> Path | None:
        candidates = [official_url]
        if fallback_url and fallback_url != official_url:
            candidates.append(fallback_url)
        for url in candidates:
            try:
                return await self.downloader.download_image(
                    url,
                    headers={"User-Agent": DEFAULT_HEADERS["User-Agent"], "Referer": "https://github.com/"},
                    proxy=self.proxy,
                )
            except (httpx.HTTPError, DownloadException, OSError, ValueError):
                continue
        return None

    async def _send_github_card(self, payload: GitHubCardPayload) -> None:
        cover_path = await self._download_og_cover(payload.official_og_url, payload.page_og_url)
        assets: list[CustomTemplateAsset] = []
        if cover_path is not None:
            assets.append(CustomTemplateAsset(key=payload.view.og_key, path=cover_path, width=1000))
        assets.extend(payload.assets)

        custom_template = CustomTemplatePayload(
            template_dir=CARD_TEMPLATE_DIR,
            template_name=CARD_TEMPLATE_NAME,
            data=payload.view,
            assets=tuple(assets),
            fade_bottom=payload.fade_bottom,
        )
        await self.send_info(
            title=payload.view.section_title,
            text=payload.text_summary,
            url=payload.source_url,
            cover=cover_path,
            custom_template=custom_template,
        )

    @handle("github.com", GITHUB_URL_PATTERN)
    async def parse_github(self, searched: re.Match[str]) -> Sequence[ContentItem]:
        """解析 GitHub 仓库主页、Issue、Pull Request 与 Release。"""
        owner = searched.group("owner")
        repo = searched.group("repo")
        if owner.lower() in RESERVED_OWNERS:
            raise ParseException("暂不支持该 GitHub 系统页面路径")
        if repo.endswith(".git"):
            repo = repo[:-4]

        target_url = searched.group(0)
        html, final_url = await self._fetch_html(target_url)

        final_path = urlparse(final_url).path.rstrip("/")
        thread_match = re.fullmatch(
            r"/(?P<owner>[^/]+)/(?P<repo>[^/]+)/(?P<kind>issues|pull)/(?P<num>\d+)",
            final_path,
        )
        release_match = re.fullmatch(
            r"/(?P<owner>[^/]+)/(?P<repo>[^/]+)/releases(?:/tag/(?P<tag>[^/]+)|/latest)?",
            final_path,
        )

        if thread_match is not None:
            payload = parse_thread_html(
                html,
                owner=thread_match.group("owner"),
                repo=thread_match.group("repo"),
                number=int(thread_match.group("num")),
                kind=thread_match.group("kind"),
                source_url=final_url,
                include_timeline=self.config.get_bool("include_timeline", True),
                max_timeline_items=self.config.get_int("max_timeline_items", 10),
            )
        elif release_match is not None or searched.group("releases") is not None:
            tag_hint = (release_match.group("tag") if release_match is not None else searched.group("tag")) or ""
            payload = parse_release_html(
                html,
                owner=owner,
                repo=repo,
                tag_hint=tag_hint,
                source_url=final_url,
                max_chars=self.config.get_int("readme_max_chars", 1800),
            )
        else:
            payload = parse_repo_html(
                html,
                owner=owner,
                repo=repo,
                source_url=final_url,
                append_readme=self.config.get_bool("append_readme", True),
                readme_max_chars=self.config.get_int("readme_max_chars", 1800),
            )

        await self._send_github_card(payload)
        return self.result([])
