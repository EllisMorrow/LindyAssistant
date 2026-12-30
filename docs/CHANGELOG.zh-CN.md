[English](CHANGELOG.md) · [简体中文](CHANGELOG.zh-CN.md)

# 变更记录（CHANGELOG）

> 本仓库为林迪助手第一代完整基线的干净起点；以下保留面向用户与维护者的核心版本摘要与数据库 schema 兼容性说明。

## v0.9.0 — 长期知识演变、学习边界与经验导航（schema 保持 `v11` / `REL_INDEX_VERSION=1`）

### 变更摘要

- **主题语义导航与三层学习边界（`lindy_assistant/evolution.py`）**：`recall --nav` / `--overview --topic <T>` 将已授权条目聚合为演变链族（多分支保持中立计数）、`map` 锚点、同源分组与独立条目；概要与标题重复时自动省略；补齐真实 `checkpoint_pending_overlap`、部分/陈旧页与已追踪图片证据；`scope_completeness` 保持 `"unknown"`、`understanding.status` 固定为 `"unverified_by_program"`。仅在本图谱启用 `structured_research` 时附带只读 `structured_evidence` 摘要。
- **有界多步演变追溯**：`recall --id <ID...> --trace-chain [--max-hops 10]` 沿 `supersedes_id` 做防环双向 BFS，逐节点实时鉴权，遇受限节点静默停止（零侧信道截断标志），区分 `queried`、`chain_tail` 与 `date_basis: "record_updated_not_event_time"`。
- **独立历史回查**：`recall --include-superseded` 在独立 `superseded` 分区只读返回已授权的 `status='superseded'` 历史记录（`history_role: "superseded_not_current"`），复用无冲突短 ID，绝不混入现行知识或自动复活。
- **QuickKV 数据目录隔离强校验（`adapters/quickkv.py`、`structured/quickkv_client.py`、`tools.py`、`__main__.py`）**：修复部分 QuickKV 只读调用（`qkv-search`、`tool-status --deep` 及 `_run_qkv_ro` 占位符/缺失/损坏配置路径）未遵守显式数据目录、可能查询到非预期活动实例的问题。强校验绝对路径与目录存在性、强制 `QKV_READ_ONLY=1`、校验响应 `profile.root`，同时兼容未配置隔离目录的合法桌面使用方式。
- **可靠性与测试**：修复跨主题 `read_coverage_pages_known`、`complete: false` 与过期 `primary_fp` 检测、`--trace-chain` 前缀碰撞以及 `related_topics` SQL 约束。新增 `tests/test_evolution_nav_boundary.py`（全量共 **`61`** 套隔离合成测试）。数据库 schema 保持 `v11`，无新增核心依赖。

## v0.8.1 — 结构化研究截断与事件层级校验（schema 保持 `v11` / `REL_INDEX_VERSION=1`）

- 父子查询贯通截断状态，暂停不完整统计与比较。
- 写后验证绑定本次事件的节点与父子链。
- 匹配比例和分类成功率采用不同字段。

## v0.8.0 — 可选结构化研究扩展（schema 保持 `v11` / `REL_INDEX_VERSION=1`）

- 新增默认关闭的结构化研究扩展，支持 QuickKV 模板、Markdown 采集、林迪引擎查询及旁路证据关联。

## v0.7.1 — 跨平台原生目录、Unicode 归一化与三平台自动化 CI（schema 保持 `v11` / `REL_INDEX_VERSION=1`）

### 变更摘要

- **原生系统标准目录（`lindy_assistant/paths.py`、`lindy_assistant/semantic.py`）**：Windows 100% 保持 `%APPDATA%` / `%LOCALAPPDATA%` 不变；macOS 自动使用 `~/Library/Application Support` 与 `~/Library/Caches`，Linux 自动遵循 XDG 规范（数据、缓存、配置、`--trial` 与可选模型目录）。若 POSIX 上显式存在旧 `APPDATA` 知识库则优先沿用，避免升级误建空库。
- **POSIX 加固（`lindy_assistant/locator.py`、`lindy_assistant/semantic_worker.py`、`scripts/setup_check.py`）**：`PageIndex.resolve()` 补齐 macOS NFD 文件名的 NFC 归一化回退；语义 Worker key 改为 `os.path.normcase`（保留 POSIX 大小写敏感）并在 `AF_UNIX` 绑定后加 `0o600` 权限；`setup_check.py` 扩展检测全部 4 个客户端并提供平台化修复提示。
- **三平台自动化 CI 与测试卫生**：新增 `.github/workflows/ci.yml`（Ubuntu `3.10`/`3.13`、Windows `3.10`/`3.13`、macOS Apple Silicon `3.12` — **5 个 runner 全部 `56/56 PASS`**）与仅手动触发的 `.github/workflows/semantic-verify-manual.yml`（常规 CI 绝不下载大模型）。新增 `tests/test_cross_platform_v071.py`，修复 `check_i18n_docs.py` 行内代码扫链误报，统一 `test_final_patch_v0334.py` LF 测试夹具与精确标题断言。
- **文案同步**：去掉中英文官网与 README 中的“10 秒”时间承诺，改为“免费试用示例”/“Try the free demo”；补充诚实 OS 支持矩阵与 CI 状态徽章。`state.db` schema 保持 `v11` 无需迁移。

