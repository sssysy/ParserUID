# 解析器注册快照、配置体系与 Web 控制台

## 1. 解析器发现与只读快照（`ParserUID/utils/registry.py`）

启动与热重载时执行 `load_registry()`：

1. 按顺序扫描内置目录 `ParserUID/parsers/` 与第三方目录 `data/ParserUID/addons/parsers/` 的直接子目录（忽略 `_`、`.` 开头）。
2. 只接受同时包含 `config.json` 与 `__init__.py` 的子目录；**不把第三方目录加入全局 `sys.path`**，使用受控模块命名空间 `parseruid_thirdparty.<name>` 加载。
3. **三名一致校验**：目录名、`config.json.name`、`PARSER.platform.name` 必须完全一致；第三方解析器与内置同名时拒绝加载。
4. **关键词唯一性校验**：收集 `PARSER.get_registered_specs()` 的 `(keyword, pattern)`，跨所有内置与第三方解析器检查关键词唯一；重复时拒绝冲突方并记录两个平台名。
5. **只实例化已启用解析器**：读取/初始化 `data/ParserUID/parser_config/<name>.json`，仅对 `enabled=True` 的解析器实例化并注入校验后的 `logo.png` 路径；注册失败只跳过该平台，不阻塞插件启动。
6. 生成只读 `RegistrySnapshot`，匹配规则按关键词长度降序排列以优先命中更具体规则。

## 2. 两层配置体系

### 2.1 插件全局配置（`ParserUID/config.py` -> `data/ParserUID/config.json`）

通过 GsCore `StringConfig` 管理，当前分组如下：

- **解析设置**：`parse_replies`、`onebot_emoji_reaction`、`onebot_emoji_reaction_ids`、`send_trigger_feedback`、`trigger_feedback_text`、`task_timeout_seconds`、`max_file_size_mb`、`max_video_duration_minutes`、`max_audio_duration_minutes`、`debounce_seconds`、`proxy_url`。
- **发送设置**：`send_render_preview`、`compress_large_render`、`send_parse_result`、`send_music_as_voice`、`send_qq_music_card`、`node_threshold`、`render_font_families`。
- **缓存设置**：`cache_cleanup_strategies`（`按大小` / `按时间`）、`cache_retention_hours`、`cache_cleanup_max_size_mb`。

固定不进入普通全局配置的项：
- 插件总开关由 GsCore 自身插件开关控制；
- 解析任务不设并发上限；
- 卡片正文图片上限固定由 `MAX_CARD_IMAGE_BLOCKS = 9` 控制；
- 当前皮肤包选择持久化在 `data/ParserUID/render_settings.json`，只由 Web 控制台管理。

### 2.2 单解析器配置与黑白名单（`ParserUID/parsers/config.py`）

- **源码模板**：各解析器包内 `config.json`（`ParserManifest`），`schema_version` 固定 `1`，`default_enabled` 强制 `false`，支持字段类型 `bool` / `int` / `float` / `string` / `text` / `select` / `list`。
- **用户数据**：`data/ParserUID/parser_config/<name>.json`（`ParserItemConfig`），存储 `enabled`、`values` 以及该解析器独立的群聊/私聊名单：
  - `whitelist_enabled`、`whitelist`、`blacklist`
  - `private_whitelist_enabled`、`private_whitelist`、`private_blacklist`
- **读取方式**：推荐在解析器内用强类型方法 `self.config.get_str/get_bool/get_int/get_float/get_list` 或 `self.get_config_value(key, default)`；访问代理统一读 `self.proxy`（当字段 `use_proxy` 为 `True` 时返回全局 `proxy_url()`）。
- **名单管理命令（`ParserUID/access_commands.py`）**：提供群聊/私聊的解析器黑白名单增删命令，修改持久化后重建运行时快照。

## 3. Web 控制台页面与 API（`ParserUID/webconsole.py` + `ParserUID/web/`）

基于 GsCore `register_plugin_page()` 与 `PluginAPI()`（同 `gscore-plugin-development §22`），页面静态目录为 `ParserUID/web/`，API 均带鉴权：

| 路由 | 作用 |
| --- | --- |
| `GET /parser-settings/parsers` | 列出所有解析器元信息、字段定义、名单与配置值 |
| `POST /parser-settings/parsers` | 批量保存解析器启停与字段值，并重载运行时快照与 AI 工具 |
| `POST /parser-settings/parser/{name}` | 保存单个解析器设置 |
| `POST /parser-settings/access-lists` | 保存各解析器群聊/私聊黑白名单并重载快照 |
| `GET /parser-settings/skins` | 扫描并返回内置与第三方皮肤包清单及当前皮肤 |
| `POST /parser-settings/skin` | 切换皮肤包（第三方皮肤需携带 `confirmed=true`） |
| `GET /parser-settings/proxy` / `POST /parser-settings/proxy` | 查询（不回显原始含凭据地址）与校验保存全局代理 |

约束：
- 页面只按 `config.json` 声明动态渲染字段，不硬编码平台表单。
- 敏感字段标记 `secret: true`，接口不得明文回显真实凭据。
- 若新增或删除解析器 Python 模块无法安全热卸载，不得伪造热重载成功。
