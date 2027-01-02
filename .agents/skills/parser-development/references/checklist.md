# 平台解析器专项检查清单

> 通用代码红线、导入规范、异步约束、日志脱敏与修 Bug 纪律见根目录 `AGENTS.md`，此处只列解析器专属验收项。

## 包结构与注册

- [ ] 内置解析器位于 `ParserUID/parsers/<name>/`，第三方位于 `data/ParserUID/addons/parsers/<name>/`；目录名、`config.json.name`、`PARSER.platform.name` 三者一致。
- [ ] `__init__.py` 导出 `PARSER`（未新建字面 `init.py`），导入期与 `__init__` 不发起网络请求或启动长任务。
- [ ] 未通过修改 `parsers/__init__.py`、`core/registry.py`、`core/runtime.py` 或全局 `core/config.py` 接入平台。
- [ ] `@handle(keyword, pattern, *, kind=...)` 的关键词全局唯一，短链规则标 `kind="redirect"`、纯文本/裸 ID 规则标 `kind="text"`，正则匹配明确 host/path，不抢占其他平台。
- [ ] 短链重定向复用基类 `match_handler()` / `dispatch_urls()` / `parse_with_redirect()`，未手写遍历 `self._handlers` 或维护 `SHORT_LINK_KEYWORDS`；包内工具与解析器共享同一份正则常量。
- [ ] `config.json` 合法、不自写 `default_enabled` / `enabled` / `fields.use_proxy`（由插件自动注入），敏感字段标记 `secret: true`。

## 解析、卡片与媒体

- [ ] 通过 `self.build_card()` + `self.plan()` / `self.card_only()` 返回声明式 `DeliveryPlan`（音乐类使用 `self.build_music_entries()`）；轻异构平台优先组合通用 `CardBlock`（`BadgeRowBlock` / `KeyValueBlock` / `CodeBlock` / `QuoteBlock` / `TableBlock`），专属版式放随包 `templates/`（支持 `manifest.json`、多视图 `.html` 与可选 `context.py`），直出图片使用 `RawImageCard`。
- [ ] 预览卡片发出前不触发最终媒体下载；惰性内容项不提前调用 `path()`。
- [ ] 自动解析链路未直接构造 `MessageSegment`、未调用 `bot.send()`、未绕过 `self.downloader` 自建下载器或私有缓存。
- [ ] 外部 API 响应使用 `msgspec.Struct` 或 dataclass 建模；失败抛出 `ParseException` 或其子类，不返回占位媒体。

## 包内命令、帮助与 AI 工具（按需）

- [ ] 平台命令注册在包内 `__init__.py` 的 `SV` 上，显式声明 `pm`、`area`、`block`（登录/凭据类默认 `pm=0`）；优先复用 `active_instance()`，临时实例在 `finally` 中 `close()`。
- [ ] 扫码/Token 凭证原子写入 `data/ParserUID/cookies/`，配置值写入 `data/ParserUID/parser_config/<name>.json`。
- [ ] `help.json` 格式为 `{"data": [...]}`，管理命令标 `need_admin: true`；`icon_path/` 仅放命令同名 PNG 且**严禁提供 `通用.png`**；其他静态素材放 `texture2d/`。
- [ ] AI 工具通过 `build_ai_tools()` 返回 `AiToolSpec`（未直接调用 `@ai_tools`），工具名唯一、只返回纯文本、`visible_when` 廉价且无 `deps` 返回 `True`。

## 验证与交付

- [ ] 离线测试（模拟会话/响应，不依赖真实账号与站点）覆盖注册、匹配、模型转换、配置默认值与错误脱敏。
- [ ] 修改 `config.json` / `help.json` 后已校验 JSON 合法性。
- [ ] 交付命令全绿：
  ```powershell
  python -m ruff check ParserUID
  python -m ruff format --check ParserUID
  ```