## v0.7.0 — 统一文件准入、多软件目录卫生治理与 `evidence_pack`（schema 保持 `v11` / `REL_INDEX_VERSION=1`）

### 变更摘要

- **文件准入唯一真源（`lindy_assistant/admission.py`）**：彻底修复 `locator.py`（旧 `os.walk` 无过滤）与 `md_parse.py`（`os.scandir` 过滤）的范围不一致问题；严格区分文件系统准入、发现级元数据、结构索引、AI 正文阅读与知识来源资格五层边界。
- **进入目录前剪枝已确认内部目录**：默认跳过 `.git`/`.obsidian`（含自定义 `obsidian_config_dir`）/`.trash`/`.sync`/`.stfolder`/`.stversions`/`.vscode`/`.idea`/`.venv`/`__pycache__`/`node_modules`/`$RECYCLE.BIN`/`System Volume Information`、已确认 Logseq/Tine 内部目录（`logseq/bak`/`recycle`/`.recycle`/`version-files`/`.tine-trash`），以及库根以下点前缀目录和隐藏 `.md` 文件（取消 `.well-known` 特例；库根目录本身以点开头仍可用，文件名中间带点正常保留）。绝不误排 `archive/` 或含“备份/旧版”字样的合法笔记。
- **疑似问题审阅、缓存自动失效与 Tine 回退防护**：新增纯只读 `scan --preview [--details]`（零写入、零 `exclude` 泄露），上报疑似备份目录、嵌套库、AI 导出/派生目录（`knowledge/`）、冲突副本、临时文件、Windows 云盘占位（不触发下载）、硬链接与伪装二进制 `.md`。`PageIndex` 缓存（升至 `version=2`）与关系索引策略哈希均纳入 `admission_hash`，规则变化自动失效重建。Tine 外部回退经 `is_page_name_admitted()` 拦截被禁路径。支持 `config.json` 中可选 `admission_prefs[graph_id]`（`keep_dirs` 绝不可覆盖 `.git`、软链、越界或 `ScopeRules.exclude`）。
- **紧凑 `evidence_pack`**：`read-batch` 零额外查询输出 `manual_corrections`、`existing_items` 与 `stale_items` 汇总。
- **首页定位与传播优化**：将差异对比改为“通用 Agent 记忆工具的常见重点 vs. 林迪助手的设计重点”，不点名竞品、不做绝对化宣传，同步更新传播文案。
- **新增验收测试**：新增 `tests/test_v070_admission.py`（全量共 **`55`** 套隔离合成测试）。`state.db` schema 保持 `v11` 无需迁移。

## v0.6.1 — 研究准备可靠性加固与首页价值表达收尾（schema 保持 `v11` / `REL_INDEX_VERSION=1`）

### 变更摘要

- **修复 `v0.6.0` 增量研究准备中的 5 项真实可靠性缺口（`lindy_assistant/prep.py`、`lindy_assistant/__main__.py`）**：
  - **新窗口 `unchanged_skip` 保护**：未提炼已有知识的缓存跳过显式附带 `skip_warning`；记录规范化 `goal_hash`，更换 `--goal` 或 `--query` 自动重读（`goal_changed_reread`）。
  - **敏感修改与图文关系复核提醒**：局部修改涉及否定/纠正、条件/例外、数字/单位/日期或已有知识时，显式返回 `recheck_required: true` 及 `sensitive_signals`；图片文件未变但周边正文变更时，显式返回 `reverify_image_relation: true`。
  - **共享块父级语境保留**：`shared_blocks[uuid]` 附带 `usage_contexts` 记录各引用页的父级/当前行上下文，避免不同语境含义混为一谈。
  - **撤权缓存即时清理**：权限收窄/撤权/删除后，下次非只读调用立即从 `read_coverage_<graph_id>.json` 移除对应条目。
  - **显式控制参数**：`read-batch` 新增 `--goal <TEXT>`、`--force-full` 与只读 `--coverage-status`。
