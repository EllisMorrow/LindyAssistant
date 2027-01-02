[English](CHANGELOG.md) · [简体中文](CHANGELOG.zh-CN.md)

# 更新日志

## v0.14.0 *（已统一纳入 v0.13.1 修复）*

- **知识统计口径修正与任务可见性修复（`v0.13.1` 修复）**（`status`、`status --summary`、`dashboard` 与 `memory` 共用同一套只读权威口径；纯 Python 3.10+ 标准库，`schema v11` 不变，零新增强制依赖）：
  - 修复 `_safe_knowledge_counts()` 误按 `status == 'active'` 过滤而漏计全部 `status == 'candidate'` 候选知识及候选专属主题的问题。现在 `formal_excl_correction`、`correction`、`candidate` 互斥相加等于 `current_total`；`formal` 明确包含人工纠偏；旧表 `manual_corrections` 单独统计不重复计数；`needs_review`（`stale`）与历史记录（`superseded`、`withdrawn`、其他）单独列示。数据库或规则不可读时诚实返回 `available: false` 与 `stats_error`，绝不伪造 `0`。
  - 修复 `runtime_status.py` 调用 `list_checkpoints()` 时未传 `conn=` 与 `effective_rules=` 导致的合法任务误显示 `[受权限保护]` 问题，真正受限的任务继续保持脱敏；补充 `pause_reason`、`study_stage_count` 及诚实任务分桶（`active`、`paused`、`waiting_verify`、`completed`、`other`）。
  - 新增批量 SQL `_blocked_knowledge_ids()`（零 N+1 查询），按实时 `ScopeRules` 与 `catalog_state` 统一过滤统计、主题、最近条目与记忆库浏览器。
- **单文件本地只读记忆库浏览器（`v0.14.0`）**：
  - 新增 `lindy_assistant/memory_browser.py` 与 `memory [--graph G] [--out PATH] [--open] [--topic T] [--status S] [--query Q] [--before-cursor C] [--max-items 2000] [--clean-snapshots [--dry-run]]`：零服务端/零端口/零 CDN/零模型调用，动态 SHA-256 `script-src` CSP，HTML+JSON 双重转义防 XSS，四层浏览结构（统计总览与分布条、主题导航含未分类、每页 30 条分页筛选列表、详情页含条件/例外/出处/线索/已授权关联/演进链、“复制给助手的审核请求”与手动复制兜底、返回滚动位置保留与 `Escape`/`Enter`/`Space` 键盘操作）。
  - 有界三阶段 SQL 加载与稳定游标分页（`COALESCE(NULLIF(updated_at,''), created_at) DESC, knowledge_id DESC`）：先用轻量元数据算出全库精确 `counts`/`topics`，再按批只读 `max_items + 1` 条已授权正文（自动化测试覆盖 `5,200+` 条分 6 批遍历；另行合成基准实测 `10,200/10,200` 唯一零遗漏零重复），并提供 `--query` 全库授权 SQL 搜索。界面显式区分全库当前总量、当前已载入数量、当前筛选数量及批次筛选 vs 全库搜索；指向当前批次之外已授权条目的关联仅显示安全 `unloaded` 续查按钮，绝不泄露受限内容。
  - 可验证归属的快照管理：生成 HTML 内嵌绑定 `(kind, full_instance_id)` 的单向 SHA-256 `lindy-owner` 元数据。`clean_owned_snapshots()` **仅清理**当前实例精确规范文件名且归属校验通过的快照（绝不误删 `memory_backup.html` 等同名用户文件、旧版无标记快照、其他实例快照、伪造标记文件、软链或联接），支持 `--dry-run` 预览，删除前再次核对 `lstat` 签名。`write_dashboard_snapshot()` 与 `write_memory_browser()` 拒绝覆盖归属不明、旧版或其他实例的 HTML 文件。
  - 新增 `dashboard --with-memory`（生成并互链 `dashboard_<inst>.html` 与 `memory_<inst>.html`），并在 `--session-readonly` 下严格只返回文本摘要、拦截真实删除（允许 `--dry-run` 只读预览）。
  - 修正 `docs/CLI-REFERENCE*.md` 中 `recall --local-filter auto` 触发阈值描述，与实际代码一致（`SMART_MIN_CANDIDATES = 5`、`SMART_MIN_CHARS = 600` 简单规模启发式规则）。
