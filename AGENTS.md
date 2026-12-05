# ParserUID - Agent 开发约定

> 编写须以 `gscore-plugin-development` 为主；如果用户需求和 Skills 冲突，应当询问用户处理方式，而不是自行判断。
> 本文件未覆盖、且会影响对外行为或数据格式的问题，同样先向用户确认，不得自行猜测。

## 项目定位与目录速览

ParserUID 是运行在 GsCore（Python `>=3.12`）上的多平台聚合解析插件，遵循 GsCore 插件基础结构与生命周期约定（同 `gscore-plugin-development §1.1–1.4、§7`）。

```text
ParserUID/                      # 插件根目录
├── __init__.py                 # 外层包标记
├── pyproject.toml / ruff.toml  # 插件元数据、依赖与独立 Ruff 配置
├── AGENTS.md                   # 本文件（常驻红线与总导航）
├── .agents/skills/             # 按需加载的专题开发 Skill
├── docs/output/                # 临时测试、截图与调试产物（已 gitignore）
└── ParserUID/                  # 插件源码包
    ├── __init__.py             # Plugins(...) 声明与顶层模块挂载
    ├── __full__.py / version.py
    ├── core/                   # 集中路径、全局配置、数据模型、链接提取、注册快照与自动解析运行时
    ├── delivery/               # 声明式投递计划、能力画像、分阶段管线、兼容发送门面、OneBotUID 与 QQ 音乐签名
    ├── media/                  # 流式下载器、FFmpeg 工具链、PDF 合成与缓存清理
    ├── render/                 # 卡片/直出图模型、富语义正文块、5 级模板路由运行时、皮肤/随包模板校验与 pack/
    ├── integrations/           # 黑白名单命令、AI 拦截与工具编排、备份/状态挂载与 Web 控制台 API
    ├── help/ / web/            # 帮助图聚合与 Web 控制台前端静态资源
    └── parsers/                # BaseParser、单解析器配置及内置平台包
```

运行期数据统一存放在 `data/ParserUID/`（含 `config.json`、`render_settings.json`、`parser_config/`、`addons/{parsers,skins}/`、`cache/`、`render_cache/`、`cookies/`、`temp/`、`icon_path/`），路径常量集中在 `ParserUID/core/paths.py`。

## Skills 导航（按任务按需读取）

专题架构、接口细节与平台规范不堆砌在本文件中，按任务读取对应 Skill：

| 任务 | Skill |
| --- | --- |
| GsCore 插件通用开发（入口 / SV / 触发器 / 配置 / 渲染 / Web 页 / 代码红线） | [gscore-plugin-development](.agents/skills/gscore-plugin-development/SKILL.md) |
| 维护、排查或重构插件核心引擎、注册表、发送层、配置与 Web 控制台 | [parser-architecture](.agents/skills/parser-architecture/SKILL.md) |
| 新增、重写、审查或调试平台解析器 | [parser-development](.agents/skills/parser-development/SKILL.md) |
| 创建、修改或调试卡片皮肤包 | [parser-skin-development](.agents/skills/parser-skin-development/SKILL.md) |
| 查阅 AI Core 面向插件的 API | [gscore-ai-core-api](.agents/skills/gscore-ai-core-api/SKILL.md) |

---

## 一、工作流纪律

1. **先获“开工”再改代码**：所有任务都必须在用户明确说“开工”后才进行对应代码修改；改完后如果用户不满意需要二次修改，同样必须等用户再次明确说“开工”才允许修改。
2. **不扩大改动面**：不顺手重构无关模块，不扩大当前任务的改动面；用户未要求修改的文件、模块、配置和资源不得触碰，确需改动先询问确认。
3. **严格实现指定方案**：用户指定的方案、枚举值和参数代码必须严格实现，不私自增加中文别名、大小写变体或兼容分支。
4. **修 Bug 边界红线**：
   - 只修复已复现的故障及其直接原因，禁止顺手优化 UI、视觉、交互、性能、文案、布局、样式、阈值或产品行为；若修复必须触碰这些边界，先停止并向用户确认。
   - 拿到错误日志时，不得只修单点报错；修复后必须基于原链接构造脱敏离线样本，完整重跑入口匹配、路由解析、模型转换、渲染、下载到结果发送的全链路并逐阶段核对输入输出；无法离线复现时必须明确说明验证缺口。
5. **生产数据纯洁性**：测试数据、抓包样本和本地截图不得成为生产默认值。