- **首页重构与图片优化**：中英文 README 突出“海量笔记 vs 有限上下文”与渐进式学习价值，直接展示 **Level 1–6** 长期能力路线（与 L0–L3 召回层级严格区分），补充全部能力边界声明，并将 4 张 README 配图优化为清晰紧凑的 `1280×720` q82（体积缩小约 45%）。（已定位 GitHub 间歇不显示图片系 `raw.githubusercontent.com` 返回 HTTP `503 Backend.max_conn reached`，非图片过大或格式损坏。）
- **`state.db` schema 保持 `v11` 无需迁移**。全量 **`54`** 套隔离合成测试通过。

## v0.6.0 — 跳过 Logseq 内部备份快照、统一研究准备与 Token 成本优化（schema 保持 `v11` / `REL_INDEX_VERSION=1`）

### 变更摘要

- **修复 Logseq 内部备份快照引发的虚假歧义（`lindy_assistant/md_parse.py`）**：`walk_vault_files()` 在建档、主键消歧与冲突检测前跳过 `logseq/bak`、`logseq/recycle`、`logseq/version-files` 内部目录，彻底消除旧快照造成的虚假 `page_ambiguous` 与 `alias_ambiguous` 碰撞。
- **纯标准库研究材料准备与纯哈希增量覆盖（`lindy_assistant/prep.py`，增强 `read-batch`）**：保持默认 `--mode raw` 完全向后兼容，新增可选 `--mode overview|focused|deep|incremental`、`--query`、`--expand`（跨批去重共享 `((uuid))` 至 `shared_blocks`）、`--resolve-aliases`（合并多别名重复请求且绝不扩大正文权限）、`--discover-depth 1`、`--max-pages`、`--max-chars`/`--cursor`（尊重代码块、表格与列表子树的边界安全分页）、`--compact` 与 `--read-only`。`<cache_root>/read_coverage_<graph_id>.json` **仅保存纯哈希指纹**（零原文缓存、撤权即清理，修改超 40% 或锚点剧变自动回退全文）。内置实时 `image_status`（`verified_unchanged`/`changed_recheck`/`unverified`/`missing`）与已有知识汇总。
- **单次接手、紧凑输出与精简 `SKILL.md`**：新增 `resume --mode daily --with-handoff [--query <Q>]`（单次只读合并 `env` + `resume` + 最新 `active_task` + 可选召回）；`read` 升级边界安全分页（`next_offset`）与 `image_status`；`read` 与 `index-query` 新增 `--compact`。常驻 `LindyAssistant/SKILL.md` 由 `11,063` 精简至 `7,616` 字符（`-31.2%`，保留全部安全护栏），中英文 `LEARNING_GUIDE` 顶部增加章节按需跳转索引。
- **12 场景受控合成对照（`v0.5.1 → v0.6.0`，零 LLM/语义）**：5 篇深读调用 `8 → 1`（返回字符 `-60.9%`，耗时 `1,717 → 256 ms`）、20 篇批量 `3 → 1`（返回字符 `-29.9%`）、新窗口接手 `5 → 1`（返回字符 `-62.5%`，耗时 `1,102 → 216 ms`）、50 节长笔记局部单节修改 `7,786 → 869` 字符（`-88.8%`）。`state.db` schema 保持 `v11` 无需迁移。
- **新增验收测试**：新增 `tests/test_v060_research_prep.py`（`16/16` 项通过；全量共 **`54`** 套合成隔离测试）。

## v0.5.1 — 关系索引独立授权、主动 `read` 提示与 40–60 倍增量维护提速（schema 保持 `v11` / `REL_INDEX_VERSION=1`）

### 变更摘要

