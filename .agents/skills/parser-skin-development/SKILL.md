---
name: parser-skin-development
description: >
  当用户要求为 ParserUID 创建、修改、审查或调试卡片皮肤包与渲染运行时时触发。
  适用于新增 render/pack/<name>/、编写 manifest.json、Jinja HTML 与可选 context.py、
  使用相对导入的 render.helpers 处理图片、接入 PreviewCard、CardBlock、RenderProfile、RawImageCard 或解析器随包 templates/，
  以及排查皮肤渲染、字体、裁切压缩与测试问题。不要用于新增平台解析器（用 parser-development），
  也不要用于修改 GsCore 核心框架。
---

# ParserUID 卡片皮肤开发

> 本 Skill 仅展开卡片皮肤包与渲染约定；通用代码红线、工作流与交付检查见根目录 `AGENTS.md`，插件核心引擎见 `parser-architecture`。

## 快速导航

| 任务 | 文档 |
| --- | --- |
| 新建皮肤包、`manifest.json`、5 级模板路由与解析器随包 `templates/` 优先级 | [references/pack-contract.md](references/pack-contract.md) |
| 使用 `PreviewCard`、`CardBlock`、`RenderProfile`、`context.py`、`helpers` 与 `pytakumi` CSS 约束 | [references/authoring.md](references/authoring.md) |
| 皮肤专项交付检查清单 | [references/checklist.md](references/checklist.md) |

## 当前实际渲染链路

`render_preview(card, skin=..., proxy=...)`（位于 `ParserUID/render/runtime.py`）支持 `PreviewCard | RawImageCard`，对 `PreviewCard` 按以下顺序执行：

1. `render.registry.resolve_skin_pack(skin)` 定位并校验内置（`ParserUID/render/pack/<name>/`）或第三方皮肤包（`data/ParserUID/addons/skins/<name>/`）；内置与第三方同名时保留内置并拒绝第三方。
2. `ensure_card_assets(card, proxy=proxy)` 有界并发预取封面、头像、正文图片块、评论头像、转发卡片及 `view_assets` 到本地。
3. **5 级模板路由与优先级**：
   - `skin.templates["<platform>:<view>"]`（皮肤精细覆写平台子视图）；
   - `skin.templates["<platform>"]` 或值匹配 `<platform>.html`（皮肤覆写平台）；
   - 解析器随包 `templates/` 中匹配 `card.view` -> `default` -> `card`；
   - `skin.templates[card.card_type]`（或视频卡回退 `video`）；
   - `skin.templates["default"]` 兜底。
4. 若命中模板包存在 `context.py`，调用 `prepare_context(card, ...)` 生成 Jinja 上下文（按签名注入 `proxy`、`metric_color`、`data`、`assets`、`template_name`）。
5. 按 `RenderProfile` 合并顺序（隐式默认 -> 模板包 `manifest.profiles` -> 单卡 `card.render_profile`）决定画布宽度、输出宽度、亮暗底色、裁切上限与底部渐隐，注入通过框架 `register_html_font` 注册的自定义字体 CSS 后，经公开接口 `gsuid_core.utils.html_render.render_html_to_bytes` 渲染为 PNG；超 `max_height` 自动裁切并叠加渐隐与圆点提示；若开启 `compress_large_render` 且 PNG 超过 2 MB，转换为渐进式 JPEG。

## 皮肤核心契约

- `manifest.json` 必须包含 `name`（与目录名一致）、`display_name`、`version`、`templates`（必含 `default`，值须为皮肤包内相对 `.html` 路径）；可选 `metric_colors` 按模板文件名定义 SVG 指标图标着色（缺省回退 `default` 对应色，再回退 `#94a3b8`；非 SVG 图标保持原色）；可选 `profiles` 按模板文件名声明画布宽/输出宽/亮暗底色/截断参数。
- HTML 只写在 Jinja 模板中，禁止在 Python 中拼接完整 HTML 或导出返回 HTML 的旧入口；`context.py` 只返回映射。
- 文本统一经 Jinja `{{ value }}` autoescape 输出，不随意使用 `|safe`；禁止外部 CDN、远程字体、远程脚本或任意 `file://` 路径，图片统一转 `helpers.data_uri()`。
- `cover_path` / `avatar_path` / `blocks[*].path` 均可能为 `None` 或损坏，使用前先判 `Path.is_file()`，缺失时走纯 CSS 占位或 `helpers.empty_image_placeholder()`。

## 常用 `helpers` 速查

皮肤内按相对层级导入 `from ... import helpers`：

| 函数 | 用途 |
| --- | --- |
| `read_rgba(path)` | 读取图片、修正 EXIF 方向、限流并转为 RGBA |
| `fit_cover(image, size)` / `fit_contain(image, size)` / `fit_width(image, width)` | 裁切 / 居中适配 / 定宽缩放 |
| `circle(image, size)` / `round_rect(image, size, radius)` | 正圆 / 圆角矩形裁切 |
| `fade_vertical(image, top_ratio=..., bottom_ratio=...)` | 上下渐隐 |
| `ambient_background(image, size=..., blur=..., wash=...)` | 模糊氛围背景 |
| `grid_overlay(size, step)` / `icon(name, color, size=64)` | 浅色网格 / 内置矢量图标 |
| `data_uri(image)` / `data_uri_svg(source)` | 转为 PNG / SVG data URI |
| `metric_icon_source(path)` / `empty_image_placeholder(size)` | 指标位图归一 / 缺失图片占位图 |

## 验证

在 `docs/output/` 下使用本地素材调用 `render_preview(..., skin="<name>")` 离线验证出图，交付前执行：

```powershell
python -m ruff check ParserUID
python -m ruff format --check ParserUID
```

具体检查项见 [references/checklist.md](references/checklist.md)。
