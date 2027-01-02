# 基础设施、周边挂载与已确认决策

## 1. 下载、媒体处理、渲染辅助与缓存

- **统一下载器（`ParserUID/media/downloader.py`）**：
  - 统一缓存目录 `core/paths.DOWNLOAD_CACHE_DIR`（`data/ParserUID/cache/`），临时目录 `core/paths.DOWNLOAD_TEMP_DIR`（`data/ParserUID/temp/`）。
  - 提供基于 `httpx` + `aiofiles` 的异步流式下载、URL 哈希缓存复用、文件大小限制（`FileSizeLimitException`）、图片魔数/格式校验、有限重试、HLS 与 `yt-dlp` 封装。
  - 平台解析器通过 `self.downloader` 调用，不得自建下载器或私有缓存目录。
- **FFmpeg 工具链（`ParserUID/media/ffmpeg.py`）**：
  - 优先查找系统 `ffmpeg` / `ffprobe`，缺失时降级使用 `imageio-ffmpeg`。
  - 提供媒体时长探测（`probe_duration`）、音视频分离合并（`merge_av`）及实况照片合成（`merge_to_live_mp4`）。
- **PDF 文档合成（`ParserUID/media/pdf.py`）**：
  - 提供 `write_pdf_pages()` / `images_to_pdf()`，逐页写入 PDF 并在每页后立即释放图像内存，供漫画/多图平台复用。
- **缓存清理（`ParserUID/media/cache.py`）**：
  - 每 30 分钟定时巡检一次（APScheduler）：清理超过 24 小时的 `temp/` 残留，并按配置策略执行“按时间”（`cache_retention_hours`）与“按大小”（`cache_cleanup_max_size_mb`，按 mtime 升序淘汰）清理 `cache/` 与 `render_cache/`。
  - 每次解析任务完成后触发 `schedule_size_cleanup()`，带 30 秒冷却节流与单飞锁，避免高并发磁盘抖动。
- **卡片块构造与皮肤设置（`render/blocks.py` + `render/settings.py`）**：
  - `render/blocks.py` 提供 `build_image_blocks()` / `build_card_blocks()` 供解析器按原始顺序构造 `CardBlock`。
  - `render/settings.py` 管理 `render_settings.json` 的 `aiofiles` 异步读写与内存缓存。
- **异步 I/O 与线程桥接约定**：
  - 文件读写优先用 `aiofiles`；确需桥接同步库（PIL、`pytakumi`、`yt-dlp`、目录扫描等）时，核心模块统一使用 `from gsuid_core.pool import to_thread`（`@to_thread`）。

## 2. GsCore 周边挂载

- **备份路径注册（`ParserUID/integrations/backup.py`）**：
  - 启动时调用 `register_backup_path()` 登记 `cookies`、`addons`（`user_data`），`parser_config`、`config.json`、`render_settings.json`（`config`，默认勾选），`render_cache`、`cache`（`regenerable`）。
- **状态面板（`ParserUID/integrations/status.py`）**：
  - 向 `register_status` 注册“注册解析器数”“启用解析器数”“可用皮肤包”，通过 `core/registry.scan_parser_manifests()` 统计，带 5 秒内存缓存避免阻塞状态图渲染。
- **帮助系统（`ParserUID/help/__init__.py`）**：
  - 通过 `core/registry.scan_parser_manifest_entries()` 与 `iter_parser_dirs()` 聚合核心 `help/help.json` 与所有内置/第三方解析器的 `help.json`，分类名自动生成为 `"{display_name}解析命令"`。
  - 采用清空重建策略（`sync_icon_path`）按 `核心 -> 内置解析器 -> 第三方解析器` 顺序汇总命令图标到 `data/ParserUID/icon_path/`；禁止解析器提供 `通用.png`。
- **OneBotUID 可选集成（`ParserUID/delivery/onebot.py`）**：
  - 软导入 `OneBotUID.api`，仅用于触发消息贴表情与发送已签名的 QQ 音乐卡片 JSON；未安装时静默跳过。

## 3. 已确认的产品与运维决策

1. **第三方资源信任模型**：第三方解析器和皮肤包不做签名、版本校验或自动更新；由管理员手动放至 `data/ParserUID/addons/{parsers,skins}/` 并在 Web 控制台确认启用，插件只校验目录结构、manifest、名称冲突与导入结果。
2. **默认不启用**：所有内置与第三方解析器的启用状态由插件统一托管且默认关闭（`false`），仅由管理员启用；解析器 `config.json` 无需也不应自写 `default_enabled` / `enabled` / `fields.use_proxy`。
3. **无并发闸门**：后台解析任务不设并发上限，靠去重、防抖、总超时与关闭取消保护资源。
4. **合并转发回退**：不支持合并转发时只回退纯文字摘要，不生成图文回退卡片，不重复发送媒体。
5. **卡片图片上限与失败提示**：卡片正文图片上限固定为 9；单项媒体下载失败提示固定开启且不阻断其他项。
6. **启动期零副作用**：解析器与浏览器不得在 `import` 或 `__init__` 阶段启动或发网络请求；第三方目录创建、皮肤设置异步加载（`init_skin_pack`）与自定义字体注册均在 `@on_core_start` 执行。