- **解除 `v0.5.0` 建档权限与 AI 正文权限循环耦合**：新增显式可选 `RelationIndexPolicy` 与 `index-auth` 子命令（CLI 共 `48` 个子命令）。所有新增授权（`allow_non_excluded_index`、`expose_indexed_metadata`）默认 **`false`**。显式启用后，默认未列出的非排除页面可在本地建立 `metadata`/`structure` 关系索引以发现别名、标签、反链与空页真实归属——而 AI 正文阅读（`read`/`ingest`/`query_block_context`/`query_unlinked_mentions`）仍严格锁定在 `ScopeRules` 内，`exclude` 绝对优先，显式 `rules.catalog_only_pages` 绝不被覆盖。
- **元数据最小化与独立审计修复**：`body_allowed=false` 页面不存储或返回摘要、`heading_path`、`display_text`、`sub_target` 或自定义 `page_props`。修复独立审计全部 4 项 `MEDIUM` 缺陷：`query_insights.unresolved_refs` 过滤未授权及 `exclude` 目标；`index-auth --mode catalog` 立即剥离并 `VACUUM` 派生库且阻断元数据暴露；`maybe_auto_refresh_relation_index` 重载实时持久化策略/规则（防陈旧快照回填）并捕获 `LockBusyError`；`index-auth --show` 在 `rules_unreadable` 下 fail-closed。同步加固严格布尔解析、`vault_format` 策略哈希、锁保护 `purge_relation_index`、防抖冷却、软链目录 `exclude_prefixes` 告警过滤及 `query_target_overview` N+1 权限缓存。
- **主动 `read` 关系提示**：`read` 在命中（含空页/短桩/仅属性页）与 `not_found` 时自动附带紧凑 `relation_hints`（`is_empty`、`is_stub`、`has_alias_owners`、`has_group_peers`、`has_backlinks`、`has_tagged_blocks`、`ambiguous`、`related_unread_count`、`alias_owners`），不擅自读取未授权正文或合并身份。
- **增量维护提速 40–60 倍**：以递归 `os.scandir()` + 缓存 `stat()` 替换逐文件 `Path.resolve()`/`stat()`（保留 NTFS Junction/软链拦截），引入 `O(1)` `_CompiledRules` 集合消除 `O(N²)` 列表扫描，无变化快路径跳过全局重算。新增带冷却期的 `maybe_auto_refresh_relation_index`（`--read-only`、CLI `--rules` 收窄及未建档/`catalog` 模式下严格跳过）。
- **根治版本断言硬编码**：`tests/test_p3_0.py` 改为直接校验 `doctor.version == __version__`（SemVer 格式）。
- **13,000 页分层合成基准**（`tests/test_v051_decoupled_index.py`，50 篇正文授权 / 12,950 篇发现级索引，Windows，零 LLM/语义）：`first_build_ms=21760.2`、`noop_scan_ms=439.8`（较 `17630.0` 快 **~40 倍**；空闲复测 `298.9 ms`）、`single_edit_ms=637.8`（较 `17767.6` 快 **~28 倍**）、`query_alias_ms=16.95`、`query_tag_ms=8.72`、`db_mb=7.62`。
- **新增验收测试**：新增 `tests/test_v051_decoupled_index.py`（`21/21` 项通过；全量共 **`53`** 套合成隔离测试）。`state.db` schema 保持 `v11` 无需迁移。

## v0.5.0 — 多格式知识库原生理解与本地可重建关系索引（schema 保持 `v11` / `REL_INDEX_VERSION=1`）

### 变更摘要

- **纯标准库多格式 Markdown 解析器（`lindy_assistant/md_parse.py`）**：原生识别 `logseq`（文件版）、`tine`、`obsidian`（v1.9+ 复数 YAML `aliases`/`tags`）、`markdown` 与 `mixed` 知识库；显式拒绝纯数据库版 Logseq（`logseq_db_unsupported`）。支持中英文逗号属性拆分（保护引号与 `[[...]]`）、UTF-8 BOM 剥离、Tab 缩进属性与代码块、GFM 表格转义管道符（`\|`）、多行 HTML 注释屏蔽、CommonMark §4.5/§4.7/§6.3 代码屏蔽、带行尾注释的 YAML 流式列表、嵌套标签、块 UUID / Obsidian `^block-id`、嵌入、附件定位与角色提示。
- **本地可重建 SQLite 关系索引（`lindy_assistant/relation_index.py`）**：独立存放在仓库外 `<cache_root>/relations_<graph_id>.sqlite`（WAL、500 文件分批提交、600s 锁超时、扫描期 `(mtime_ns, size_bytes)` 并发防抖、零 LLM、零语义模型调用）。提供 `catalog`（默认，仅文件名）、`metadata`（仅头部）与 `structure`（完整语法图）三档显式授权模式。
- **隐私与权限隔离加固（经独立安全审计与 25 项回归验证）**：
  - `exclude` 文件在碰撞检测、主键消歧与告警之前过滤（消除碰撞/数量侧信道，移除 `excluded_skipped`）。
  - `catalog_only` 页面绝不读取文件头，也不落盘 `page_props`、`aliases` 或 `tags`。
  - `_page_visible_for_rules` 在 `page_key` 与 `stem` 双维度强制最严格合并（显式 `catalog_only_pages` 与未列子路径绝不因 stem 匹配而隐式提权）。
  - `resolve_target_in_index` 改为基于索引的 `O(连通分量)` 实时 BFS，严格限定在当前 `can_read_body` 页面内计算传递别名组（杜绝借道 `exclude`/`catalog_only` 桥接或泄露别名）。
  - `get_relation_index_status` 与 `status` 按实时规则过滤统计计数（`rules_unreadable` 默认拒绝）；`query_unlinked_mentions` 补充软链/越界校验并屏蔽头部、代码块、行内代码、URL、双链/嵌入、标签与 HTML 注释。
  - SQLite `?mode=ro` URI 统一改用 `Path.as_uri()`（兼容含 `#`、`?`、`%` 与空格路径），并修复了锁定范围内递归重建导致自锁的问题，支持文件中部损坏自动重建恢复。
