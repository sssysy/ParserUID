---
name: parser-development
description: >
  当用户要求为 ParserUID 新增、重写、审查或调试平台解析器时触发。
  适用于创建解析器包、编写 @handle 链接匹配、实现平台 API 请求、
  构造 Description 与有序媒体结果、调整解析器 config.json、排查注册冲突、
  在解析器包 __init__.py 中注册命令、编写 help.json 与命令图标、
  通过 build_ai_tools() 声明 AI 工具，以及修改解析器相关测试。
---

# ParserUID 平台解析器开发

本 Skill 面向 ParserUID 的平台解析器开发。修改前先读项目根目录 `AGENTS.md`；
本 Skill 只展开解析器包、配置和验收细节，不替代项目总规范。

## 快速导航

| 任务 | 文档 |
|------|------|
| 新增或重写解析器包、实现 `BaseParser` 与 `@handle` | [references/parser-package.md](references/parser-package.md) |
| 为解析器包添加 `__init__.py` 命令、登录、刷新或配置操作 | [references/parser-package.md](references/parser-package.md#解析器包内命令__init__py) |
| 为解析器编写帮助数据（`help.json`）与命令图标（`icon_path/`） | [references/parser-package.md](references/parser-package.md#解析器帮助与命令图标helpjson-与-icon_path) |
| 为解析器声明 AI 工具（`build_ai_tools()` 与 `AiToolSpec`） | [references/parser-package.md](references/parser-package.md#解析器-ai-工具声明build_ai_tools) |
| 修改 `config.json`、用户配置和网页配置页字段 | [references/configuration.md](references/configuration.md) |
| 提交前检查注册、解析、发送、安全和测试 | [references/checklist.md](references/checklist.md) |

当前阶段的 AI 工具采用「解析器声明、插件统一注册」：解析器只返回声明，
不直接调用 `@ai_tools`，也不修改 `parser.py`。

## 固定架构

ParserUID 是 GsCore 插件，不直接依赖 AstrBot 运行时。

内置解析器目录：

```text
ParserUID/parsers/<name>/
├── __init__.py       # 导出 PARSER 与平台专属命令
├── config.json       # 默认值和字段定义
├── parser.py         # BaseParser 子类与 @handle 入口
├── models.py         # 平台专属 msgspec.Struct 数据模型
├── help.json         # 可选：平台命令帮助数据 {"data": [...]}
├── icon_path/        # 可选：命令图标目录（禁止提供 通用.png）
│   └── <命令名>.png
├── texture2d/        # 可选：解析器及卡片使用的静态图片素材
│   └── <素材名>.svg
└── <module>.py       # 平台私有请求与解析逻辑
```

第三方解析器目录：

```text
data/ParserUID/addons/parsers/<name>/
├── __init__.py
├── config.json
├── parser.py
├── models.py
├── help.json
├── icon_path/
│   └── <命令名>.png
├── texture2d/
│   └── <素材名>.svg
└── <module>.py
```

目录名、`config.json.name`、`PARSER.platform.name` 必须完全一致。
注册中心只导入解析器包的 `__init__.py`，不逐个扫描其他包内模块。

插件中解析器使用的静态图片素材统一放在对应
`parsers/<name>/texture2d/` 目录；第三方解析器放在其包内同级
`texture2d/`。素材由解析器自己引用，不需要登记到插件公共目录。
指标图标优先使用 SVG；SVG 会按当前皮肤模板的 `metric_colors` 着色，
PNG/JPEG/WebP 保持原色。调用方传给 `Metric.icon_path` 的路径必须是绝对路径。

新增平台时不得修改：

- `ParserUID/parsers/__init__.py`
- `ParserUID/utils/registry.py` 中的平台清单
- `ParserUID/parser.py` 中的平台分支
- 插件全局 `config.py` 或全局 `config.json` 来加入平台字段

## 解析器契约

每个解析器必须：

- 继承 `BaseParser`。
- 声明 `platform: ClassVar[Platform]`。
- 在 `__init__` 中调用 `super().__init__(...)`，不在构造阶段发起网络请求。
- 只通过 `@handle(keyword, pattern)` 注册链接入口。
- 关键词在所有内置和第三方解析器中唯一。
- 正则匹配明确 host 和 path，不用宽泛规则抢占其他平台。
- 使用基类注入的异步会话（`self.get_client()` 或 `self.get_curl_client()`）与下载器（`self.downloader`）。
- 凭据直接从专属配置项读取：`self.get_config_value("cookie")`，废弃独立 CookieJar。
- 先获取元信息并调用统一入口 `send_info(card_type="common"|"video", ...)` 发送预览卡片。
- 卡片发送完成后再启动最终媒体下载。
- 返回有序内容列表，列表顺序就是发送顺序。
- 通过基类的 `result()` 交给 `sender.py` 发送。
- 失败时抛出 `ParseException` 或其子类，不返回占位媒体。
- 需要提供 AI 能力时实现 `build_ai_tools()`，只返回 `AiToolSpec` 声明；不自行注册。

解析器不得：

- 直接构造 GsCore `Message` 或 `MessageSegment`。
- 直接调用 `bot.send()`。
- 直接导入 `sender.py` 或 `render.py` 完成发送。
- 直接调用 `@ai_tools` 或在导入阶段注册 AI 工具。
- 自行实现一套下载器、CookieJar、重试队列或私有缓存目录。
- 修改其他解析器的请求头、Cookie 或全局状态。

详细骨架与内容构造参见
[references/parser-package.md](references/parser-package.md)。

## 解析器命令

解析器可以在自己的包目录内用 `__init__.py`，通过 GsCore 的 `SV`
注册该平台专属命令：

```python
from gsuid_core.sv import SV
from gsuid_core.bot import Bot
from gsuid_core.models import Event

sv = SV("示例平台解析器命令", pm=0, area="ALL")


@sv.on_fullmatch("example_login", block=True)
async def login(bot: Bot, ev: Event) -> None: ...
```

- `__init__.py` 是解析器包入口，注册中心只导入该文件；命令与 `PARSER`
  在同一个入口中声明。
- 不得新建字面的 `init.py`。它既不是 GsCore 插件入口，也不是解析器入口，
  注册器不会加载。
- 不得在 `parsers/__init__.py`、`parser.py` 或平台清单中手工导入平台命令。
- 命令通过 `SV` 的 `on_command` / `on_fullmatch` / `on_prefix` 等触发器注册；
  自动链接解析仍只能走唯一的 `@handle` + `on_parser_message` 链路。
- 命令处理函数使用 GsCore 的 `Bot` 与 `Event`，可直接用 `bot.send()` 回复命令结果；
  `send_info()` / `result()` 只属于自动解析链路。
- 需要解析器实例时调用 `await ParserClass.active_instance()`；没有启用实例时，
  可临时构造并在 `finally` 中 `await parser.close()`。
- 修改配置必须写 `data/ParserUID/parser_config/<name>.json`；扫码或 Token 等新凭证
  写入 `data/ParserUID/cookies/` 并使用原子替换保存。
- 命令的权限、`area`、前缀和 `block` 必须显式声明；登录、写入凭证等管理命令默认
  使用 `pm=0`，除非用户明确要求其他权限。
- `__init__.py` 导入阶段只导出 `PARSER` 和注册触发器，不发起网络请求、
  不阻塞启动、不启动无回收的任务。
- 命令失败只向用户返回简短原因，不记录或回显 Cookie、Token、签名和完整响应。

完整规则与示例参见
[references/parser-package.md](references/parser-package.md#解析器包内命令__init__py)。

## 解析器 AI 工具声明

AI 工具采用「解析器声明、插件统一注册」：解析器在自己的包内实现工具函数并
返回声明，插件只注册已启用解析器声明过的工具。拆开写在两处是为了让
`ParserUID/parser.py` 与平台彻底解耦，同时保留启停判断、重名仲裁、
索引刷新和热重载能力。

解析器侧只需要两步：

```python
from ...utils.ai_models import AiToolSpec


async def get_example_summary(ctx, url: str = "") -> str:
    """获取示例平台内容摘要。"""
    ...


AI_TOOLS: tuple[AiToolSpec, ...] = (
    AiToolSpec(
        func=get_example_summary,
        category="common",
        capability_domain="视频解析",
        covers=("示例平台内容摘要与要点",),
        aliases=("示例平台·内容摘要",),
        timeout=90.0,
    ),
)
```

```python
class ExampleParser(BaseParser):
    def build_ai_tools(self) -> Sequence[AiToolSpec]:
        """声明本解析器提供给 AI 的只读工具。"""
        return AI_TOOLS
```

约束：

- `BaseParser.build_ai_tools()` 默认返回空元组；平台按需覆写，不要修改基类的默认行为。
- 解析器不得直接调用 `@ai_tools`。装饰器由插件在注册时统一套用，避免导入阶段
  产生副作用，也避免未启用解析器暴露工具。
- 工具只在解析器已启用并进入运行时快照后注册；解析器停用或热重载时工具会同步摘除。
- 工具名在所有解析器间必须唯一；冲突时保留首个并记录两个平台，不静默覆盖。
- `category` 建议使用 `common`（主 Agent 按需检索）；不要使用 `self` / `buildin`，
  插件会将其重定向为 `common`。
- 工具是只读查询时保持 `code_callable` 默认值；需要发送消息或写入时不要声明为 AI 工具。
- 工具函数必须 `async`，参数与返回值都要有可追踪的类型注解；不得使用 `Any`。
- 工具需要定位当前消息里的链接时，从 `RunContext[ToolContext]` 读取 `ev`；
  不要复用 `parser.py` 的匹配逻辑，也不要修改 `ev`。
- 工具失败时返回简短、可读的文本给模型，不抛出未处理异常，不暴露 Cookie、签名或堆栈。
- `visible_when` 必须是廉价的内存判定；无 `deps` 时应返回 `True`，避免后台调用被误隐藏。
- 第三方解析器同样可以实现 `build_ai_tools()`，无需了解插件注册器内部实现。

完整契约、`Visibility` 写法与验收项参见
[references/parser-package.md](references/parser-package.md#解析器-ai-工具声明build_ai_tools)。

## 解析器帮助与命令图标

解析器在实现专属命令后，可在其包目录下通过 `help.json` 与 `icon_path/` 向插件帮助系统注册条目：

- **帮助数据 `help.json`**：
  - 格式严格固定为 `{"data": [...]}`。
  - **解析器只负责提供 `data` 列表**，标题和描述由插件统一自动生成：
    - 分类标题：`f"{manifest.display_name}解析命令"`（例如 `哔哩哔哩解析命令`）
    - 分类描述：`f"由 {manifest.display_name} 解析器提供的命令"`
  - 每个命令项包含 `name`、`desc`、`eg`、`highlight`、`need_admin` 等字段。
  - 管理类命令必须声明 `need_admin: true`，帮助系统对普通用户（`pm > 1`）自动过滤隐藏。
- **命令图标 `icon_path/`**：
  - 可在包目录下建立 `icon_path/` 放置与命令同名的 `*.png` 图标。
  - **严禁提供 `通用.png`**：通用兜底图标严格由插件核心提供，解析器若提供会被忽略并告警。
  - **冲突后覆盖**：不同解析器存在同名图标时，以后扫描/后加载的覆盖先加载的。
  - 插件在启动与出图时采用方案 3.1（清空重建）统一将各处图标聚合至 `data/ParserUID/icon_path/` 供框架绘制。

详细契约与示例参见
[references/parser-package.md](references/parser-package.md#解析器帮助与命令图标helpjson-与-icon_path)。

## 注册与匹配

启动或刷新快照时，注册流程固定为：

1. 扫描内置和第三方解析器目录。
2. 只读取含 `config.json` 和 `__init__.py` 的直接子目录。
3. 校验目录名、配置名和平台名三者一致。
4. 从 `PARSER` 类收集 `@handle` 的关键词和正则。
5. 检查关键词冲突；冲突时拒绝注册并记录两个平台。
6. 读取或创建 `data/ParserUID/parser_config/<name>.json`。
7. 只实例化已启用的解析器，生成只读注册快照。

匹配规则：

- 每条消息只处理第一个链接。
- 平台之间没有优先级。
- 首个命中的解析器接受任务后立即停止传播。
- 注册失败只跳过该解析器，不能让整个插件无法启动。
- 所有解析器默认不启用，`default_enabled` 必须为 `false`。

解析器匹配失败或任务已交给其他解析器后，不得继续尝试后续解析器。

## 发送与卡片规范

卡片发送统一通过 `self.send_info()`：
- 废弃割裂的 `send_desc_common` 与 `send_desc_video`，合并为单一入口。
- 通过 `card_type: Literal["common", "video"] = "common"` 参数显式指定卡片版式。
- 解析器只提供结构化元信息，不直接操作 HTML/CSS 或皮肤包。

`result()` 用于提交有序内容：
- 文本、图片、视频、音频、文件使用明确的公共内容类型。
- 复合内容支持 `LivePhotoContent`（实况照片合成）与 `DynamicContent`。
- 不按媒体类型重排，列表顺序就是发送顺序。
- 内容数量大于等于 `3` 时，由发送层默认使用合并转发。
- 目标适配器明确不支持合并转发时，由发送层回退为文字消息。

## 配置与 Cookie 凭证

- **无 CookieJar 架构**：彻底干掉旧版复杂 CookieJar。Cookie 直接作为解析器专属配置字段定义在解析器包内的 `config.json`。
- 凭证字段必须标记 `secret: true`。
- 用户配置持久化保存在：
  ```text
  data/ParserUID/parser_config/<name>.json
  ```
- 解析器运行时通过 `self.get_config_value("cookie")` 按需取用，转为 Header 或传给客户端。
- 凭据续期（如 B站 WBI、Token 刷新）由解析器内部模块自行计算，并通过更新配置写回用户数据目录，不得在源码目录留存状态。

## 网络、下载与 FFmpeg

- **网络引擎**：
  - 常规平台调用 `await self.get_client()` 使用 `httpx.AsyncClient`。
  - 需要绕过 Cloudflare / TLS 指纹反爬的平台（小红书、知乎、小黑盒、iwara 等）调用 `await self.get_curl_client()` 获取 `curl_cffi.requests.AsyncSession`。
  - UA 由各平台解析器在自己的包内按需定义私有常量，框架不硬编码全局 UA。
- **通用下载器**：
  - 统一调用 `self.downloader`（基于 `...utils.downloader` 中的 `Downloader`）。
  - 所有媒体文件统一落盘到插件数据缓存目录：`data/ParserUID/cache`。
  - 支持分块流式下载、断点续传、超时重试、大小上限拦截（`max_bytes`）与 URL SHA256 去重缓存。
  - 视频平台（YouTube、Twitter、TikTok 等）流媒体提取通过 `self.downloader.download_with_ytdlp` 异步执行。
- **FFmpeg 工具链**：
  - 音视频分离合并调用 `...utils.ffmpeg` 中的 `merge_av`。
  - 实况照片与首图合成调用 `...utils.ffmpeg` 中的 `merge_to_live_mp4`。
- **公共工具**：
  - 跨平台通用函数统一使用 `...utils.utils`（如 `LimitedSizeDict`、`generate_file_name`、`fmt_size`、`format_num`、`extract_json_url`）。

## 代码规范与绝对红线

严格遵循项目根目录 `AGENTS.md` 红线要求：

1. **绝对禁止 `Any`**：
   - 运行时变量必须有完整、可追踪的类型。
   - 平台外部 API 响应**必须**使用 `msgspec.Struct`（或 dataclass）定义数据模型，放在平台包内的 `models.py`。
   - 对可能缺失的字段设置显式默认值（如 `str = ""`、`list[Item] = []`），避免类型不确定。
2. **绝对禁止 `cast()` 与 `type: ignore`**：
   - 使用类型守卫（`isinstance`）或联合类型（`A | B`）解决类型分流。
3. **绝对禁止 `getattr()` 与 `dict.get()` 宽泛取值**：
   - 依赖严格声明的 `msgspec.Struct` 属性，让类型检查器全程校验。
4. **禁止 `try-except` 兜底吞异常**：
   - 逻辑漏洞与类型错误必须从代码本身修复，仅外部不可信输入解析处允许按需保留。
5. **注释限制**：
   - `#` 注释最多两行，每行不超过 88 个字符，一句话点明为什么或有什么坑，不翻译代码。
6. **相对导入**：
   - ParserUID 自身生产代码和内置解析器必须使用相对导入，禁止
     `from ParserUID.xxx import ...` 或 `import ParserUID.xxx`。
   - `ParserUID/parsers/<name>/` 内的模块按层级使用 `from ..base import ...`、
     `from ...utils.models import ...` 等写法；`gsuid_core` 等外部依赖仍使用绝对导入。
   - 第三方解析器不要求相对导入，按其实际加载命名空间和兼容接口选择导入方式。

## 验证

在插件根目录执行完整的交付闸验证，缺一不可：

```powershell
python -m ruff check ParserUID
python -m ruff format --check ParserUID
python -m basedpyright ParserUID
```
