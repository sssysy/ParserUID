---
name: parser-architecture
description: >
  当用户要求维护、排查或重构 ParserUID 插件核心架构与公共模块时触发。
  适用于修改自动解析入口 parser.py、发送层 sender.py、注册快照 utils/registry.py、
  全局配置 config.py、黑白名单命令 access_commands.py、Web 控制台 webconsole.py、
  缓存清理 cache.py、下载器与 FFmpeg、帮助/状态/备份挂载、AI 拦截钩子与工具注册，
  以及规划插件底层架构演进。不要用于新增单个平台解析器（用 parser-development），
  也不要用于编写皮肤包（用 parser-skin-development）。
---

# ParserUID 核心架构与公共模块

> 本 Skill 记录 ParserUID **当前真实落地**的核心架构与模块边界，按需查阅 `references/`。
> 通用代码红线、工作流纪律和导入约束统一遵循根目录 `AGENTS.md` 与 `gscore-plugin-development`。

## 快速导航

| 专题 | 文档 |
| --- | --- |
| 自动解析主链路、去重防抖、后台任务、统一发送层与 AI 拦截 | [references/pipeline.md](references/pipeline.md) |
| 解析器注册快照、全局/平台配置、黑白名单与 Web 控制台 API | [references/registry-and-config.md](references/registry-and-config.md) |
| 下载器、FFmpeg、缓存清理、帮助聚合、备份/状态与已确认决策 | [references/infra.md](references/infra.md) |

## 核心主链路总览

```text
MessageReceive
  └─ parser.py (@sv.on_message, block=False, prefix=False)
       ├─ 1. 提取首个 URL（正文 -> 分享卡片 -> 允许时的引用）；无 URL 回退文本
       ├─ 2. utils/registry.py RegistrySnapshot.match() 关键词预筛 + 正则命中首个解析器
       ├─ 3. 名单放行（群聊/私聊黑白名单）+ 消息去重 + 会话级链接防抖
       ├─ 4. 若为纯解析消息，登记 AI 拦截键（BEFORE_AI_CHAT 钩子跳过 AI 回复）
       ├─ 5. 创建受管后台任务（不设并发上限，受总超时与关闭回收保护）
       └─ 6. 平台解析器：
            ├─ send_info() -> sender.send_description() -> render/runtime.render_preview()
            └─ result([...]) -> sender.send_parse_result()（按原顺序、达阈值合并转发）
```

## 关键架构红线

- **入口唯一**：`ParserUID/__init__.py` 声明 `Plugins(name="ParserUID", force_prefix=["psr"], allow_empty_prefix=False)`；自动解析只有 `parser.py` 中一个 `@sv.on_message(block=False, prefix=False)` 入口，显式管理命令走 `psr` 前缀触发器。
- **解析器与发送层隔离**：解析器只能通过 `BaseParser.send_info()` 和 `BaseParser.result()` 输出，不得直接构造 `MessageSegment` 或在自动解析中调用 `bot.send()`；`sender.py` 只负责“怎么发”，不解析站点或读取平台私有响应字典。
- **渲染唯一入口**：卡片渲染统一经 `render/runtime.py`；皮肤与自定义模板不得直接访问网络、越界读文件或直接发消息。
- **不硬编码平台清单**：`parsers/__init__.py`、`parser.py`、`config.py` 不得写入平台列表或平台分支；内置与第三方解析器统一由 `utils/registry.py` 动态扫描。
- **不篡改其他事件**：未命中时立即返回；不通过 `block=True` 抢断普通聊天；屏蔽纯解析消息进入 AI 必须走 `BEFORE_AI_CHAT` 钩子，不得私自改写 `ev`。

## 当前已知的架构演进痛点（重构参考）

以下现象存在于当前代码中，若规划架构升级可重点解耦：

1. **目录与扫描重复**：`extra_info.py`、`access_commands.py`、`webconsole.py`、`help/__init__.py` 四处各自扫描解析器目录并直接调用 `utils/registry.py` 的内部函数 `_load_manifest_from_dir`。
2. **模型交叉引用**：`utils/models.py` 依赖 `sender.py` 与 `render/models.py`，同时 `parser.py` 另写了一套 `Protocol` 避免循环导入。
3. **异构平台穿透公共层**：QQ 音乐卡片与 `LyricContent` 跳过逻辑硬编码在 `sender.py`；GitHub 通过 `PreviewCard.custom_template`（`CustomTemplatePayload`）绕过通用皮肤模板。