- **新增 4 个 CLI 子命令（共 `47` 个）**：`index-build`、`index-status`、`index-query`、`index-prefer`。`status` 新增只读 `relation_index` 摘要；`read` 在 `not_found` 时只读附带 `alias_matches` 提示。
- **`state.db` schema 保持 `v11` 不变**：完全兼容 `v0.4.1` 知识可靠性不变量。
- **13,000 页合成基准**（`tests/test_v050_relation_index.py`，Windows，零 LLM/语义）：`first_build_ms=22912.3`、`noop_scan_ms=17630.0`、`single_edit_ms=17767.6`（`processed=1`）、`query_alias_ms=15.83`、`query_tag_ms=5.96`、`db_mb=9.3`。
- **新增回归测试**：新增 `tests/test_v050_relation_index.py`（`25/25` 项通过；全量共 **`52`** 套合成隔离测试）。

## v0.4.1 — 长期知识可靠性与生命周期专项修复（schema 保持 `v11` / `FTS_INDEX_VERSION="4"`）

### 变更摘要

- **消除扩大授权引发的误失效级联与往复抖动**：`scan` 现载入 `primary_fingerprint`，严格区分 `newly_authorized_pages`（`catalog_only` → 已授权）、`primary_changed`（真实主文变更，或历史 `primary_fingerprint` 缺失时安全保守判定）与 `expanded_only_changed`（主文校验未变、仅展开复合指纹重算或从 `NULL` 补齐）。反向依赖 `stale` 传播仅由真实 `primary_changed` 触发，彻底消除跨轮扫描往复清空指纹（ping-pong）问题。
- **按证据范围精确失效与可见性统一**：`invalidate_knowledge_for_pages(..., restricted=False)` 支持 `primary_changed_pages` / `expanded_changed_pages` 精确判断，不再将 `superseded` 覆盖为 `stale`；当 `primary_only` / `independent_primary_partial_page` 条目的显式主文/佐证指纹仍与页面 `primary_fingerprint` 精确一致时保持有效。抽离统一 `_source_row_fresh_for_item` 供 `check_knowledge_visibility`、召回、L0 目录、短 ID 消歧与替代关系复用（不放松 `exclude`/`catalog_only`/`reference`/`read_failed` 及图片证据检查）。
- **显式持久化 `primary_only` 语义（零 schema 变更）**：`ingest_l2_item` 在 `primary_only=True`（非 `independent_primary_evidence`）时写入 `evidence_scope="primary_only"`；不对历史 `"full"` 条目做猜测。
- **封堵语义向量陈旧结果泄漏**：`compute_semantic_allowed_ids` 改为 `require_fresh_sources=True, allow_stale_status=False`，确保未核验的过期/读取失败非纠正条目不再混入语义检索。
- **临时缺失文件恢复更准确**：文件失而复得且主文 `primary_fingerprint` 精确一致时，允许恢复仍有效的 `primary_only` 候选条目（永不恢复 `superseded`/`withdrawn`/`isolated`，永不自动升格 `candidate` → `active`）。
- **`scan` 新增非破坏性诊断字段**：增加 `newly_authorized_count`、`expansion_updated_count`、`expansion_updated_pages`（最多 50 项）。
- **Skill 与学习指南优化**：精简优化 `LindyAssistant/SKILL.md`、`LEARNING_GUIDE.md` 与 `LEARNING_GUIDE.zh-CN.md`，增强授权范围内自主安排学习顺序、区分目录/空链/未授权页、保留观点冲突与时间背景，以及面向用户的自然汇报体验。
- **新增回归测试**：新增 `tests/test_knowledge_reliability_v041.py`（`13/13` 项通过；全量共 **`51`** 套合成隔离测试）。数据库 schema 保持 `v11` 无需迁移。

