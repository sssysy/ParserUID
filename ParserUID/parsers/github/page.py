"""GitHub 仓库、Issue、Pull Request 与 Release 页面 HTML 提取与块解析。"""

from __future__ import annotations

import re
import hashlib
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse

import msgspec
from bs4 import Tag, BeautifulSoup

from .models import (
    GitHubActor,
    GitHubBlock,
    GitHubCardView,
    GitHubLabelTag,
    GitHubTextBlock,
    GitHubTextStyle,
    GitHubTableBlock,
    GitHubCardPayload,
    GitHubTimelineItem,
    GitHubTimelineNode,
    GitHubReactionBadge,
    GitHubReactionGroup,
    GitHubTimelineEvent,
    GitHubTimelineComment,
    GitHubEmbeddedEnvelope,
)
from ...render.models import CardAsset

SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
COLOR_LABEL_RE = re.compile(r"--label-r:\s*(\d+);\s*--label-g:\s*(\d+);\s*--label-b:\s*(\d+)")
TRUSTED_IMAGE_HOST_SUFFIXES = (
    "githubassets.com",
    "githubusercontent.com",
    "github.com",
)
REACTION_EMOJI_MAP: dict[str, str] = {
    "THUMBS_UP": "👍",
    "THUMBS_DOWN": "👎",
    "LAUGH": "😄",
    "HOORAY": "🎉",
    "CONFUSED": "😕",
    "HEART": "❤️",
    "ROCKET": "🚀",
    "EYES": "👀",
}
AUTHOR_ASSOC_MAP: dict[str, str] = {
    "OWNER": "Owner",
    "MEMBER": "Member",
    "COLLABORATOR": "Collaborator",
    "CONTRIBUTOR": "Contributor",
}


class _AssetCollector:
    """收集并去重模板需要预下载的远程图片资产。"""

    def __init__(self) -> None:
        self._by_key: dict[str, CardAsset] = {}

    def register_avatar(self, url: str | None) -> str:
        if not url or not _is_trusted_image_url(url):
            return ""
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
        key = f"avatar_{digest}"
        if key not in self._by_key:
            self._by_key[key] = CardAsset(key=key, url=url, circle_size=84)
        return key

    def register_image(self, url: str) -> str:
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
        key = f"img_{digest}"
        if key not in self._by_key:
            self._by_key[key] = CardAsset(key=key, url=url, max_width=880, max_height=1600)
        return key

    def assets(self) -> tuple[CardAsset, ...]:
        return tuple(self._by_key.values())


def _attr_str(tag: Tag, name: str) -> str:
    raw = tag.attrs.get(name)
    if isinstance(raw, str):
        return raw.strip()
    if isinstance(raw, list):
        return " ".join(str(item) for item in raw).strip()
    return ""


def _attr_classes(tag: Tag) -> set[str]:
    raw = tag.attrs.get("class")
    if isinstance(raw, str):
        return {part for part in raw.split() if part}
    if isinstance(raw, list):
        return {str(part) for part in raw if str(part)}
    return set()


def _is_trusted_image_url(url: str) -> bool:
    if not url:
        return False
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    return (
        parsed.scheme in {"http", "https"}
        and not parsed.username
        and not parsed.password
        and any(host == suffix or host.endswith(f".{suffix}") for suffix in TRUSTED_IMAGE_HOST_SUFFIXES)
    )


def _contrast_fg(hex_color: str) -> str:
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return "#1f2328"
    try:
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except ValueError:
        return "#1f2328"
    luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255.0
    return "#ffffff" if luminance < 0.58 else "#1f2328"


