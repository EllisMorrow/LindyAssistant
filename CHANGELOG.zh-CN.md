[English](CHANGELOG.md) · [简体中文](CHANGELOG.zh-CN.md)

# 更新日志

## v0.11.0

- **个人知识关联与运用能力增强**（跨领域、跨 Agent、纯 Python 标准库，保持 `schema v11` 与零新增强制依赖）。
- 新增按需上下文展开（`recall --id <ID...> --with-context [--max-neighbors 5] [--max-context-chars 1600]`）：继承 Logseq/Tine 纵向父级大纲（兼容 `src_line`/`src_block_id`）与 Markdown `heading_path`，返回实时鉴权 1 跳邻居（自适应 Hub 过滤），无块 UUID 大页诚实降级（`page_only_no_block_id`），支持跨条目共享邻居去重，并在 `budget` 中诚实统计 `base_chars`、`context_chars`、`returned_chars_total` 与 `context_truncated`。
- 新增极简领域知识地图与可执行思维锚点（`recall --topic <T> --nav --brief`）：分离 `knowledge_map`（`trunks`/`corrections`/`gaps`）与 `thinking_anchors`（基于已核验字段提供 `when`/`limit`/`how` 提示，排除 AI 候选推断；单次预加载关联文件）。
- 新增旁路跨来源概念关联（`<data_root>/concept_links/<graph_id>.json`）及 `link-set` / `link-list` / `link-remove` 命令：支持方向性反向视图（`rel_view`，如 `counterexample_of`、`limit_of`、`correction_of`）、双向实时鉴权、损坏或 `graph_id` 不匹配时拒绝静默覆盖，并纳入 `backup.py` 备份校验与恢复（兼容不含该目录的旧备份）。
- 新增可选、领域中立的 `priority_prefs`（支持 `item_priorities`、授权来源块直接标记、块标签、衰减父块标记、中性复核标签、限幅重排与 `manual_correction` 置顶、预截断候选池），以及按需只读的 `priority-discover` 候选标记发现（绝不自动赋权）。
- 新增保守、防 AI 自强化的结构重要性提示：通过权威可见性校验排除已撤回/过期/被替代/已撤权记录，忽略检索频率、最近访问与 `ai_candidate` 关联，并将缺少独立会话标识的 `__dialogue__` 关联保守归为单一桶。
- 收紧 `LindyAssistant/SKILL.md` 高频路由与停止条件，并新增 `LEARNING_GUIDE §13`（可观察现象线索、可选研究过程记录、六维重要性纪律及有依据的反向查漏）。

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
