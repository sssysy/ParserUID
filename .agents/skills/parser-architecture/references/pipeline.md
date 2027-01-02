# 自动解析主链路、发送层与 AI 拦截

## 1. 消息入口与提取（`core/runtime.py` + `core/extract.py`）

- 唯一入口：`sv = SV("ParserUID 自动解析", pm=6, area="ALL")`，在 `ParserUID/core/runtime.py` 挂载 `@sv.on_message(block=False, prefix=False)`。
- **提取顺序（`core/extract.py`：`extract_match_source`）**：
  1. 优先用 `extract_first_url` 按顺序提取首个 HTTP(S) URL：消息 `raw_text` -> `text` 段 -> 分享卡片段（`json` / `xml` / `share` / `card` / `ark` / `light_app`，递归深度上限 8）-> 开启 `parse_replies` 时的引用消息 `reply` 段与 `ev.reply`。
  2. 没有提取到 HTTP(S) URL 时，回退返回转义后的正文文本（或允许时的引用正文），供非 HTTP 协议（如 `magnet:?`）或特定口令规则匹配。
- **单链接单解析器**：每条消息只处理首个明确命中的链接/源文本，交给首个命中的解析器后立即停止传播；解析失败不再尝试后续链接或其他解析器。

## 2. 访问控制、去重、防抖与后台任务（`core/runtime.py`：`ParserRuntime`）

1. **名单校验**：命中解析器后，调用 `matched.parser.config.allows_access(group_id=ev.group_id, user_id=ev.user_id)`；群聊看 `whitelist_enabled` / `whitelist` / `blacklist`，私聊看 `private_*` 对应名单。
2. **两级去重防抖**：
   - 消息级去重：键由 `core/extract.build_dedup_key()` 生成（`session_id + msg_id（缺失时内容哈希）+ normalized_source`），TTL 固定 600 秒，防止同一条消息重复触发。
   - 链接级防抖：键为 `session_id + normalized_source`，TTL 取全局配置 `debounce_seconds`（默认 300 秒，为 `0` 时关闭）。
3. **触发反馈**：
   - 若开启 `send_trigger_feedback`，立即发送格式化后的反馈文案。
   - 若开启 `onebot_emoji_reaction`，异步起后台任务调用 `delivery/onebot.react_to_trigger_message()` 贴表情（仅安装 `OneBotUID` 时生效）。
4. **后台任务编排与重载**：
   - 框架入站事件有 30 秒预算，入口绝不等待下载；通过 `asyncio.create_task` + `bot.bot._add_bg_task` 放入后台并立即返回。
   - **不设并发上限**，但统一加 `asyncio.timeout(task_timeout_seconds)` 总超时（默认 180 秒）。
   - 所有任务引用登记在 `self._tasks`，插件关闭（`@on_core_shutdown`）时统一 `cancel` 并等待回收；热重载统一经 `reload_runtime()` 在同一事件循环锁内串行关闭旧运行时并重建快照；单个任务结束在 `finally` 中调用 `media/cache.schedule_size_cleanup()`。
   - `ParseException` 与未预期异常均经 `core/exceptions.sanitize_error_text()` 脱敏后再提示用户。

## 3. 声明式投递管线（`ParserUID/delivery/{models,capabilities,pipeline,sender}.py`）

### 3.1 投递计划与能力画像

- 解析器通过 `BaseParser.parse_plan()` 产出无副作用的 `DeliveryPlan(stages, summary, proxy)`（旧式 `send_info()` + `result()` 由 `parse_plan()` 自动收集并翻译为等价 `DeliveryPlan`）。
- 每个 `DeliveryStage` 可声明阶段门控 `required_config_flag`（`"send_render_preview"` / `"send_parse_result"`），阶段之间严格串行执行，保持“先秒发预览卡、再惰性下载大媒体”的体验。
- `delivery/capabilities.resolve_capabilities()` 统一汇总当前会话与配置为 `AdapterCapabilities`（`supports_node`、`supports_onebot_ark`、`send_music_as_voice`、`send_render_preview`、`send_parse_result`、`send_qq_music_card`、`forward_threshold`、`max_file_size_bytes`、音视频时长上限、`skin_pack`、`reply_render_preview` 与 `always_forward_types`）。

