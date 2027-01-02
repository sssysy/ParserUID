---
name: parser-development
description: >
  当用户要求为 ParserUID 新增、重写、审查或调试平台解析器时触发。
  适用于创建解析器包、编写 @handle 链接匹配、实现平台 API 请求、
  构造 PreviewCard 与有序媒体结果、调整解析器 config.json、排查注册冲突、
  在解析器包 __init__.py 中注册命令、编写 help.json 与命令图标、
  通过 build_ai_tools() 声明 AI 工具，以及修改解析器相关测试。
---

# ParserUID 平台解析器开发

> 本 Skill 仅展开平台解析器包规范；通用代码红线、工作流与交付检查见根目录 `AGENTS.md`，插件核心引擎与配置体系见 `parser-architecture`。

## 快速导航

| 任务 | 文档 |
| --- | --- |
| 新增/重写解析器包、`BaseParser`、`@handle`、包内命令、`help.json`/`icon_path/`、`build_ai_tools()` | [references/parser-package.md](references/parser-package.md) |
| 修改 `config.json`、用户配置字段与 Web 配置页约束 | [references/configuration.md](references/configuration.md) |
| 解析器专项交付检查清单 | [references/checklist.md](references/checklist.md) |

## 包目录结构

内置放 `ParserUID/parsers/<name>/`，第三方放 `data/ParserUID/addons/parsers/<name>/`，结构一致：

```text
<name>/
├── __init__.py       # 必须：导出 PARSER，可选注册平台专属 SV 命令（严禁建字面 init.py）
├── config.json       # 必须：默认值与专属字段声明（启用与代理开关由插件自动注入，勿自写）
├── parser.py         # 必须：BaseParser 子类与 @handle 入口
├── models.py         # 推荐：平台响应 msgspec.Struct / dataclass 模型
├── logo.png          # 可选：平台图标（由注册表注入 logo_path）
├── help.json         # 可选：平台命令帮助数据 {"data": [...]}
├── icon_path/        # 可选：帮助命令图标 *.png（严禁提供 通用.png）
├── texture2d/        # 可选：解析器或卡片使用的静态图片素材（指标图标优先 SVG）
├── templates/        # 可选：仅当通用卡片与语义块无法表达时使用的随包渲染体（含 manifest.json / 多视图 .html / 可选 context.py）
└── <module>.py       # 按需拆分的请求、认证、内容提取模块
```

**三名一致**：目录名、`config.json.name`、`PARSER.platform.name` 必须完全一致。新增平台时**不得**修改 `parsers/__init__.py`、`core/registry.py`、`core/runtime.py` 或全局 `core/config.py`。

## 核心契约与边界

**必须遵守**：
- 继承 `BaseParser` 并声明 `platform: ClassVar[Platform]`；`__init__` 调用 `super().__init__(...)`，导入期与构造期**禁止**发起网络请求或启动长任务。
- 仅通过 `@handle(keyword, pattern, *, kind="url")` 注册自动解析入口（`kind`: `"url"` 默认、`"redirect"` 短链跳转入口、`"text"` 纯文本/裸 ID）；关键词全局唯一，正则匹配明确 host/path，不用宽泛规则抢占其他平台。
- 短链重定向统一复用基类 `match_handler()`、`dispatch_urls()` 或 `parse_with_redirect(..., scan_chain=..., not_found_error=...)`，禁止手写遍历 `self._handlers` 或维护 `SHORT_LINK_KEYWORDS`。
- 网络与下载复用基类注入能力：常规 HTTP 用 `await self.get_client()`，TLS 指纹反爬用 `await self.get_curl_client()`，媒体下载用 `self.downloader`，音视频/实况合成用 `media/ffmpeg.py`，多图转 PDF 用 `media/pdf.py`，正文图文块构造用 `render/blocks.py`。
- 凭据分工：手动填写的 Cookie/Token 字段定义在 `config.json`（标记 `secret: true`），经 `self.config.get_str("cookie")` / `self.get_config_value("cookie")` 读取；扫码登录/OAuth 续期产出的结构化凭证文件以原子替换写到 `data/ParserUID/cookies/`。
- 推荐通过 `self.build_card(...)` 与 `self.plan(card=..., items=...)` / `self.card_only(card)` 返回声明式 `DeliveryPlan`（旧式 `send_info()` + `result()` 仍兼容）；媒体保持惰性加载，解析阶段不提前调用 `path()` 强制下载最终媒体。音乐类平台使用 `self.build_music_entries(audio, music_card=..., lyric=...)`。
- 轻中度异构平台（如磁力、游戏参数、百科）优先组合通用 `CardBlock`（`BadgeRowBlock`、`KeyValueBlock`、`CodeBlock`、`QuoteBlock`、`TableBlock`）直接复用皮肤；若仍需专属版式（如 GitHub），在解析器包内提供 `templates/`（支持 `manifest.json`、多视图 `.html`、`profiles` 与可选 `context.py`），并在 `build_card()` 中传入 `view`、`view_data`、`view_assets`、`render_profile`；不适合 HTML 排版的图片场景可直接返回 `RawImageCard`。
- 失败抛出 `ParseException` 或其子类，不返回占位媒体或伪造链接；外部 API 响应使用 `msgspec.Struct` 解码。
- 需要提供 AI 能力时覆写 `build_ai_tools()` 返回 `AiToolSpec` 序列，由插件按启用状态统一注册。
- 导入规范：插件本体强制相对导入，**内置与第三方解析器包均不强制**（同 `AGENTS.md §2.2`）。

**绝对禁止**：
- 在自动解析链路中直接构造 `MessageSegment`、调用 `bot.send()` 或导入 `delivery/sender.py` / `render/runtime.py` 发送（包内 `__init__.py` 注册的显式管理命令除外）。
- 直接调用 `@ai_tools` 或在导入期注册 AI 工具。
- 自建下载器、私有缓存目录，或把用户配置/凭据写回插件源码目录。
- 修改其他解析器的状态或全局配置。

## 验证

按改动范围离线验证（无真实站点、无真实账号），交付前在插件根目录执行：

```powershell
python -m ruff check ParserUID
python -m ruff format --check ParserUID
```

具体检查项见 [references/checklist.md](references/checklist.md)。
