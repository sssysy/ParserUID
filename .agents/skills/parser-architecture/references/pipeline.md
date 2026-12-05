# 自动解析主链路、发送层与 AI 拦截

## 1. 消息入口与提取（`ParserUID/parser.py`）

- 唯一入口：`sv = SV("ParserUID 自动解析", pm=6, area="ALL")`，挂载 `@sv.on_message(block=False, prefix=False)`。
- **提取顺序（`extract_match_source`）**：
  1. 优先用 `extract_first_url` 按顺序提取首个 HTTP(S) URL：消息 `raw_text` -> `text` 段 -> 分享卡片段（`json` / `xml` / `share` / `card` / `ark` / `light_app`，递归深度上限 8）-> 开启 `parse_replies` 时的引用消息 `reply` 段与 `ev.reply`。
  2. 没有提取到 HTTP(S) URL 时，回退返回转义后的正文文本（或允许时的引用正文），供非 HTTP 协议（如 `magnet:?`）或特定口令规则匹配。
- **单链接单解析器**：每条消息只处理首个明确命中的链接/源文本，交给首个命中的解析器后立即停止传播；解析失败不再尝试后续链接或其他解析器。

## 2. 访问控制、去重、防抖与后台任务（`ParserRuntime`）

1. **名单校验**：命中解析器后，调用 `matched.parser.config.allows_access(group_id=ev.group_id, user_id=ev.user_id)`；群聊看 `whitelist_enabled` / `whitelist` / `blacklist`，私聊看 `private_*` 对应名单。
2. **两级去重防抖**：
   - 消息级去重：键为 `session_id + msg_id（缺失时内容哈希）+ normalized_source`，TTL 固定 600 秒，防止同一条消息重复触发。
   - 链接级防抖：键为 `session_id + normalized_source`，TTL 取全局配置 `debounce_seconds`（默认 300 秒，为 `0` 时关闭）。
3. **触发反馈**：
   - 若开启 `send_trigger_feedback`，立即发送格式化后的反馈文案。
   - 若开启 `onebot_emoji_reaction`，异步起后台任务调用 `utils/onebot.react_to_trigger_message()` 贴表情（仅安装 `OneBotUID` 时生效）。
4. **后台任务编排**：
   - 框架入站事件有 30 秒预算，入口绝不等待下载；通过 `asyncio.create_task` + `bot.bot._add_bg_task` 放入后台并立即返回。
   - **不设并发上限**，但统一加 `asyncio.timeout(task_timeout_seconds)` 总超时（默认 180 秒）。
   - 所有任务引用登记在 `self._tasks`，插件关闭（`@on_core_shutdown`）时统一 `cancel` 并等待回收；单个任务结束在 `finally` 中调用 `schedule_size_cleanup()`。
   - `ParseException` 与未预期异常均经 `sanitize_error_text` 脱敏后再提示用户。

## 3. 统一发送层（`ParserUID/sender.py`）

### 3.1 预览卡片发送（`send_description`）

- 接受 `PreviewCard`，通过 `ContextVar`（`send_proxy_context()`）透传当前解析器的代理设置，调用 `render/runtime.render_preview()` 生成图片字节后发送。
- 受全局配置 `send_render_preview` 独立开关控制（在 `BaseParser.send_info()` 入口检查）。

### 3.2 有序结果发送（`send_parse_result`）

- 受全局配置 `send_parse_result` 独立开关控制（在 `BaseParser.result()` 入口检查）。
- **严格保序**：按解析器返回的 `ContentItem` 顺序构造消息段，不按媒体类型重排。
- 支持内容类型：`text`、`image`、`video`、`audio`、`file`（`LivePhotoContent` / `DynamicContent` 的 `kind()` 为 `video`）。
- **资源限额**：发送前检查 `max_file_size_mb`（默认 100 MB）、`max_video_duration_minutes`（默认 30 分钟）、`max_audio_duration_minutes`（默认 20 分钟）；单项下载或校验失败转成可读失败提示单独发出，不阻断后续内容。
- **合并转发与回退**：
  - 内容条数 `>= node_threshold`（默认 `3`，为 `0` 时关闭合并）时尝试 `MessageSegment.node(segments)` 合并转发；单批不设上限，不按条数拆分多个 `node`。
  - GsCore 的 `Bot.send()` 不返回适配器成功回执，**严禁**靠空返回值探测是否支持 `node`。
  - 仅当目标适配器/会话明确不支持 `node` 时，回退发送 `build_text_fallback()` 纯文字摘要（标题、作者、正文、来源链接与内容数量），不重新发送媒体、也不生成图文回退卡片。
- **音频与 QQ 音乐卡片现状特判**：
  - `send_music_as_voice` 开启时音频按语音发送，否则按文件发送。
  - `send_qq_music_card` 开启且 `OneBotUID` 可用且 `AudioContent.music_card` 存在时，经 `utils/music_card.sign_music_card()` 签名并由 `utils/onebot.send_music_card()` 发送原生 JSON 卡片；卡片发出后，队列中紧随的 `LyricContent` 会被跳过。

## 4. AI 拦截与工具编排

- **纯解析消息拦截 AI（`parser.py`）**：
  - Core 开启 AI 时按需注册 `AgentHookPoint.BEFORE_AI_CHAT` 钩子（优先级 `400`），关闭 AI 时不导入 `ai_core`。
  - 仅当当前 AI 批次中所有消息都通过 SV 权限检查且满足 `is_pure_parser_message()`（无 `@`、无自带非卡片媒体、剥除链接/触发词后无剩余聊天正文）时，返回 `ctx.abort("handled_by_parser")` 跳过 AI 回复；若用户附带提问或文字评论，则正常放行给 AI。
- **AI 工具注册（`ai_runtime.py` + `utils/ai_registry.py`）**：
  - `@on_core_start(priority=10)` 及 Web 控制台保存解析器设置后，调用 `refresh_ai_tools()` 扫描当前运行时快照中**已启用**解析器的 `build_ai_tools()`，统一注册到 GsCore AI Core 并异步重建词法/向量索引；停用或重载时同步摘除。