### 3.2 投递项类型、合并策略与降级

- 支持四类声明式投递项：
  - `RenderCardItem`：消费 `PreviewCard | RawImageCard`，经 `render/runtime.render_preview()` 渲染后发送；若渲染异常或返回空字节，按 `fallback_text` 或自动派生的纯文本摘要降级发送，不阻断后续阶段。
  - `MediaOrTextItem`：包装有序惰性 `ContentItem`（`text` / `image` / `video` / `audio` / `file`），发送前校验文件大小与音视频时长上限；单项下载/超限失败记录为独立失败提示，不阻断后续项。
  - `NativeMusicCardItem`：仅当 `send_qq_music_card` 与 `supports_onebot_ark` 同时满足时，经 `delivery/music_card.sign_music_card()` 签名并由 `delivery/onebot.send_music_card()` 发送原生 JSON 卡片；成功则登记 `"music_card"` 标签，后续带 `skip_if_delivered=("music_card",)` 的歌词项自动跳过；失败静默继续。
  - `AlternativeGroup`：声明式回退链，按序尝试候选（默认 `stop_on_success=True` 首个成功即止），成功后登记 `group_id` 与 `group_id:tag`。
- **合并策略（`merge_policy`）与单段发送**：
  - 所有普通出站解析结果均遵守**单条消息仅容纳单个消息段（单一类型）**契约，不再把多种媒体/文本混打包进同一条普通消息；
  - `"never"` 强制逐条独立发送（如预览卡、原生音乐卡片；开启 `reply_render_preview` 且非合并转发时，首张预览卡引用原消息，后续依次引用上一张）；`"always"` 在 `capabilities.supports_node` 为 `True` 时强制走 `MessageSegment.node(...)`，否则逐条发送原消息段；`"auto"` 队列在满足「展开后最终消息条数达到 `forward_threshold`（默认 `3`，为 `0` 时关闭）」或「命中 `always_forward_types`（默认 `[]`）」且 `capabilities.supports_node` 为 `True` 时使用 `MessageSegment.node(segments)`（每条消息独立成节点），否则均逐条发送单个消息段。
  - GsCore 的 `Bot.send()` 不返回适配器成功回执，**严禁**靠空返回值探测是否支持 `node`。
  - `build_text_fallback()` 用于预览卡片渲染失败时的纯文字摘要回退（`DeliveryPlan.summary` 缺省时由 `derive_plan_summary()` 从首个预览卡派生）。
- **`delivery/sender.py` 兼容门面**：保留 `send_description`、`send_preview_card`、`send_parse_result`、`send_result_for_event` 与 `build_text_fallback` 签名，底层统一委托 `delivery/pipeline.execute_delivery_plan()`。

## 4. AI 拦截与工具编排

- **纯解析消息拦截 AI（`ParserUID/integrations/ai_hook.py`）**：
  - Core 开启 AI 时按需注册 `AgentHookPoint.BEFORE_AI_CHAT` 钩子（优先级 `400`），关闭 AI 时不导入 `ai_core`。
  - 仅当当前 AI 批次中所有消息都通过 SV 权限检查且满足 `core/extract.is_pure_parser_message()`（无 `@`、无自带非卡片媒体、剥除链接/触发词后无剩余聊天正文）时，返回 `ctx.abort("handled_by_parser")` 跳过 AI 回复；若用户附带提问或文字评论，则正常放行给 AI。
- **AI 工具注册（`integrations/ai_runtime.py` + `integrations/ai_registry.py` + `integrations/ai_models.py`）**：
  - `@on_core_start(priority=10)` 及 Web 控制台保存解析器设置后，调用 `refresh_ai_tools()` 扫描当前运行时快照中**已启用**解析器的 `build_ai_tools()`，统一注册到 GsCore AI Core 并异步重建词法/向量索引；停用或重载时同步摘除；`@on_core_shutdown` 时一并摘除拦截钩子并清理工具注册表。
