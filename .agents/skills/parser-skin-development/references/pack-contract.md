# 皮肤包契约

## 目录

内置皮肤位于 `ParserUID/render/pack/<name>/`，第三方皮肤位于 `data/ParserUID/addons/skins/<name>/`：

```text
<name>/
├── manifest.json       # 必须：皮肤元数据与模板映射
├── default.html        # 必须：兜底模板（或 manifest.templates.default 指向的文件）
├── common.html         # 推荐：图文版式
├── video.html          # 推荐：视频版式
├── context.py          # 可选：只返回 Jinja 上下文映射
└── metrics/ 或 assets/ # 可选：仅存放皮肤包自身静态素材
```

`render.registry.scan_skin_packs()` 同时扫描内置与第三方目录；Web 控制台只列出通过校验的皮肤，且启用第三方皮肤需管理员确认。内置与第三方同名时保留内置、拒绝第三方。

## `manifest.json`

```json
{
  "name": "example",
  "display_name": "示例皮肤",
  "version": "1.0.0",
  "templates": {
    "default": "common.html",
    "common": "common.html",
    "video": "video.html",
    "bilibili": "bilibili.html"
  },
  "metric_colors": {
    "common.html": "#94a3b8",
    "video.html": "#cbd5e1"
  }
}
```

约束：
- `name` 与目录名一致，只允许字母、数字、`_`、`-`。
- `templates` 必含 `default`；所有模板值必须是皮肤包内的相对 `.html` 路径，禁止 `..` 或绝对路径。
- `metric_colors` 仅接受安全 CSS 颜色（`#RGB` / `#RRGGBB` / `rgb(...)` / `rgba(...)`），缺失时依次回退 `templates.default` 与 `#94a3b8`。
- 修改后使用 `load_skin_manifest()` 校验 JSON 与契约。

## 模板入口与 `context.py`

HTML 入口为 Jinja 模板（启用 `select_autoescape(("html", "xml"))`）。需要 PIL 素材加工或派生字段时，新增 `context.py` 并导出 `prepare_context`：

```python
from collections.abc import Mapping

from ... import helpers
from ...models import PreviewCard


def prepare_context(
    card: PreviewCard,
    *,
    metric_color: str = "#94a3b8",
) -> Mapping[str, object]:
    """返回模板变量映射，不得返回 HTML 字符串。"""
    return {"card": card, "metric_color": metric_color}
```

- `prepare_context` 支持同步或异步定义，并可按需声明 `proxy`、`metric_color` 参数；运行时按函数签名传参。
- 第三方皮肤的 `context.py` 在受控包命名空间 `render.pack.<name>` 中加载（不污染全局 `sys.path`），推荐使用与内置皮肤一致的相对导入（`from ... import helpers`、`from ...models import PreviewCard`）。
- 皮肤禁止导入解析器包、禁止访问网络、禁止直接发送消息。

## 与解析器随包模板（`parsers/<name>/templates/`）的关系

非常规平台（如 GitHub）可在解析器包内随包携带 `templates/`（包含可选 `manifest.json`、多视图 `.html`、`profiles` 与可选 `context.py`），单包交付开箱即用：
- 渲染按 **5 级路由** 匹配：**皮肤包 `<platform>:<view>`** > **皮肤包 `<platform>`** > **解析器自带 `templates/<view>` / `default` / `card`** > **皮肤包 `<card_type>` / `video`** > **皮肤包 `default`**。
- 皮肤作者若想接管某特殊平台或其特定子视图的视觉样式，只需在皮肤包内提供对应模板并在 `manifest.templates` 注册（如 `"github": "github.html"` 或 `"github:thread": "github_thread.html"`）即可无侵入覆写解析器自带模板。
- 可选在 `manifest.json` 的 `profiles` 中按模板文件名声明 `layout_width`、`output_width`、`theme`（`light`/`dark`）、`background_color`、`cutoff_dot_color`、`max_height`、`fade_bottom`、`footer`；不声明时自动沿用默认规则（老皮肤零改动兼容）。

## 默认皮肤复用与渲染缓存说明

- `pack/default/pipeline.py` 与 `TemplateCard` 是默认皮肤内部实现；第三方皮肤更推荐直接基于 `PreviewCard` 与 `render.helpers` 编写，避免耦合默认皮肤改版。
- 当前 `render/runtime.py` 每次请求按需实时渲染（不再对卡片 PNG 做内容寻址落盘缓存），修改模板或 `context.py` 后下次渲染即生效；历史残留的 `data/ParserUID/render_cache/` 文件由 `media/cache.py` 统一清理。