---

## 二、编码与导入规范

### 2.1 类型与安全红线（同 `gscore-plugin-development §17.1–17.3`）

- 禁止用 `try/except` 兜底掩盖类型或逻辑错误；仅允许在解析不可信外部输入、渲染/发送降级边界，以及观测性 `_ai_return_xxx()` 中按需捕获并记录类型化异常。
- 禁止 `cast()`、`type: ignore`（抑制自身代码问题）、`getattr(obj, "x", None)` / `dict.get("x", None)` 兜底。
- 禁止 `Any` 以及把 `object`、裸 `dict`、裸 `list` 当作业务数据；结构化数据使用 `TypedDict`、`@dataclass` 或 `msgspec.Struct`，多形态值用联合类型 + `isinstance` 收窄。
- 所有函数、方法和公开属性必须有完整、可追踪的类型注解。

### 2.2 导入与模块依赖

- **`import` 直达具体模块**：不要在 `__init__.py` 用 `__all__` 聚合转发业务函数。
- **插件本体用相对导入**：插件自身生产代码的包内导入必须使用相对导入（禁止 `from ParserUID.xxx import ...`、`import ParserUID.xxx` 或等价动态绝对导入）；外部依赖（如 `gsuid_core`）保持绝对导入。此规范仅适用于插件本体，**对内置与第三方解析器包均不强制**。
- **尽量单向导入**：推荐方向为 `core/{paths,exceptions,text_utils,config,models}` -> `media` / `render` / `delivery` -> `parsers` -> `core/{registry,runtime}` -> `integrations`。但**不要**专门为了单向导入把代码由简变繁；此时允许跨目录或逆向导入，但**必须主动告知用户**。

### 2.3 常量、注释与路径

- **不滥提顶层常量**：不要特意把仅使用一两次的字面量提到文件最前方（错误写法：`A = "123"` 后只做 `a.get(A)`）；除非该常量会在本文件中反复出现很多次，否则直接内联写成 `a.get("123")`。
- **克制注释**：注释最多两行，每行不超过 88 个字符，只解释原因、边界或坑，不翻译代码。
- **路径对象**：统一使用 `pathlib.Path`，不拼接字符串路径。

### 2.4 异步与阻塞 I/O（同 `gscore-plugin-development §16.7、§17.1–17.2、§19.9`）

- 所有可能阻塞的 I/O 都必须是异步的，且必须优先使用原生异步功能（如 `httpx.AsyncClient`、`aiofiles`），禁止在事件循环中调用 `requests`、`time.sleep()` 或同步阻塞读写。
- 如果确无原生异步可用、需要按 `gscore-plugin-development §16.7` 使用 `from gsuid_core.pool import to_thread`（或 `asyncio.to_thread()`）进行线程桥接，**必须先告知并询问用户**。

---

## 三、路径、日志与安全红线

- **运行期数据路径**：用户配置、Cookie、缓存、第三方扩展和临时文件只写 `data/ParserUID/`，严禁写入插件源码目录（同 `gscore-plugin-development §16.1`）。
- **调试产物路径**：测试、截图、渲染和调试产物只能写入 `docs/output/`，不得写到插件根目录、其他 `docs/` 子目录或 `data/ParserUID/` 的正式缓存。
- **日志规范**：统一使用 `from gsuid_core.logger import logger`，禁止使用 `print`；前缀固定为 `[Parser·功能名]`。错误日志保留平台名、异常类型和安全上下文，严禁输出真实 Cookie、Token、密码、签名、敏感 URL 查询参数、完整原始响应或大段 Base64。
- **安全边界**：
  - 校验目标 URL 的协议与 host，禁止把任意未校验地址交给下载器；第三方资源扫描仅接受受限目录内的相对路径。
  - 面向用户的错误只返回简短原因，不暴露堆栈、内部路径、请求头或敏感参数。
  - 源码与 `config.json` 模板严禁写入真实凭据；敏感字段须标记敏感且接口不得回显原值。

---

## 四、交付检查

验证必须离线、无真实账号且不依赖真实站点。交付前在插件根目录运行并确认全绿：

```powershell
python -m ruff check ParserUID
python -m ruff format --check ParserUID
```

修改 JSON 配置或 manifest 后同步校验 JSON 合法性；涉及启动装配、渲染或路由边界时，按改动范围补充离线验证并说明任何验证缺口。