## v0.4.0 — 国际化与全球开源发布（schema `v11` / `FTS_INDEX_VERSION="4"`）

### 变更摘要

- **英文默认与完整双语文档体系**：全仓升级为英文主文档 `*.md` + 简体中文对应文档 `*.zh-CN.md`（共 54 份 Markdown / 22 对双语文档），新增术语表 [GLOSSARY-AND-I18N.md](GLOSSARY-AND-I18N.md) 与纯标准库校验脚本 `scripts/check_i18n_docs.py`。
- **轻量 CLI 国际化与安装器**：新增纯标准库 `lindy_assistant/i18n.py` 与全局 `--lang` 参数（JSON API 字段零破坏），新增跨平台安装脚本 `scripts/install.py` / `install.ps1` / `install.sh` 及英文园艺沙盒 `examples/demo_garden_en/`。
- **英文核心 `SKILL.md` 与视觉素材**：`LindyAssistant/SKILL.md` 升级符合 `agentskills.io` 规范（中英双语触发），集成 `docs/assets/` 双语主图、动图与 Social Preview。

## v0.3.37 — 第二代产品化收尾：免维护自动增量索引、镜像源核验与提醒冷却（schema 保持 `v11` / `FTS_INDEX_VERSION="4"`）

### 变更摘要

- **免维护自动增量语义同步**：`recall --cards --semantic auto|on` 在检索前调用 `ensure_semantic_index_synced(..., max_items_per_sync=16)`——已新鲜时纯 SQLite <2 ms 短路（零模型加载）；仅撤回/删除时纯 SQLite 立即清理（零模型加载）；新增/修订/纠正/模型切换时自动按批增量编码并立即可检索；大批量返回 `budget.semantic_sync.partial=true` 与 `remaining_items` 且不影响 FTS5。
- **模型权重与 Git 仓库彻底分离**：`.gitignore` 与 `scripts/privacy_check.py` 新增阻断 `*.onnx`/`*.gguf`/`*.safetensors`/`*.pt`/`*.pth`/`*.ckpt`/`*.part`、`.venv/`、`models/`、`runtime/`、`semantic_vectors_*.sqlite*` 及 `.worker_*` 文件。
- **下载源实测核验与安全下载加固**：`MODEL_DOWNLOAD_SOURCES` 仅收录实测文件精确一致源（官方：`huggingface`；国内镜像：`modelscope` 5/5 完整 64 位 SHA-256 一致、`hf-mirror` 5/5 字节一致；明确排除不匹配的 `onnx-community/bge-m3-ONNX` 及不可用候选）。`install_model` 新增 `--source`、失败重试、HTTP 206 `.part` 断点续传、固定 SHA-256 原子替换及已安装校验短路。
- **授权与礼貌提醒冷却机制**：`status`/`resume`/`semantic-status` 只读返回 `install_prompt`（默认 7 天冷却，绝不联网、绝不阻塞任务）；`semantic-decline` 新增 `--snooze-days <N>`。
- **新增回归测试**：`tests/test_semantic_productization.py`（全量共 **`49`** 套脱敏合成测试）。
- **开源发布收口（召回优先 + `resume` 修复 + `GPL-3.0-only`）**：
  - 修复 `recall --cards` 混合 RRF 截断顺序缺陷（先按真实 RRF 排名再应用 `limit`/`max_chars`），新增温和相对尾部裁剪（`anchor_score=0.65`, `max_drop=0.12`，绝不抬高全局 `0.50` 阈值，绝不裁剪关键词命中项），`--explain` 下将低分纯语义项标为 `semantic_weak`。
  - 修复 `resume --mode daily` 受限历史检查点挤爆 1,800 字符预算问题（紧凑受限标志 + 两阶段公平保底裁剪，优先保留体系地图与近期修订）。
  - 澄清 `semantic-status` 输出：`host_deps`/`host_deps_ok`/`runtime_source`/`runtime_ready`/`runtime_note` 消除宿主无 ML 依赖但隔离 venv 已就绪时的误导提示。
  - 新增官方 `LICENSE`（`GPL-3.0-only`）、`THIRD_PARTY_NOTICES.md`，更新 `README.md`、`DECISIONS.md`（`D-025`）与 `docs/OPEN-SOURCE-READINESS.md`。

