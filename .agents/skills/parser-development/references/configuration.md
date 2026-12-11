# 解析器配置参考

## 源码默认配置（`config.json`）

每个解析器包的 `config.json` 结构：

```json
{
  "schema_version": 1,
  "name": "example",
  "display_name": "示例平台",
  "fields": {
    "cookie": {
      "type": "text",
      "label": "Cookie",
      "hint": "选填",
      "secret": true,
      "default": ""
    },
    "quality": {
      "type": "select",
      "label": "画质",
      "options": ["auto", "1080p", "720p"],
      "default": "auto"
    }
  }
}
```

支持字段类型：`bool`、`int`、`float`、`string`、`text`、`select`、`list`（`list` 默认值必须为 `list[str]`）。注册中心加载前严格校验 `schema_version == 1`、字段类型与默认值，无效则拒绝该解析器。

**插件自动托管字段**：
- 启用状态（`default_enabled` / `enabled`）固定由插件统一托管且默认关闭（`false`）；
- 代理开关（`use_proxy`，`bool`，默认 `false`，标签 `"使用代理"`）由插件自动注入到每个解析器 `fields` 首位；
- 解析器 `config.json` **不需要也不应该**声明 `default_enabled`、`enabled` 或 `fields.use_proxy`；若自行声明，插件将记录警告日志并忽略，以插件定义为准。

## 用户配置（`data/ParserUID/parser_config/<name>.json`）

首次发现解析器时自动初始化，同时保存字段值与该解析器独立的群聊/私聊黑白名单：

```json
{
  "schema_version": 1,
  "enabled": false,
  "values": {
    "use_proxy": false,
    "cookie": "",
    "quality": "auto"
  },
  "whitelist_enabled": false,
  "whitelist": [],
  "blacklist": [],
  "private_whitelist_enabled": false,
  "private_whitelist": [],
  "private_blacklist": []
}
```

约束：
- 所有解析器默认关闭（由插件统一管理，无需写 `default_enabled`）；已有用户配置中的 `enabled` 不得被默认值覆盖。
- 用户值只写 `data/ParserUID/parser_config/<name>.json`，不得写回源码目录，也不得另设第二个启用开关。

## 读取配置

优先使用 `ParserItemConfig` 提供的强类型读取方法或 `BaseParser` 辅助方法：

```python
use_proxy = self.config.get_bool("use_proxy", False)
quality = self.config.get_str("quality", "auto")
max_items = self.config.get_int("max_items", 10)
cookie = self.get_config_value("cookie").strip()
proxy = self.proxy  # use_proxy 为 True 时返回全局 proxy_url()，否则返回 None
```

- 已移除旧别名 `self.mycfg` / `self.cfg`；不要依赖动态属性 `self.config.<field>`（其 `__getattr__` 返回联合类型 `ParserFieldValue`，不利于类型收窄），统一使用 `self.config.get_*()` 或 `self.get_config_value()`。
- 不得读取未在 `config.json` 声明的字段；`select` 字段只接受严格枚举值，不私自增加别名或兼容分支。

## 新增字段步骤

1. 在解析器包 `config.json` 添加字段定义与合法默认值；凭据字段设置 `"secret": true`。
2. 在解析器代码中使用 `self.config.get_*()` 或 `self.get_config_value()` 读取。
3. 确认旧用户配置缺失该字段时能正确回退到默认值。
4. 校验 `config.json` 为合法 JSON。

不得把单平台字段写进插件全局 `ParserUID/core/config.py`。Web 控制台页面与 API 约束见 `parser-architecture/references/registry-and-config.md`。
