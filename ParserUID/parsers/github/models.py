"""GitHub 解析器强类型数据模型与包内专属卡片视图模型。"""

from __future__ import annotations

from typing import Literal
from dataclasses import dataclass

import msgspec

from ...render.models import CardAsset

GitHubTextStyle = Literal[
    "paragraph",
    "heading1",
    "heading2",
    "heading3",
    "quote",
    "alert",
    "code",
    "list_item",
    "divider",
]
GitHubTimelineTone = Literal[
    "neutral",
    "commit",
    "merged",
    "closed",
    "open",
    "approved",
    "changes",
]


class GitHubActor(msgspec.Struct, kw_only=True):
    """GitHub 用户或组织简略信息。"""

    login: str = ""
    avatarUrl: str = ""
    name: str | None = None


class GitHubLabelNode(msgspec.Struct, kw_only=True):
    """Issue 标签节点。"""

    name: str = ""
    color: str = "ddf4ff"


class GitHubLabelEdge(msgspec.Struct, kw_only=True):
    node: GitHubLabelNode | None = None


class GitHubLabelConnection(msgspec.Struct, kw_only=True):
    edges: list[GitHubLabelEdge] = []


class GitHubReactorConnection(msgspec.Struct, kw_only=True):
    totalCount: int = 0


class GitHubReactionGroup(msgspec.Struct, kw_only=True):
    content: str = ""
    reactors: GitHubReactorConnection = msgspec.field(default_factory=GitHubReactorConnection)


class GitHubRepoRef(msgspec.Struct, kw_only=True):
    name: str = ""


class GitHubCommitRef(msgspec.Struct, kw_only=True):
    message: str = ""
    abbreviatedOid: str = ""
    repository: GitHubRepoRef | None = None


class GitHubIssueSource(msgspec.Struct, kw_only=True):
    title: str = ""
    number: int | None = None


class GitHubTimelineNode(msgspec.Struct, kw_only=True):
    """Issue embeddedData 时间线节点，覆盖评论与状态事件。"""

    typename: str = msgspec.field(name="__typename", default="")
    createdAt: str = ""
    author: GitHubActor | None = None
    actor: GitHubActor | None = None
    body: str = ""
    bodyHTML: str = ""
    authorAssociation: str = ""
    reactionGroups: list[GitHubReactionGroup] = []
    commit: GitHubCommitRef | None = None
    source: GitHubIssueSource | None = None
    stateReason: str | None = None


class GitHubTimelineEdge(msgspec.Struct, kw_only=True):
    node: GitHubTimelineNode | None = None


class GitHubTimelineConnection(msgspec.Struct, kw_only=True):
    edges: list[GitHubTimelineEdge] = []


class GitHubIssuePayload(msgspec.Struct, kw_only=True):
    """React Issue 页面内嵌的 Issue 详情。"""

    title: str = ""
    state: str = "OPEN"
    stateReason: str | None = None
    createdAt: str = ""
    body: str = ""
    bodyHTML: str = ""
    authorAssociation: str = ""
    author: GitHubActor | None = None
    labels: GitHubLabelConnection = msgspec.field(default_factory=GitHubLabelConnection)
    reactionGroups: list[GitHubReactionGroup] = []
    timelineItems: GitHubTimelineConnection = msgspec.field(default_factory=GitHubTimelineConnection)
    backTimelineItems: GitHubTimelineConnection = msgspec.field(default_factory=GitHubTimelineConnection)


class GitHubIssueRepository(msgspec.Struct, kw_only=True):
    issue: GitHubIssuePayload | None = None


class GitHubIssueViewerData(msgspec.Struct, kw_only=True):
    repository: GitHubIssueRepository = msgspec.field(default_factory=GitHubIssueRepository)


class GitHubIssueViewerRoute(msgspec.Struct, kw_only=True):
    data: GitHubIssueViewerData = msgspec.field(default_factory=GitHubIssueViewerData)


class GitHubEmbeddedPayload(msgspec.Struct, kw_only=True):
    issueViewerRoute: GitHubIssueViewerRoute | None = None


class GitHubEmbeddedEnvelope(msgspec.Struct, kw_only=True):
    payload: GitHubEmbeddedPayload = msgspec.field(default_factory=GitHubEmbeddedPayload)


@dataclass(frozen=True, slots=True)
class GitHubTextBlock:
    """GitHub Markdown 结构化文本块。"""

    text: str
    style: GitHubTextStyle = "paragraph"
    label: str = ""
    kind: Literal["text"] = "text"


@dataclass(frozen=True, slots=True)
class GitHubTableBlock:
    """GitHub Markdown 或 Release 附件表格块。"""

    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    truncated_rows: int = 0
    kind: Literal["table"] = "table"


GitHubBlock = GitHubTextBlock | GitHubTableBlock


@dataclass(frozen=True, slots=True)
class GitHubLabelTag:
    """Issue / PR 彩色标签。"""

    name: str
    bg_hex: str
    fg_hex: str


@dataclass(frozen=True, slots=True)
class GitHubReactionBadge:
    """表情回应统计。"""

    emoji: str
    count: int


@dataclass(frozen=True, slots=True)
class GitHubTimelineComment:
    """Issue / PR 首楼及评论框数据。"""

    author_name: str
    avatar_key: str
    timestamp: str
    blocks: tuple[GitHubBlock, ...] = ()
    image_keys: tuple[str, ...] = ()
    role_badges: tuple[str, ...] = ()
    reactions: tuple[GitHubReactionBadge, ...] = ()
    is_author: bool = False
    truncated: bool = False
    kind: Literal["comment"] = "comment"


@dataclass(frozen=True, slots=True)
class GitHubTimelineEvent:
    """Issue / PR 时间线状态事件节点。"""

    actor_name: str
    avatar_key: str
    action_text: str
    timestamp: str
    tone: GitHubTimelineTone = "neutral"
    detail: str = ""
    ref_code: str = ""
    kind: Literal["event"] = "event"


GitHubTimelineItem = GitHubTimelineComment | GitHubTimelineEvent


@dataclass(frozen=True, slots=True)
class GitHubCardView:
    """传给包内 card.html 的完整强类型模板数据。"""

    og_key: str
    section_title: str
    state_label: str = ""
    state_tone: str = ""
    meta_items: tuple[str, ...] = ()
    branch_base: str = ""
    branch_head: str = ""
    labels: tuple[GitHubLabelTag, ...] = ()
    blocks: tuple[GitHubBlock, ...] = ()
    timeline: tuple[GitHubTimelineItem, ...] = ()


@dataclass(frozen=True, slots=True)
class GitHubCardPayload:
    """解析后的 GitHub 页面完整载荷。"""

    title: str
    source_url: str
    official_og_url: str
    page_og_url: str | None
    view: GitHubCardView
    assets: tuple[CardAsset, ...]
    view_name: Literal["repo", "thread", "release"] = "repo"
    fade_bottom: bool = False
    author_name: str = ""
    text_summary: str = ""