## v0.3.36 — 第二代检索增强与可选离线语义混合召回（schema 保持 `v11` / `FTS_INDEX_VERSION="4"`）

### 变更摘要

- **WP1 收口（零 schema 变更）**：
  - `search_index.py`：从 `_STAGE_C_STOP_BIGRAMS` 移除否定/顺序/比较/量词（`不能`/`不要`/`不是`/`没有`/`不会`/`之前`/`之后`/`不同`/`一样`/`太多`/`太少` 等），避免长句回退抹除关键逻辑方向（经回归与无关常识题验证零误命中反弹）。
  - `cues.py` / `__main__.py`：`ingest`/`correct` 实质修订导致既有活跃线索失效时返回 `stale_cues`（`stale_count`、`knowledge_id`、`cue_refresh_recommended: true`），不静默复用旧线索。
  - `LEARNING_GUIDE.md`：移除无来源 `--dialogue-source` 全局导航建议，全局概览统一指向动态只读 `resume`。
- **WP4 动态概览、`state_token` 与单跳结构关系**：
  - 新增纯标准库 `lindy_assistant/resume.py` 及 `resume --mode daily|deep` CLI 子命令（`mode=ro`、零扫盘、零模型）：计算实时可见 `state_token`（16 位哈希，可检测同数量原地修订与撤回替换）并输出权限安全概览。
  - L2 `recall --compact --id` 返回 `rel` 单跳结构关系，L1 `recall --cards` 返回权限安全的 `f.corr` / `f.sup_by` / `f.ss` 计数标志（并精确收敛 `budget.returned_chars` 至最终 JSON 长度）。**明确边界**：仅覆盖 4 类结构关系（`manual_correction`、`superseded_by`、`same_source_non_independent`、`supersedes`），**不含**跨条目独立决定性反例关系。
- **WP2 / WP3 可选离线语义引擎与按需驻留 Worker**：
  - 新增 `lindy_assistant/semantic.py` 与 `lindy_assistant/semantic_worker.py`（核心默认仍纯标准库零依赖；不依赖 Caelune；严禁隐式自动下载）。
  - 默认推荐 `Xenova/bge-m3` INT8 ONNX（另支持 `Xenova/multilingual-e5-base` INT8 ONNX），固定完整 64 位 SHA-256 校验，兼容 `tokenizers 1.0+` 与 `0.x`，结构感知分块保留尾部条件/例外，派生向量库独立存放于 `<cache_root>/semantic_vectors_<graph_id>.sqlite`，`recall --cards --semantic auto` 执行实时权限预过滤后的 FTS5 + 向量 RRF（`k=60`）融合。
  - 按需无状态驻留 Worker：纯标准库 `AF_PIPE`（Windows 命名管道）/ `AF_UNIX` + 随机 `authkey`，无网络端口、无系统服务、无自启、不缓存正文/规则；默认闲置 30 分钟自动释放（仅有效推理完成重置），支持 `idle_minutes=0` 即用即放及手动 `semantic-unload`。
  - 修复隔离 `.venv` 下 `semantic-rebuild` 及 `idle_minutes=0` 跨进程编码路径（统一走 `encode_passages_smart`/`encode_queries_smart`）。
  - 安全与可靠性加固：`semantic_worker` 移除 CLI `--authkey` 参数改走 `stdin` 管道交接（POSIX 状态文件 `0o600`）；`get_semantic_status` 校验 `runtime_python` 存在性；`search_semantic_vectors` 校验逐条 `fact_hash` 以跳过陈旧派生向量。
  - 新增 10 个语义管理子命令（CLI 共 `43` 个子命令）：`semantic-status`/`semantic-decline`/`semantic-install`/`semantic-import`/`semantic-verify`/`semantic-switch`/`semantic-rebuild`/`semantic-remove`/`semantic-idle`/`semantic-unload`。
- **新增回归测试**：`tests/test_gen2_wp1_wp4_semantic.py`（全量共 `48` 套脱敏合成测试，schema 保持 `v11` 无需迁移）。

## v0.3.35 — 第二阶段：低成本认知继承与检索/检查点规范强化（schema 保持 `v11` / `FTS_INDEX_VERSION="4"`）

### 变更摘要