- **控制面板易用性升级（`v0.14.0`）**：
  - 6 栏响应式 KPI 卡片、分布堆叠条、最近记忆概览、本地可读时间格式、独立“记忆库”入口卡片、中文优先的模型/工具名称与折叠技术详情、任务分桶与 `pause_reason` 展示，以及调用表按需显示 `本地Tokens` 列。
  - 仅在用户私有的本地 HTML 面板中显示完整真实路径（`data_root_full`、`cache_root_full`）并提供“复制路径”按钮；聊天摘要（`status --summary`）与复制的诊断文本继续脱敏。

## v0.13.0

- **多知识库隔离、完整读取、可选本地模型协作与本地控制面板**（纯 Python 3.10+ 标准库，保持 `schema v11`、`REL_INDEX_VERSION=1` 与零新增强制依赖，现有知识库无需迁移或强制重扫）。
- **多知识库切换与隔离守卫**：新增 `vault-list` / `vault-show` / `vault-add` / `vault-init` / `vault-remove`、进程级 `LINDY_DATA_ROOT` 及全局 `--vault`（自动启用 `--no-create`）、`--expect-instance`（`LINDY_EXPECT_INSTANCE`）、`--no-create` 与 `--session-readonly`（`LINDY_SESSION_RO`）。未知别名严格失败不回退默认库，`vault-init` 拒绝非空目录与原始笔记目录，解析软链/联接拦截 `cache_root` 冲突与嵌套；只读模式封口全部写入口（含备份导出、LLM 配置、调用记录开关与结构化扩展写操作）并强制只读读取。*（注：多窗口强隔离需由宿主按窗口传入 `--vault` 或 `LINDY_DATA_ROOT`。）*
- **完整读取、虚拟概念页与低 Token 告警折叠**：基于 `refs.target_norm` 实现游标分页虚拟概念反链查询（零 Tine 依赖；可跳过前 120+ 受限引用找到后方合法结果，联合校验 `decoded_norm`/`stem_norm`/`rel_noext_norm`/`aliases`，`[[excluded]]` 先脱敏后截断，字符截断后同步更新计数与 `next_offset`）；新增 `read --block-id <UUID>` 定向读取授权块子树（无 `--page` 时对受限 UUID 统一返回 `not_found`）；`study-frontier` 支持虚拟概念展开；大纲附加 `unexpanded_block_refs_count` 与 `collapsed_blocks_count`；`summarize_warnings()` 自动折叠重复告警（保留 `truncated:` 并提供 `--all-warnings`）。
- **Tine CLI 适配器加固**：新增 `tine.cli/1` 契约解析（`parse_page_show_result`、`parse_block_show_result`、`parse_refs_result`）、分层能力探测（`--version` + `doctor` + 轻量 `refs` 兜底，不杀桌面端进程）、拦截前导 `-` 参数、修复空文本回退，并在全部 `read` 分支透传 `source_status`。
- **可选、默认关闭、仅限回环的本地模型辅助**：新增 `lindy_assistant/local_llm.py`（`llm-status|configure|mode|enable|disable|remove|probe|rerank|classify`），支持 `off` / `on_demand` / `smart` 三档、DNS 校验本机回环（禁 URL `userinfo`/代理/重定向、响应限 `2 MiB`）、仅存 `api_key_env`、有界分批零静默截断、区分 `selection_only` 与 `complete|partial|failed`、按实例冷却熔断及端到端 `recall --cards --local-filter [off|auto|on]`（全量候选正文留在本地进程内，保护 `manual_correction` 与尾部未送审条目，简单/小池自动跳过，故障不拖垮 BGE-M3 与关键词结果）。
- **统一运行状态、可选调用记录与单文件 HTML 控制面板**：新增 `runtime_status.py`（`status --summary` 与默认关闭的 `runtime-calls`，上限 200 条脱敏元数据、零查询/正文/密钥记录）与 `dashboard.py`（`dashboard [--out] [--open] [--deep] [--text]`），生成约 `37 KB` 零服务端/零 CDN 单文件双语深浅色快照（动态 SHA-256 `script-src` CSP、HTML+JSON 双重转义防 XSS、悬空软链/父级联接/仓库/只读拒写、自然语言中文枚举与手动复制兜底）。
- **双语功能全景**：新增共享数据源 `docs/feature_overview.json`、`docs/FEATURE-OVERVIEW.md` / `.zh-CN.md`、README 入口及官网 `#features` 模块。

