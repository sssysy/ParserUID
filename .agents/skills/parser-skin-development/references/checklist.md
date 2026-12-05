# 皮肤专项交付检查

> 通用代码红线、导入规范、异步约束与产物路径红线见根目录 `AGENTS.md`，此处只列皮肤与渲染专属验收项。

## 结构与契约

- [ ] 内置皮肤位于 `ParserUID/render/pack/<name>/`，第三方皮肤位于 `data/ParserUID/addons/skins/<name>/`。
- [ ] `manifest.json` 为合法 JSON，`name` 与目录名一致，`templates.default` 存在且均为包内相对 `.html` 路径；`metric_colors` 与可选 `profiles` 配置合法。
- [ ] HTML 位于 Jinja 模板，`context.py` 只导出 `prepare_context(...)` 并返回映射，未在 Python 中拼接完整 HTML。
- [ ] 未导入解析器包、未访问网络、未读取越界路径、未直接发送消息。

## 数据、图片与 `pytakumi` 兼容

- [ ] `cover_path`、`avatar_path`、`block.path` 为 `None` 或文件缺失时安全降级（CSS 占位或 `empty_image_placeholder()`）。
- [ ] 文本与属性走 Jinja autoescape 输出，未随意使用 `|safe`；无外部 CDN、远程脚本、远程字体或 `file://` 路径。
- [ ] 图片经 `helpers.data_uri()` 传入，透明素材保持 RGBA/PNG；正文 `blocks` 保持原顺序不重排，遇到未支持的扩展 `CardBlock` 安全跳过。
- [ ] 画布尺寸与底色符合 `manifest.profiles` 或默认规则（普通 620→1000px、视频 1000px）；未依赖 `zoom`、`backdrop-filter`、`mix-blend-mode`。

## 验证与交付

- [ ] 在 `docs/output/` 使用本地卡片与图片调用 `render_preview(card, skin="<name>")`，确认 PNG 签名、宽度、空值场景及 5 级模板路由（含皮肤 `<platform>:<view>` / `<platform>` 覆写解析器自带 `templates/`、超上限裁切与未知皮肤报错）。
- [ ] 交付命令全绿：
  ```powershell
  python -m ruff check ParserUID
  python -m ruff format --check ParserUID
  ```