- **`recall --cards` 暴露版本号 `r`**：L1 索引卡新增 `r` 字段（约 6 字节/卡），跨 Agent 仅凭 L1 即可低成本识别同数量原地修订与例外补充。
- **Stage-C 长句回退过滤无实义虚词二元组**：在 `search_index.py` 新增小型领域无关的 `_STAGE_C_STOP_BIGRAMS`（仅作用于 `n >= 7` 长句宽松回退，不影响精确检索与短词），消除无关长问句与口语型 `phenomenon_cue` 间的虚词二元组误碰撞。
- **Skill 与学习指南固化**：
  - `LindyAssistant/SKILL.md`：明确日常正式模式默认不传 `--data-root`/`--trial`、`--topic` 为精确匹配、事件触发式长上下文恢复、检查点字段契约、以及实质修订后按需刷新 `stale` 线索。
  - `LindyAssistant/LEARNING_GUIDE.md`：新增第 10 节（触发式认知导航 `map` 写法与撤权连坐权衡、`phenomenon_cue` 短语纪律与 `stale` 刷新、专家判断深化清单、检查点字段契约与 `primary_fingerprint` 提醒）。
  - `docs/CLI-REFERENCE.md`：对齐 `--cards` 的 `r` 字段、`--topic` 精确匹配说明与 `task-save` 字段契约。
- **新增回归测试**：`tests/test_phase2_cognitive_inheritance.py`（共 `47` 套回归测试，schema 不变无需数据库迁移）。

## v0.3.34 — 第一代正式基线（schema `v11` / `FTS_INDEX_VERSION="4"`）

### 核心能力与兼容要点

- **权限与隐私隔离**：五类页面权限（`exclude` 绝对优先）、持久化规则作为授权上限（稀疏 `reference_pages` 收窄严格生效）、检查点 `mode=ro` 鉴权与受限自由文本隐藏（`conn=None` fail-closed）、规则损坏/意外缺失 fail-closed（`rules_unreadable` / `rules_missing_unexpectedly`）、运行期 `is_inside_repo()` 硬拒绝向源码仓库写入用户数据或缓存。
- **知识治理与可信度**：对话与非对话 `ai_inference` 默认均落为 `candidate`；未显式授权禁止静默升格为正式类型/分区；历史未认可 `ai_inference+active` 记录在读取时零修改保守归入候选分区并附诊断；撤回与隔离条目禁止修订复活。
- **检索与主动召回**：FTS5（`FTS_INDEX_VERSION="4"`，经纯派生 `fts_rowid_map` 解耦隐式 `rowid`，抗 `VACUUM` 重排并支持 O(log N) 单行删除）+ Unicode/CJK 安全英文缩写边界（修复 `.NET` 等前导点符号分词）+ 稀疏检索线索（`alias` / `phenomenon_cue` / `confusable`）+ L0 `--catalog` / L1 `--cards` / L2 `--compact` 分层召回（对称支持 `--formal-only` / `--include-candidates` / `--candidates-only`）。
- **数据迁移与备份一致性**：`backup-export` 跨文件快照一致性重试与 `manifest.json` 规则摘要；`backup-restore` 拒绝高于程序支持的 schema 版本、仅允许恢复至全新空目录、遇意外缺失规则拒渲派生 Markdown。
- **提交隐私保护**：新增标准库脚本 `scripts/privacy_check.py` 与可版本化 `.githooks/pre-commit`（支持外部私人敏感词文件，检查暂存区与 Git 身份）。
- **文档与 Skill**：精简 `LindyAssistant/SKILL.md` 并内置“决定性差异核对”；统一 Level 1–6 官方定义（区分 L0–L3 召回层）；明确 Tine 非必需及 `pages/` + `journals/` 目录边界；更新 32 个 CLI 子命令文档。

### 数据库 Schema 兼容性概要（自动升级前生成 `.bak-v<N>` WAL 备份）

| Schema | 引入关键能力 | 兼容说明 |
|---|---|---|
| `v8` | 多证据来源表与修订乐观锁基础 | 旧版程序拒开更高版本库 |
| `v9` | 已学习图片 SHA-256 证据追踪（`image_evidence`） | `v9 → v11` 经隔离副本验证完整无损 |
| `v10` | 稀疏检索线索表（`knowledge_cues`） | 独立表，不改写事实正文与事实 `revision` |
| `v11` | 单调线索版本表（`knowledge_cue_meta`） | 清空线索不回退 `cue_rev`；缺失时拒写保护 |