def _clean_inline_text(node: Tag) -> str:
    text = node.get_text(" ", strip=True)
    lines = [" ".join(line.split()) for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def _trim_text(text: str, limit: int) -> str:
    cleaned = text.strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[:limit].rstrip() + "…"


def _format_iso_date(iso: str) -> str:
    return iso[:10] if iso else ""


def _official_og_url(subpath: str) -> str:
    day_token = datetime.now(tz=timezone.utc).strftime("%Y%m%d")
    return f"https://opengraph.githubassets.com/{day_token}/{subpath.lstrip('/')}"


def _extract_og_urls(soup: BeautifulSoup, official_subpath: str) -> tuple[str, str | None]:
    meta = soup.find("meta", property="og:image")
    page_og: str | None = None
    if isinstance(meta, Tag):
        candidate = _attr_str(meta, "content")
        if _is_trusted_image_url(candidate):
            page_og = candidate
    if page_og is not None:
        host = (urlparse(page_og).hostname or "").lower()
        if host == "opengraph.githubassets.com":
            return page_og, page_og
    return _official_og_url(official_subpath), page_og


def _extract_meta_title(soup: BeautifulSoup, fallback: str) -> str:
    meta = soup.find("meta", property="og:title")
    if isinstance(meta, Tag):
        text = _attr_str(meta, "content")
        if text:
            return text
    if soup.title and soup.title.string:
        return soup.title.string.strip()
    return fallback


def _extract_meta_desc(soup: BeautifulSoup) -> str:
    meta = soup.find("meta", property="og:description")
    if isinstance(meta, Tag):
        return _attr_str(meta, "content")
    return ""


def _extract_markdown_blocks(
    container: Tag,
    *,
    max_chars: int,
    max_table_rows: int = 10,
    compact: bool = False,
) -> tuple[tuple[GitHubBlock, ...], bool]:
    blocks: list[GitHubBlock] = []
    used_chars = 0
    truncated = False

    def add_block(blk: GitHubBlock, cost: int) -> bool:
        nonlocal used_chars, truncated
        if used_chars + cost > max_chars:
            if not blocks and isinstance(blk, GitHubTextBlock):
                clipped = blk.text[: max(40, max_chars - 20)].rstrip() + "…"
                blocks.append(GitHubTextBlock(text=clipped, style=blk.style, label=blk.label))
                truncated = True
                return False
            if blocks:
                truncated = True
                return False
        blocks.append(blk)
        used_chars += cost
        return True

    def walk(parent: Tag) -> None:
        nonlocal truncated
        for child in parent.children:
            if truncated:
                return
            if not isinstance(child, Tag):
                continue
            name = child.name.lower()
            classes = _attr_classes(child)

            if name == "div" and "markdown-heading" in classes:
                walk(child)
                continue

            if name == "div" and "markdown-alert" in classes:
                title_el = child.select_one(".markdown-alert-title")
                label = title_el.get_text(" ", strip=True) if isinstance(title_el, Tag) else "Note"
                paras = [
                    _clean_inline_text(p) for p in child.find_all("p") if "markdown-alert-title" not in _attr_classes(p)
                ]
                body = "\n".join(p for p in paras if p)
                if body:
                    add_block(GitHubTextBlock(text=body, style="alert", label=label), len(body) + 40)
                continue

            if (name == "div" and "highlight" in classes) or name == "pre":
                code_el = child.find("pre") if name != "pre" else child
                target = code_el if isinstance(code_el, Tag) else child
                code_text = target.get_text("").strip("\n")
                if code_text:
                    cap = 260 if compact else 420
                    if len(code_text) > cap:
                        code_text = code_text[:cap].rstrip() + "\n..."
                    add_block(GitHubTextBlock(text=code_text, style="code"), len(code_text) + 30)
                continue

            if name in ("h1", "h2", "h3", "h4"):
                txt = _clean_inline_text(child)
                if txt:
                    style: GitHubTextStyle = (
                        "heading3"
                        if compact
                        else ("heading1" if name == "h1" else ("heading2" if name == "h2" else "heading3"))
                    )
                    add_block(GitHubTextBlock(text=txt, style=style), len(txt) + 20)
                continue

            if name == "p":
                txt = _clean_inline_text(child)
                if txt:
                    add_block(GitHubTextBlock(text=txt, style="paragraph"), len(txt))
                continue

            if name == "blockquote":
                txt = _clean_inline_text(child)
                if txt:
                    add_block(GitHubTextBlock(text=txt, style="quote"), len(txt) + 20)
                continue

            if name in ("ul", "ol"):
                for li in child.find_all("li", recursive=False):
                    if truncated:
                        return
                    txt = _clean_inline_text(li)
                    if txt:
                        add_block(GitHubTextBlock(text=txt, style="list_item"), len(txt) + 10)
                continue

            if name == "table":
                thead_cells = [_clean_inline_text(th) for th in child.select("thead tr th")]
                body_rows_raw = child.select("tbody tr")
                if not thead_cells and body_rows_raw:
                    first_cells = body_rows_raw[0].find_all(["th", "td"])
                    thead_cells = [_clean_inline_text(c) for c in first_cells]
                    body_rows_raw = body_rows_raw[1:]
                parsed_rows: list[tuple[str, ...]] = []
                for tr in body_rows_raw[:max_table_rows]:
                    cells = tuple(_clean_inline_text(td) for td in tr.find_all(["td", "th"]))
                    if any(cells):
                        parsed_rows.append(cells)
                extra_rows = max(0, len(body_rows_raw) - len(parsed_rows))
                if parsed_rows:
                    cost = sum(len(c) for c in thead_cells) + sum(len(c) for row in parsed_rows for c in row) + 80
                    add_block(
                        GitHubTableBlock(
                            headers=tuple(thead_cells),
                            rows=tuple(parsed_rows),
                            truncated_rows=extra_rows,
                        ),
                        cost,
                    )
                continue

            if name == "hr":
                if blocks and not (isinstance(blocks[-1], GitHubTextBlock) and blocks[-1].style == "divider"):
                    add_block(GitHubTextBlock(text="", style="divider"), 10)
                continue

            if name in ("div", "section", "markdown-accessiblity-table", "article", "details", "center"):
                walk(child)

    walk(container)
    if not blocks:
        fallback = _clean_inline_text(container)
        if fallback:
            if len(fallback) > max_chars:
                fallback = _trim_text(fallback, max_chars)
                truncated = True
            blocks.append(GitHubTextBlock(text=fallback, style="paragraph"))

    cleaned: list[GitHubBlock] = []
    for idx, blk in enumerate(blocks):
        if isinstance(blk, GitHubTextBlock) and blk.style in ("heading1", "heading2", "heading3"):
            nxt = blocks[idx + 1] if idx + 1 < len(blocks) else None
            if nxt is None or (
                isinstance(nxt, GitHubTextBlock)
                and nxt.style in ("heading1", "heading2", "heading3")
                and nxt.style <= blk.style
            ):
                continue
        cleaned.append(blk)
    while (
        cleaned
        and isinstance(cleaned[-1], GitHubTextBlock)
        and cleaned[-1].style
        in (
            "heading1",
            "heading2",
            "heading3",
            "divider",
        )
    ):
        cleaned.pop()
    return tuple(cleaned), truncated


def _extract_comment_image_keys(
    node: Tag,
    base_url: str,
    collector: _AssetCollector,
    *,
    limit: int = 3,
) -> tuple[str, ...]:
    keys: list[str] = []
    seen_urls: set[str] = set()
    for img in node.find_all("img"):
        src = _attr_str(img, "src")
        if not src:
            continue
        if src.startswith("/"):
            src = urljoin(base_url, src)
        if src in seen_urls or src.endswith("#gh-dark-mode-only"):
            continue
        if "github.githubassets.com/images/icons/emoji" in src or "emoji" in _attr_classes(img):
            continue
        canonical = _attr_str(img, "data-canonical-src")
        if "img.shields.io" in src or ("camo.githubusercontent.com" in src and "shields.io" in canonical):
            continue
        if not _is_trusted_image_url(src):
            continue
        seen_urls.add(src)
        keys.append(collector.register_image(src))
        if len(keys) >= limit:
            break
    return tuple(keys)


def parse_repo_html(
    html: str,
    *,
    owner: str,
    repo: str,
    source_url: str,
    append_readme: bool = True,
    readme_max_chars: int = 1800,
) -> GitHubCardPayload:
    """解析 GitHub 仓库主页。"""
    soup = BeautifulSoup(html, "lxml")
    official_og, page_og = _extract_og_urls(soup, f"{owner}/{repo}")
    meta_items: list[str] = [f"{owner}/{repo}"]
    license_el = soup.select_one("a[href*='LICENSE']")
    if isinstance(license_el, Tag):
        lic_text = _clean_inline_text(license_el)
        if lic_text and lic_text.upper() != "LICENSE" and len(lic_text) <= 40:
            meta_items.append(lic_text)

    blocks: tuple[GitHubBlock, ...] = ()
    truncated = False
    if append_readme and readme_max_chars > 0:
        article = soup.find("article", class_="markdown-body")
        if isinstance(article, Tag):
            blocks, truncated = _extract_markdown_blocks(
                article,
                max_chars=readme_max_chars,
                max_table_rows=10,
            )

    section_title = "README.md" if blocks else f"{owner}/{repo}"
    view = GitHubCardView(
        og_key="og",
        section_title=section_title,
        meta_items=tuple(meta_items),
        blocks=blocks,
    )
    return GitHubCardPayload(
        title=_extract_meta_title(soup, f"{owner}/{repo}"),
        source_url=source_url,
        official_og_url=official_og,
        page_og_url=page_og,
        view=view,
        assets=(),
        view_name="repo",
        fade_bottom=truncated,
        author_name=owner,
        text_summary=_extract_meta_desc(soup),
    )


def _issue_reactions(groups: list[GitHubReactionGroup]) -> tuple[GitHubReactionBadge, ...]:
    out: list[GitHubReactionBadge] = []
    for group in groups:
        emoji = REACTION_EMOJI_MAP.get(group.content)
        total = group.reactors.totalCount
        if emoji and total > 0:
            out.append(GitHubReactionBadge(emoji=emoji, count=total))
    return tuple(out)


def _html_to_blocks_and_images(
    body_html: str,
    body_text: str,
    *,
    base_url: str,
    max_chars: int,
    collector: _AssetCollector,
) -> tuple[tuple[GitHubBlock, ...], tuple[str, ...], bool]:
    if body_html:
        fragment = BeautifulSoup(f"<div>{body_html}</div>", "lxml")
        if isinstance(fragment.div, Tag):
            blocks, truncated = _extract_markdown_blocks(
                fragment.div,
                max_chars=max_chars,
                max_table_rows=6,
                compact=True,
            )
            image_keys = _extract_comment_image_keys(fragment.div, base_url, collector)
            return blocks, image_keys, truncated
    if body_text.strip():
        clipped = _trim_text(body_text, max_chars)
        return (GitHubTextBlock(text=clipped, style="paragraph"),), (), len(body_text.strip()) > max_chars
    return (), (), False


def _actor_info(actor: GitHubActor | None, collector: _AssetCollector) -> tuple[str, str]:
    if actor is None:
        return "", ""
    name = actor.login or actor.name or ""
    avatar_key = collector.register_avatar(actor.avatarUrl)
    return name, avatar_key


def _is_supported_issue_node(node: GitHubTimelineNode) -> bool:
    if node.typename in ("IssueComment", "ClosedEvent", "ReopenedEvent"):
        return True
    if node.typename == "ReferencedEvent":
        return node.commit is not None
    if node.typename == "CrossReferencedEvent":
        return node.source is not None
    return False


def _issue_node_to_entry(
    node: GitHubTimelineNode,
    *,
    base_url: str,
    collector: _AssetCollector,
) -> GitHubTimelineItem | None:
    if not _is_supported_issue_node(node):
        return None
    timestamp = _format_iso_date(node.createdAt)
    if node.typename == "IssueComment":
        author_name, avatar_key = _actor_info(node.author, collector)
        blocks, image_keys, truncated = _html_to_blocks_and_images(
            node.bodyHTML,
            node.body,
            base_url=base_url,
            max_chars=560,
            collector=collector,
        )
        assoc = AUTHOR_ASSOC_MAP.get(node.authorAssociation.upper(), "")
        return GitHubTimelineComment(
            author_name=author_name or "GitHub User",
            avatar_key=avatar_key,
            timestamp=timestamp,
            blocks=blocks,
            image_keys=image_keys,
            role_badges=(assoc,) if assoc else (),
            reactions=_issue_reactions(node.reactionGroups),
            truncated=truncated,
        )

    actor_name, avatar_key = _actor_info(node.actor, collector)
    if node.typename == "ReferencedEvent" and node.commit is not None:
        msg = node.commit.message.splitlines()[0] if node.commit.message else ""
        repo_name = node.commit.repository.name if node.commit.repository is not None else ""
        action = (
            f"added a commit in {repo_name} that referenced this issue"
            if repo_name
            else "added a commit that referenced this issue"
        )
        return GitHubTimelineEvent(
            actor_name=actor_name,
            avatar_key=avatar_key,
            action_text=action,
            timestamp=timestamp,
            tone="commit",
            detail=_trim_text(msg, 90),
            ref_code=node.commit.abbreviatedOid,
        )

    if node.typename == "CrossReferencedEvent" and node.source is not None:
        num = node.source.number
        return GitHubTimelineEvent(
            actor_name=actor_name,
            avatar_key=avatar_key,
            action_text="mentioned this issue",
            timestamp=timestamp,
            tone="commit",
            detail=_trim_text(node.source.title, 90),
            ref_code=f"#{num}" if num is not None else "",
        )

    if node.typename == "ClosedEvent":
        reason = (node.stateReason or "").upper()
        reason_text = "as not planned" if reason == "NOT_PLANNED" else "as completed"
        return GitHubTimelineEvent(
            actor_name=actor_name,
            avatar_key=avatar_key,
            action_text=f"closed this {reason_text}",
            timestamp=timestamp,
            tone="closed",
        )

    if node.typename == "ReopenedEvent":
        return GitHubTimelineEvent(
            actor_name=actor_name,
            avatar_key=avatar_key,
            action_text="reopened this",
            timestamp=timestamp,
            tone="open",
        )

    return None


def _try_parse_react_issue(
    soup: BeautifulSoup,
    *,
    owner: str,
    repo: str,
    number: int,
    source_url: str,
    official_og: str,
    page_og: str | None,
    include_timeline: bool,
    max_timeline_items: int,
) -> GitHubCardPayload | None:
    script = soup.find("script", attrs={"data-target": "react-app.embeddedData"})
    if not isinstance(script, Tag) or not script.string:
        return None
    try:
        envelope = msgspec.json.decode(str(script.string), type=GitHubEmbeddedEnvelope)
    except msgspec.DecodeError:
        return None
    route = envelope.payload.issueViewerRoute
    if route is None or route.data.repository.issue is None:
        return None
    issue = route.data.repository.issue

    raw_state = issue.state.upper()
    state_label = "Closed" if raw_state == "CLOSED" else "Open"
    state_tone = "closed" if raw_state == "CLOSED" else "open"

    labels: list[GitHubLabelTag] = []
    for edge in issue.labels.edges:
        if edge.node is None or not edge.node.name:
            continue
        bg = "#" + edge.node.color.lstrip("#")
        labels.append(GitHubLabelTag(name=edge.node.name, bg_hex=bg, fg_hex=_contrast_fg(bg)))

    collector = _AssetCollector()
    timeline: list[GitHubTimelineItem] = []
    total_count = 0
    if include_timeline:
        cap = max(1, max_timeline_items)
        op_name, op_avatar_key = _actor_info(issue.author, collector)
        op_blocks, op_image_keys, op_trunc = _html_to_blocks_and_images(
            issue.bodyHTML,
            issue.body,
            base_url=source_url,
            max_chars=750,
            collector=collector,
        )
        if not op_blocks and not op_image_keys:
            op_blocks = (GitHubTextBlock(text="（未填写正文）", style="paragraph"),)
        op_assoc = AUTHOR_ASSOC_MAP.get(issue.authorAssociation.upper(), "")
        op_badges = ("Author", op_assoc) if (op_assoc and op_assoc != "Author") else ("Author",)
        timeline.append(
            GitHubTimelineComment(
                author_name=op_name or "GitHub User",
                avatar_key=op_avatar_key,
                timestamp=_format_iso_date(issue.createdAt),
                blocks=op_blocks,
                image_keys=op_image_keys,
                role_badges=op_badges,
                reactions=_issue_reactions(issue.reactionGroups),
                is_author=True,
                truncated=op_trunc,
            )
        )
        total_count = 1

        edges = issue.timelineItems.edges or issue.backTimelineItems.edges
        for edge in edges:
            if edge.node is None:
                continue
            if len(timeline) < cap:
                entry = _issue_node_to_entry(edge.node, base_url=source_url, collector=collector)
                if entry is not None:
                    timeline.append(entry)
                    total_count += 1
            elif _is_supported_issue_node(edge.node):
                total_count += 1
    else:
        cap = 0

    meta_items = (f"{owner}/{repo}", f"{total_count} 条动态") if include_timeline else (f"{owner}/{repo}",)
    view = GitHubCardView(
        og_key="og",
        section_title=f"Issue #{number}",
        state_label=state_label,
        state_tone=state_tone,
        meta_items=meta_items,
        labels=tuple(labels[:6]),
        timeline=tuple(timeline),
    )
    return GitHubCardPayload(
        title=issue.title or _extract_meta_title(soup, f"Issue #{number}"),
        source_url=source_url,
        official_og_url=official_og,
        page_og_url=page_og,
        view=view,
        assets=collector.assets(),
        view_name="thread",
        fade_bottom=bool(cap > 0 and total_count > cap),
        author_name=owner,
        text_summary=_extract_meta_desc(soup),
    )


def _extract_commit_title(body: Tag, sha: str) -> str:
    # 读可见 DOM 容器避免 a[title] 把嵌套短 SHA 展开成 40 位哈希。
    title_container = body.select_one(".pr-1.flex-auto.min-width-0")
    if isinstance(title_container, Tag):
        txt = " ".join(title_container.get_text(" ", strip=True).split())
        if txt:
            return txt
    title_link = body.select_one("a.markdown-title")
    if isinstance(title_link, Tag):
        txt = _clean_inline_text(title_link)
        if txt:
            return txt
    raw = _clean_inline_text(body)
    if sha and raw.endswith(sha):
        raw = raw[: -len(sha)].strip()
    return raw


def _parse_classic_timeline_event(item: Tag, collector: _AssetCollector | None) -> GitHubTimelineEvent | None:
    body = item.select_one(".TimelineItem-body")
    if not isinstance(body, Tag):
        return None
    author_el = body.select_one(".author")
    time_el = body.select_one("relative-time")
    timestamp = _format_iso_date(_attr_str(time_el, "datetime")) if isinstance(time_el, Tag) else ""

    raw_text = " ".join(body.get_text(" ", strip=True).split())
    if not raw_text:
        return None

    def register_avatar() -> str:
        if collector is None:
            return ""
        avatar_el = item.select_one("img.avatar, img.avatar-user")
        avatar_raw = _attr_str(avatar_el, "src") if isinstance(avatar_el, Tag) else ""
        return collector.register_avatar(avatar_raw)

    actor = author_el.get_text(strip=True) if isinstance(author_el, Tag) else ""
    if "approved these changes" in raw_text:
        return GitHubTimelineEvent(
            actor_name=actor,
            avatar_key=register_avatar(),
            action_text="approved these changes",
            timestamp=timestamp,
            tone="approved",
        )
    if "requested changes" in raw_text:
        return GitHubTimelineEvent(
            actor_name=actor,
            avatar_key=register_avatar(),
            action_text="requested changes",
            timestamp=timestamp,
            tone="changes",
        )
    if re.search(r"\breviewed\b", raw_text) and "View reviewed changes" in raw_text:
        return GitHubTimelineEvent(
            actor_name=actor,
            avatar_key=register_avatar(),
            action_text="reviewed",
            timestamp=timestamp,
            tone="neutral",
        )

    sha = ""
    for link in reversed(body.select("a[href*='/commit/'], a[href*='/commits/']")):
        candidate = link.get_text(strip=True)
        if SHA_RE.match(candidate):
            sha = candidate[:7]
            break

    if "merged commit" in raw_text:
        branch_els = body.select(".commit-ref, code.css-truncate-target")
        target = " : ".join(b.get_text(strip=True) for b in branch_els[:2]) if branch_els else ""
        action = (
            f"merged commit {sha} into {target}"
            if (sha and target)
            else (f"merged commit {sha}" if sha else "merged this pull request")
        )
        return GitHubTimelineEvent(
            actor_name=actor,
            avatar_key=register_avatar(),
            action_text=action,
            timestamp=timestamp,
            tone="merged",
        )

    if "added a commit that referenced" in raw_text:
        return GitHubTimelineEvent(
            actor_name=actor,
            avatar_key=register_avatar(),
            action_text="added a commit that referenced this pull request",
            timestamp=timestamp,
            tone="commit",
            detail=_trim_text(_extract_commit_title(body, sha), 90),
            ref_code=sha,
        )

    if "marked this pull request as" in raw_text:
        if "draft" in raw_text:
            action = "marked this pull request as draft"
        elif "ready for review" in raw_text:
            action = "marked this pull request as ready for review"
        else:
            action = "updated review status"
        return GitHubTimelineEvent(
            actor_name=actor,
            avatar_key=register_avatar(),
            action_text=action,
            timestamp=timestamp,
            tone="open" if "ready" in action else "neutral",
        )

    if sha:
        return GitHubTimelineEvent(
            actor_name="",
            avatar_key=register_avatar(),
            action_text="committed",
            timestamp=timestamp,
            tone="commit",
            detail=_trim_text(_extract_commit_title(body, sha), 90),
            ref_code=sha,
        )
    return None


def _extract_pr_labels(soup: BeautifulSoup) -> tuple[GitHubLabelTag, ...]:
    labels: list[GitHubLabelTag] = []
    seen: set[str] = set()
    for el in soup.select(".js-issue-labels a.IssueLabel, [data-testid='issue-labels'] a, a.IssueLabel"):
        name = el.get_text(strip=True)
        if not name or name in seen:
            continue
        seen.add(name)
        match = COLOR_LABEL_RE.search(_attr_str(el, "style"))
        if match is not None:
            bg_hex = f"#{int(match.group(1)):02x}{int(match.group(2)):02x}{int(match.group(3)):02x}"
        else:
            bg_hex = "#ddf4ff"
        labels.append(GitHubLabelTag(name=name, bg_hex=bg_hex, fg_hex=_contrast_fg(bg_hex)))
    return tuple(labels[:6])


def _extract_pr_reactions(container: Tag) -> tuple[GitHubReactionBadge, ...]:
    badges: list[GitHubReactionBadge] = []
    for btn in container.select(".social-reaction-summary-item"):
        emoji_el = btn.select_one("g-emoji")
        count_el = btn.select_one(".social-reaction-summary-item-count")
        emoji = emoji_el.get_text(strip=True) if isinstance(emoji_el, Tag) else ""
        cnt_text = count_el.get_text(strip=True) if isinstance(count_el, Tag) else ""
        if emoji and cnt_text.isdigit() and int(cnt_text) > 0:
            badges.append(GitHubReactionBadge(emoji=emoji, count=int(cnt_text)))
    return tuple(badges)


def parse_thread_html(
    html: str,
    *,
    owner: str,
    repo: str,
    number: int,
    kind: str,
    source_url: str,
    include_timeline: bool = True,
    max_timeline_items: int = 10,
) -> GitHubCardPayload:
    """解析 Issue 或 Pull Request 页面（自动兼容 React JSON 与经典 DOM）。"""
    soup = BeautifulSoup(html, "lxml")
    subpath_kind = "pull" if kind == "pull" else "issues"
    official_og, page_og = _extract_og_urls(soup, f"{owner}/{repo}/{subpath_kind}/{number}")

    react_payload = _try_parse_react_issue(
        soup,
        owner=owner,
        repo=repo,
        number=number,
        source_url=source_url,
        official_og=official_og,
        page_og=page_og,
        include_timeline=include_timeline,
        max_timeline_items=max_timeline_items,
    )
    if react_payload is not None:
        return react_payload

    state_el = soup.select_one("[class*='StateLabel'], .State")
    state_label = state_el.get_text(" ", strip=True) if isinstance(state_el, Tag) else ""
    lowered = state_label.lower()
    state_tone = lowered if lowered in ("open", "merged", "closed") else "open"

    branch_els = soup.select("[class*='BranchName']")
    branch_base = branch_els[0].get_text(strip=True) if len(branch_els) >= 1 else ""
    branch_head = branch_els[1].get_text(strip=True) if len(branch_els) >= 2 else ""

    collector = _AssetCollector()
    timeline: list[GitHubTimelineItem] = []
    total_count = 0
    if include_timeline:
        first_comment = True
        cap = max(1, max_timeline_items)
        for item in soup.select(".TimelineItem"):
            comment_box = item.select_one(".timeline-comment")
            if isinstance(comment_box, Tag):
                total_count += 1
                if len(timeline) >= cap:
                    first_comment = False
                    continue
                author_el = comment_box.select_one(".author")
                time_el = comment_box.select_one("relative-time")
                body_el = comment_box.select_one(".comment-body")
                avatar_el = item.select_one("img.avatar, img.avatar-user")
                avatar_raw = _attr_str(avatar_el, "src") if isinstance(avatar_el, Tag) else ""
                avatar_key = collector.register_avatar(avatar_raw)

                badges: list[str] = []
                for badge_el in comment_box.select(".timeline-comment-header .Label, .timeline-comment-label"):
                    badge_text = badge_el.get_text(strip=True)
                    if badge_text and badge_text not in badges:
                        badges.append(badge_text)
                if first_comment and "Author" not in badges:
                    badges.insert(0, "Author")

                blocks: tuple[GitHubBlock, ...] = ()
                image_keys: tuple[str, ...] = ()
                truncated = False
                if isinstance(body_el, Tag):
                    blocks, truncated = _extract_markdown_blocks(
                        body_el,
                        max_chars=750 if first_comment else 560,
                        max_table_rows=6,
                        compact=True,
                    )
                    image_keys = _extract_comment_image_keys(body_el, source_url, collector)
                if first_comment and not blocks and not image_keys:
                    empty_note = "（未填写 PR 描述）" if kind == "pull" else "（未填写正文）"
                    blocks = (GitHubTextBlock(text=empty_note, style="paragraph"),)

                timeline.append(
                    GitHubTimelineComment(
                        author_name=author_el.get_text(strip=True) if isinstance(author_el, Tag) else "GitHub User",
                        avatar_key=avatar_key,
                        timestamp=_format_iso_date(_attr_str(time_el, "datetime")) if isinstance(time_el, Tag) else "",
                        blocks=blocks,
                        image_keys=image_keys,
                        role_badges=tuple(badges[:2]),
                        reactions=_extract_pr_reactions(comment_box),
                        is_author=first_comment,
                        truncated=truncated,
                    )
                )
                first_comment = False
                continue

            event_collector = collector if len(timeline) < cap else None
            event = _parse_classic_timeline_event(item, event_collector)
            if event is not None:
                total_count += 1
                if len(timeline) < cap:
                    timeline.append(event)
    else:
        cap = 0

    prefix = "Pull Request" if kind == "pull" else "Issue"
    meta_items = (f"{owner}/{repo}", f"{total_count} 条动态") if include_timeline else (f"{owner}/{repo}",)
    view = GitHubCardView(
        og_key="og",
        section_title=f"{prefix} #{number}",
        state_label=state_label,
        state_tone=state_tone,
        meta_items=meta_items,
        branch_base=branch_base,
        branch_head=branch_head,
        labels=_extract_pr_labels(soup),
        timeline=tuple(timeline),
    )
    return GitHubCardPayload(
        title=_extract_meta_title(soup, f"{prefix} #{number}"),
        source_url=source_url,
        official_og_url=official_og,
        page_og_url=page_og,
        view=view,
        assets=collector.assets(),
        view_name="thread",
        fade_bottom=bool(cap > 0 and total_count > cap),
        author_name=owner,
        text_summary=_extract_meta_desc(soup),
    )


def parse_release_html(
    html: str,
    *,
    owner: str,
    repo: str,
    tag_hint: str,
    source_url: str,
    max_chars: int = 1800,
) -> GitHubCardPayload:
    """解析 GitHub Release 页面为纯卡片模式（绝不下载发行包附件）。"""
    soup = BeautifulSoup(html, "lxml")

    tag_el = soup.select_one("a[href*='/releases/tag/'] span, .octicon-tag + span, h1")
    tag_name = tag_hint
    if not tag_name and isinstance(tag_el, Tag):
        tag_name = _clean_inline_text(tag_el)
    subpath = f"{owner}/{repo}/releases/tag/{tag_name}" if tag_name else f"{owner}/{repo}"
    official_og, page_og = _extract_og_urls(soup, subpath)

    state_label = "Release"
    state_tone = "release"
    for badge in soup.select(".Label, [data-view-component='true'].Label"):
        badge_txt = badge.get_text(strip=True).lower()
        if "pre-release" in badge_txt:
            state_label = "Pre-release"
            state_tone = "prerelease"
            break
        if badge_txt == "latest":
            state_label = "Latest"
            state_tone = "release"
            break

    blocks: list[GitHubBlock] = []
    truncated = False
    notes_el = soup.select_one("div.markdown-body")
    if isinstance(notes_el, Tag):
        parsed_blocks, truncated = _extract_markdown_blocks(
            notes_el,
            max_chars=max(400, max_chars),
            max_table_rows=8,
        )
        blocks.extend(parsed_blocks)

    asset_rows: list[tuple[str, str]] = []
    for row in soup.select("li.Box-row, [data-testid='release-asset']"):
        name_el = row.select_one("a span, a")
        if not isinstance(name_el, Tag):
            continue
        asset_name = _clean_inline_text(name_el)
        if not asset_name:
            continue
        size_el = row.select_one(".color-fg-muted, span.text-right")
        asset_size = _clean_inline_text(size_el) if isinstance(size_el, Tag) else ""
        if asset_size == asset_name:
            asset_size = ""
        asset_rows.append((asset_name, asset_size or "-"))

    if asset_rows:
        blocks.append(GitHubTextBlock(text=f"Assets（共 {len(asset_rows)} 个附件，仅展示清单）", style="heading3"))
        shown_rows = tuple(asset_rows[:10])
        blocks.append(
            GitHubTableBlock(
                headers=("文件名", "大小"),
                rows=shown_rows,
                truncated_rows=max(0, len(asset_rows) - len(shown_rows)),
            )
        )

    section_title = f"Release {tag_name}" if tag_name else "Release"
    view = GitHubCardView(
        og_key="og",
        section_title=section_title,
        state_label=state_label,
        state_tone=state_tone,
        meta_items=(f"{owner}/{repo}",),
        blocks=tuple(blocks),
    )
    return GitHubCardPayload(
        title=_extract_meta_title(soup, f"{owner}/{repo} {section_title}"),
        source_url=source_url,
        official_og_url=official_og,
        page_og_url=page_og,
        view=view,
        assets=(),
        view_name="release",
        fade_bottom=truncated,
        author_name=owner,
        text_summary=_extract_meta_desc(soup),
    )