## v0.12.0

- **深度学习、诚实缺口检查与依赖精准保护**（统一纳入 `v0.11.1` 安全修复；纯 Python 3.10+ 标准库，保持 `schema v11` 与零新增强制依赖）。
- 新增纯只读 `study-frontier`（含 `--check` 完成前门禁）：支持四面发现（页内链接/嵌入、块引用/嵌入与 `dependencies`、反链/`#tag`、按需 `--include-mentions`）、普通 Markdown 同目录降级、`__dialogue__` 对话经验纳入、短目录 `nav_entry` 透传、CamelCase/缩略词分词，并将 `read-batch --discover-depth` 扩展为 `{0,1,2,3}`（默认 `0`）。
- 消除截断导致的虚假完成：显式输出 `stop_reasons`（`depth_cap`、`branch_cap`、`visit_cap`、`hub_throttled`、`output_budget`、`pagination_has_more`）与已授权 `boundary_pages` 支持分阶段突破单次 `max_hops=15`；新增 `discovered_authorized_pages`（兼容 `visited_authorized_pages`）与 `no_read_record` 诚实表述，固定 `understanding: "unverified_by_program"`。
- 改为结构化优先的 `case_evidence_status`（`linked | partial | keyword_hint_only | unknown | not_required`），优先读取 `knowledge_sources.role=case` 与指向 `active` 条目的 `concept_links`；历史 `independent_primary_partial_page` 仅在确实缺少条件/例外、存在 `unverified_notes` 或阅读/展开不完整时阻塞阶段完成。
- 扩展检查点（`task-save`）可选向后兼容字段 `study_stage`、`frontier_remaining`（上限 60）与 `pause_reason`：拒绝非法阶段枚举、新增完成页自动剔除旧 `pending_pages`/`frontier_remaining`、`--status completed` 自动清空旧 `pause_reason`，并在 `study-frontier --task-id` 时核验 `graph_id` 一致性。
- **纳入 `v0.11.1` 依赖精准化与隐私修复**：`collect_forward_content_deps` 仅检查实际被引用块的子树（避免无关兄弟块连带拦截，同时继续拦截被引用块子树与整页嵌入内的受限内容），复用 `PageIndex` 支持嵌套子目录、逐级校验父目录软链/联接、对重复/大小写碰撞 `block_id` 失败封闭、`exclude`/`catalog_only`/`missing` 依赖名统一脱敏为 `[restricted]`、失败时输出匿名固定枚举 `dep_diag`，并对 `task-save` 即时返回应用实时脱敏。
- **性能与只读 URI 修复**：补齐 `AND resolved_page_key != ''` 命中 partial index `idx_rel_refs_dst` 并复用 `_CompiledRules`（补齐 `core_prefixes`）；在单机 10,500 页 / 35,000 引用匿名合成基准中耗时从约 `1,681 ms` 降至约 `78 ms`（峰值 `0.85 MB`）。将 `__main__.py`、`prep.py`、`semantic.py` 中剩余 `file:` 只读 SQLite URI 统一改为 `.as_uri()`，安全兼容空格、中文、`#`、`%` 路径。
- 修复 `read-batch --mode focused --query` 在普通 ATX `#`/`##` Markdown 未命中时返回空 `outline: []` 的问题，并在 `build_read_relation_hints` 按需附带最多 3 条已授权 `backlinks_sample`/`tag_refs_sample`。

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
