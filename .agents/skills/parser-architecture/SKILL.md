---
name: parser-architecture
description: >
  当用户要求维护、排查或重构 ParserUID 插件核心架构与公共模块时触发。
  适用于修改自动解析入口 core/runtime.py、链接提取 core/extract.py、注册快照 core/registry.py、
  全局配置 core/config.py、路径定义 core/paths.py、统一发送层 delivery/sender.py、
  缓存与媒体 media/、黑白名单命令 integrations/access_commands.py、Web 控制台 integrations/webconsole.py、
  帮助/状态/备份挂载、AI 拦截钩子 integrations/ai_hook.py 与工具注册，
  以及规划插件底层架构演进。不要用于新增单个平台解析器（用 parser-development），
  也不要用于编写皮肤包（用 parser-skin-development）。
---

# ParserUID 核心架构与公共模块

> 本 Skill 记录 ParserUID **当前真实落地**的核心架构与模块边界，按需查阅 `references/`。
> 通用代码红线、工作流纪律和导入约束统一遵循根目录 `AGENTS.md` 与 `gscore-plugin-development`。

## 快速导航

| 专题 | 文档 |
| --- | --- |
| 自动解析主链路、链接提取、去重防抖、后台任务、统一发送层与 AI 拦截 | [references/pipeline.md](references/pipeline.md) |
| 解析器注册快照、集中路径、全局/平台配置、黑白名单与 Web 控制台 API | [references/registry-and-config.md](references/registry-and-config.md) |
| 下载器、FFmpeg、PDF、缓存清理、帮助聚合、备份/状态与已确认决策 | [references/infra.md](references/infra.md) |

## 核心主链路总览

```text
MessageReceive
  └─ core/runtime.py (@sv.on_message, block=False, prefix=False)
       ├─ 1. core/extract.py 提取首个 URL（正文 -> 分享卡片 -> 允许时的引用）；无 URL 回退文本
       ├─ 2. core/registry.py RegistrySnapshot.match() 关键词预筛 + 正则命中首个解析器
       ├─ 3. 名单放行（群聊/私聊黑白名单）+ 消息去重 + 会话级链接防抖
       ├─ 4. 若为纯解析消息，登记 AI 拦截键（integrations/ai_hook.py BEFORE_AI_CHAT 钩子跳过 AI 回复）
       ├─ 5. 创建受管后台任务（不设并发上限，受总超时与关闭回收保护）
       └─ 6. 平台解析器：
            ├─ parse_plan() 产出声明式 DeliveryPlan（无副作用，媒体保持惰性）
            └─ delivery/pipeline.py 结合 AdapterCapabilities 分阶段执行：
                 ├─ Stage "preview" -> render/runtime.render_preview()（5级模板路由 / RawImageCard）
                 └─ Stage "content" -> 有序媒体 / NativeMusicCardItem / AlternativeGroup / 合并转发与摘要降级
```

## 关键架构红线

- **入口唯一**：`ParserUID/__init__.py` 声明 `Plugins(name="ParserUID", force_prefix=["psr"], allow_empty_prefix=False)` 并显式装配 `help`、`core.runtime`、`media.cache`、`integrations.{backup,status,ai_runtime,webconsole,access_commands}`（**不启用** `__nest__.py` 全自动遍历导入，避免绕过注册表提前加载未启用解析器与皮肤代码）；自动解析只有 `core/runtime.py` 中一个 `@sv.on_message(block=False, prefix=False)` 入口，显式管理命令走 `psr` 前缀触发器。
- **路径唯一收口**：核心与挂载模块的插件目录及 `data/ParserUID/` 运行期路径统一从 `core/paths.py` 导入，不在各模块分散调用 `get_res_path("ParserUID")` 或拼接相对路径。
- **清单扫描唯一入口**：内置与第三方解析器目录/manifest 扫描统一经 `core/registry.py` 公开接口（`iter_parser_dirs`、`scan_parser_manifests`、`scan_parser_manifest_entries`），不得重复扫目录或调用私有加载函数。
- **解析器与发送层隔离**：解析器推荐通过 `BaseParser.build_card()` + `BaseParser.plan()` / `card_only()` 返回声明式 `DeliveryPlan`（保留旧 `send_info()` + `result()` 兼容层），不得直接构造 `MessageSegment` 或在自动解析中调用 `bot.send()`；`delivery/pipeline.py` 结合 `AdapterCapabilities` 统一负责“怎么发”，不解析站点或硬编码平台分支。
- **渲染唯一入口**：卡片渲染统一经 `render/runtime.py`；皮肤与自定义模板不得直接访问网络、越界读文件或直接发消息。
- **不硬编码平台清单**：`parsers/__init__.py`、`core/runtime.py`、`core/config.py` 不得写入平台列表或平台分支；内置与第三方解析器统一由 `core/registry.py` 动态扫描。
- **不篡改其他事件**：未命中时立即返回；不通过 `block=True` 抢断普通聊天；屏蔽纯解析消息进入 AI 必须走 `integrations/ai_hook.py` 的 `BEFORE_AI_CHAT` 钩子，不得私自改写 `ev`。

## 投递与渲染核心契约

- **声明式投递计划**：`delivery/models.py` 定义 `DeliveryPlan` / `DeliveryStage` / `RenderCardItem` / `MediaOrTextItem` / `NativeMusicCardItem` / `AlternativeGroup`，`delivery/capabilities.py` 收口 `AdapterCapabilities`，`delivery/pipeline.py` 按阶段执行渲染、能力协商、回退链、合并转发与自动派生 `ResultSummary` 降级；`delivery/sender.py` 仅保留对外兼容门面。
- **单包自包含随包模板**：异构平台解析器可在包内提供 `templates/`（支持 `manifest.json`、多视图 `.html`、`profiles` 与可选 `context.py`），由 `core/registry.py` 校验并注入 `templates_dir`；渲染层统一按 **5 级模板路由** 调度（皮肤 `<platform>:<view>` > 皮肤 `<platform>` > 解析器 `templates/` > 皮肤卡型 > 皮肤 `default`）。
