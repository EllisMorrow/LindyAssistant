[English](CHANGELOG.md) · [简体中文](CHANGELOG.zh-CN.md)

# 更新日志

## v0.10.0

- 新增可选、零 pip 依赖的 Windows 后台窗口视觉捕获 CLI（`tools/window_capture/cli.py`，基于 Win32 `PrintWindow` + 系统内置 `gdiplus.dll`），支持一次捕获 OpenBar 多周期合图（`standard` 1920 PNG、`hd` 2560 PNG、`raw` 与原始像素 `region` 裁剪），不改变前台焦点、光标、剪贴板或窗口状态，禁回退全桌面截屏；非 Windows 平台返回 `platform_unsupported`。
- 截图输出默认精简为低 Token JSON（约 303 字符，`--verbose` 约 931 字符），支持后续调用时机会性 TTL 临时清理（默认 120 分钟、无常驻进程）、本机缩放前隐私遮挡（`--mask`、`--privacy-config`）及 fail-closed 的 `--privacy-profile chart-only` 守卫；不声称自动识别所有敏感界面。
- 新增可选、无状态、严格只读的 OpenBar 行情精简工具（`tools/openbar_bars.py`，纯标准库、仅允许本机回环并绕过系统代理），支持无损十进制 CSV、客观 K 线数学统计（无交易信号、无近似 EMA，非 24/7 休市市场 `elapsed_pct` 返回 `null`）及回放防泄露守卫（含剔除跨越 `replay.until` 的未完成大周期 K 线）。
- 在 `LindyAssistant/SKILL.md` 中新增极简视觉优先路由规则：普通看盘直接截图读图，避免无关知识库 `scan`、召回或行情 API 调用。
- 数据库 schema 保持 `v11`；`lindy_assistant/` 核心零改动，无新增强制依赖。

## v0.9.0

- 新增按主题的语义导航（`recall --nav` / `--overview --topic`），返回经验系列、分支计数、去重概要、单跳已授权关联主题与三层主题级学习边界（`evidence` / `gaps` / `understanding: unverified_by_program`），保持简单单点查询低开销。
- 新增有界、实时鉴权的双向演变链追溯（`recall --id <ID...> --trace-chain [--max-hops]`），明确区分 `queried` 与 `chain_tail`、防环，并在受限节点处静默停止（零侧信道泄露）。
- 新增显式只读历史回查（`recall --include-superseded`），将已授权的 `status='superseded'` 记录放入独立 `superseded` 分区，不自动复活、不混入现行知识。
- 加固 `qkv-search`（新增 `--quickkv-data-root` 与 `--mode`，默认读取 `structured_research/config.json`）、`tool-status --deep` 与 `structured/quickkv_client.py` 的 QuickKV 数据目录隔离校验，并在配置无效、目录缺失或返回 `profile.root` 不匹配时明确失败，避免静默回退到活动桌面实例。
- 修复 `checkpoint_pending_overlap`、跨主题 `read_coverage_pages_known`、过期 `primary_fp` 检查、`--trace-chain` 前缀碰撞消歧及未启用图谱的 `structured_evidence` 旁路字段泄露。数据库 schema 保持 `v11`，无新增核心依赖。

## v0.8.1

- 父子查询贯通截断状态。暂停不完整统计与比较。
- 写后验证绑定本次事件的节点与父子链。
- 匹配比例和分类成功率采用不同字段。

## v0.8.0

- 新增默认关闭的结构化研究扩展，支持 QuickKV 模板、Markdown 采集、林迪引擎查询及旁路证据关联。
- 加固权限、统计分母、事件身份、回查及索引新鲜度。核心知识库继续使用 schema v11。
