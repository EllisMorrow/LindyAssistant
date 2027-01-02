[English](ARCHITECTURE.md) · [简体中文](ARCHITECTURE.zh-CN.md)

# 架构设计、模块职责与工具调度（`v0.9.0` / schema `v11` / `REL_INDEX_VERSION=1`）

> **系统分工**：`LindyAssistant/SKILL.md` 提供 AI 操作规范入口，宿主 AI Agent 负责理解、推理与（按需）视觉分析，配套 `lindy_assistant/` Python 标准库程序负责存储、权限、检索、追溯与接力；SQLite 与 Markdown 保存用户长期资产；外部可选 CLI/MCP（如 Tine、Caelune、QuickKV 及保留兼容位 `lindy_engine` 的自有研究 CLI）按需编排。

## 1. 模块边界（纯 Python 3.10+ 标准库）

| 模块 | 职责 |
|---|---|
| `lindy_assistant/paths.py` | `data_root`/`cache_root` 解析、`--trial` 与 `--data-root` 完全隔离、`instance_id` 维护、仓库内写入防护 |
| `lindy_assistant/fsutil.py` | 原子文件替换（`atomic_write_text`）与可回收崩溃残留锁的短时合作文件锁（`file_lock`） |
| `lindy_assistant/admission.py` | 文件系统准入唯一真源（`v0.7.0`）：进入目录前剪枝内部/同步/系统目录（`.git`/`.obsidian`及自定义配置/`.trash`/`.sync`/`.stfolder`/`.stversions`/`.vscode`/`.idea`/`.venv`/`__pycache__`/`node_modules`/`$RECYCLE.BIN`/`System Volume Information`）、已确认 Logseq/Tine 内部目录（`logseq/bak`/`recycle`/`.recycle`/`version-files`/`.tine-trash`）与库根以下点前缀目录/文件；识别疑似备份、嵌套库、AI 导出、冲突副本、临时文件、Windows 云盘占位、硬链接与伪装二进制（绝不静默丢弃合法资料）。支持 `config.json` 中可选 `admission_prefs[graph_id]`。 |
| `lindy_assistant/locator.py` | 共享页面定位器（`os.scandir`，`version=2` 缓存含 `admission_hash`）：统一委托 `admission.py` 过滤，递归遍历 `pages/`、`journals/` 与可选自定义目录，防联接循环与路径越界，硬链接去重，报告同名冲突 `ambiguous` |
| `lindy_assistant/parser.py` | Logseq 大纲解析、块引用/嵌入受控展开（含深度/字符/展开预算）、附件路径提取与大页面大纲摘要 |
| `lindy_assistant/prep.py` | 纯标准库研究材料准备（`v0.6.0`）：别名去重、共享块 UUID 单次展开至 `shared_blocks`、边界安全 Markdown 分块与分页、实时 `image_status`、已有知识汇总，以及纯哈希可重建覆盖缓存（`<cache_root>/read_coverage_<graph_id>.json`；零原文存储、撤权即清理）。 |
| `lindy_assistant/md_parse.py` | 纯标准库多格式 Markdown 解析器（`v0.5.0`/`v0.6.0`）：自动跳过 Logseq 内部备份/回收目录（`logseq/bak`、`logseq/recycle`、`logseq/version-files`），图谱格式探测（`logseq_file`/`logseq_db`/`tine`/`obsidian`/`markdown`/`mixed`）、CommonMark §4.5/§4.7/§6.3 代码屏蔽、YAML Frontmatter 子集、Logseq/Tine 页面与块属性（兼容中英文逗号）、嵌套标签、双链/MD/嵌入/图片引用、删除线与角色提示 |
| `lindy_assistant/relation_index.py` | 可重建本地 SQLite 关系索引（`<cache_root>/relations_<graph_id>.sqlite`，`REL_INDEX_VERSION=1`，WAL、分批提交、零 LLM/零语义）：`catalog`/`metadata`/`structure` 三档模式、传递双向防环别名组、O(1) 引用解析、实时规则过滤、图谱洞察、按需未链接提及与块上下文 |
| `lindy_assistant/scope.py` | 五类权限边界（`core` / `progressive` / `reference` / `catalog_only` / `exclude`），持久规则与参数最严格合并 |
| `lindy_assistant/fingerprint.py` | 展开/主文 SHA-256 指纹与增量变更判定 |
| `lindy_assistant/graphs.py` | 仓库外多图谱注册（`graphs.json`）、默认图谱解析、结构签名与多重身份迁移验证（`relocate`） |
| `lindy_assistant/store.py` | SQLite WAL 状态与权威知识库（schema `v11`，含 `knowledge_cues` 与单调版本表 `knowledge_cue_meta`），升级前自动 WAL 安全 `.bak-v<N>` 备份，拒绝未知更高版本；已完成 `v11` 初始化后若 `knowledge_cue_meta` 意外缺失则标记异常并拒绝线索写入（**不**假装从 `knowledge_cues` 还原已清空版本，需从完整备份恢复） |
| `lindy_assistant/search_index.py` | 可重建派生 SQLite FTS5 + BM25 索引（中文重叠双字相邻短语、无碰撞符号编码、独立 `alias_tok`/`cue_tok` 列、排除 `confusable`、Stage-C 保留否定/顺序/比较词、`fts_dirty`/触发器缺失自愈与 `SAVEPOINT` 事务安全、缺 FTS5/只读脏库降级） |
| `lindy_assistant/resume.py` | 纯标准库只读动态概览（`mode=ro`、零扫盘、零模型）、可见状态指纹 `state_token`（16 位哈希）与 4 类实时鉴权单跳结构关系（`manual_correction`/`superseded_by`/`same_source_non_independent`/`supersedes`；不含跨条目独立决定性反例关系） |
| `lindy_assistant/semantic.py` | 可选离线本地语义引擎（默认 `Xenova/bge-m3` INT8 ONNX，兼容 `tokenizers 1.0+`/`0.x`，固定 SHA-256 校验，结构感知分块保护尾部条件/例外，派生向量库独立存放于 `<cache_root>/semantic_vectors_<graph_id>.sqlite`，实时权限预过滤 + RRF 融合；严禁隐式下载） |
| `lindy_assistant/semantic_worker.py` | 按需无状态驻留编码 Worker：纯标准库 `AF_PIPE`/`AF_UNIX` + 随机 `authkey`，无网络端口/无系统服务/无自启，不缓存正文与规则；默认闲置 30 分钟自动释放（仅有效推理重置），支持 `idle_minutes=0` 即用即放及手动卸载 |
| `lindy_assistant/cues.py` | 稀疏检索线索（`alias`/`phenomenon_cue`/`confusable`）、噪声与密钥过滤、本地去重、`fact_hash` 失效、`cue_rev` 乐观锁与作用域 `query_aliases` 解析；公开读写入口自动加载/合并实时持久化规则并在缺上下文或规则损坏时 fail-closed，`batch_fetch_active_cues()` 为仅供已鉴权调用方使用的内部批量读取函数 |
| `lindy_assistant/images.py` | 纯标准库已学习图片证据追踪：安全相对路径、引用校验、流式 SHA-256、去重缓存（不缓存单条判定结论）与变更/缺失暂停恢复 |
| `lindy_assistant/knowledge.py` | 知识入库、单 `primary` + 多角色补充证据（`supporting`/`condition`/`exception`/`case`）、实时新鲜度与权限校验、乐观锁修订、人工纠正保护、派生 Markdown 渲染、表达层精简召回与通用加权排序 |
| `lindy_assistant/evolution.py` | 纯标准库主题语义导航（`recall --nav`/`--overview --topic`）、有界实时鉴权双向演变链追溯（`--trace-chain`）、独立只读历史回查（`--include-superseded`）与三层主题级学习边界（`evidence`/`gaps`/`understanding: unverified_by_program`），零新增数据库表 |
| `lindy_assistant/context_links.py` | 按需上下文召回（`--with-context`、`--brief`）、动态 Hub 过滤的 1 跳 `relation_index` 桥接（兼容 Logseq `parent_line_no` 与 Markdown `heading_path`）、旁路 `concept_links`（`<data_root>/concept_links/<graph_id>.json`）及可选领域无关 `priority_prefs` 微调排序；零 DB schema 升级（`v11`） |
| `lindy_assistant/study_frontier.py` | 纯只读多跳深度学习前沿与完成前缺口校验（`study-frontier [--check]`）：四面发现（页内链接/嵌入、块引用/嵌入、反链/`#tag`、按需未链接提及）+ 普通 Markdown 同目录降级 + `__dialogue__` 纳入、`nav_entry` 导航透传、诚实学习阶段与固定 `understanding: "unverified_by_program"`；零 DB schema 升级（`v11`） |
| `lindy_assistant/checkpoints.py` | 跨 Agent 轻量任务检查点（`task-save`/`task-list`/`task-show`）、`--expected-rev` 乐观锁与过期/撤权过滤 |
| `lindy_assistant/backup.py` | WAL 安全备份导出、SHA-256 校验与空目录安全恢复（恢复后默认标记图谱 `binding_verified: false`） |
| `lindy_assistant/discovery.py` | 基于核心笔记的多维关联发现（复用 `PageIndex`，不回显 `exclude`） |
| `lindy_assistant/tools.py` | 纳管 `tine`、`caelune`、`lindy_engine`、`quickkv`；分层报告 `configured` / `path_exists` / `executable` / `functional` |
| `lindy_assistant/adapters/tine.py` | Tine Beta CLI 只读适配器（`tine.cli/1` 契约解析、分层 `probe_capabilities()`、超时保护、`DEVNULL` stdin、不终止已有桌面实例） |
| `lindy_assistant/local_llm.py` | 可选、默认关闭、仅限本机回环的 OpenAI 兼容辅助模块（纯标准库 `urllib.request`，禁用代理/重定向，仅存 `api_key_env`，只返回建议性 ID/标签） |
| `lindy_assistant/adapters/quickkv.py` | QuickKV CLI 只读适配器（强制 `--read-only --json`、`QKV_READ_ONLY=1`），含 `data_root`/`mode` 强校验与响应 `profile.root` 核验，防止静默回退到活动桌面实例 |
| `scripts/setup_check.py` | 独立于 Skill 联接的部署与联接检查脚本（物理只读） |

## 2. 混合读取与缓存策略

| 任务 | 方式 |
|---|---|
| 目录与子目录定位 | 共享 `PageIndex` 缓存（`dir_mtimes` 校验；`scan` 与 `--fresh-index` 始终全量重建） |
| 普通唯一命中正文 | 快速本地 Markdown（CRLF→LF 归一化，单次读取） |
| 缺失 / 子目录异常 / 显式结构核验 | 自动或显式路由 Tine CLI (`page show`)；`ambiguous` 在 `auto` 与 `tine` 下均拒绝静默读取 |
| 块引用、嵌入、上下文完整性 | 受控展开 + 权限校验 + 预算保护；明确区分 `complete`/`partial`/`truncated`/`primary_only`/`ambiguous` |
| 大型页面 | 先 `--outline`，再 `--no-expand --offset/--limit-chars` 分段 |
| 图片与附件 | 仅提取路径定位（`attachments`），按需由具备视觉能力的宿主模型读取；Markdown 指纹不覆盖图片内容变化 |

## 3. 存储模型与关键不变量（schema `v11`）

- **权威来源**：SQLite `state.db`（WAL + `busy_timeout=5000`）是唯一权威状态；`knowledge/L1-*.md` 与 `L2-*.md` 为可重建派生视图。
- **多证据与主键约束**：`knowledge_sources` 主键为 `(knowledge_id, graph_id, source_page, source_block_id)`（不含 `role`）。保留单一 `primary` 主定位，补充证据限定 `supporting`/`condition`/`exception`/`case`；同 `(page, block_id)` 声明冲突角色直接拒绝，自动依赖用 `INSERT OR IGNORE` 保护显式角色；任一必要证据撤权/失效即整条隔离。
- **命名消歧**：仓库技术层 `L1`（主题地图 Markdown）/`L2`（SQLite 知识项）与检索内容层 `map`（体系地图）/`judgment`（独立判断）/`case`（案例与经验）严格区分。
- **表达层精简召回（`recall --compact`）**：不压缩底层正文，动态构建共享 `sources`/`notes` 字典与唯一短前缀 `id`，严格按最终精简载荷计量 `max_chars`，极小预算诚实返回 `budget_too_small`。
- **修订一致性**：`ingest --revise-id` 与 `correct --revise-id` 在 `BEGIN IMMEDIATE` 内强制校验完整 UUID 与 `--expected-rev`，未传参数保留既有值并重验权限，变更主题同步重绘并清空旧主题 Markdown，`isolated` 条目严禁通过修订或 `--supersedes-id` 复活。

## 4. 图谱身份与迁移设计

- **仓库外维护**：`<data_root>/graphs.json` 保存 `graph_id -> path` 与隐私安全的哈希结构签名（无明文标题）。`v0.3.12` 起采用位移不变的 **Bottom-k MinHash**（`sig_version: 2`, `bottom_k_sha256_v2`, `k=128`）并安全兼容旧版 `v1` 步长签名（全集包含率 × 页数比例，校验通过后自动升级为 `v2`）。
- **多重身份验证**：`graph-relocate` 联合校验结构签名、已授权页面的 `primary_fingerprint` 与 `block_index` UUID 以及原目录是否存在；不降低阈值（`0.6`），不默认使用 `--force`。
- **可选外部工具**：`graph-list --discover` 仅查已知配置；`--probe-caelune` 调用 Caelune 只读 CLI；QuickKV 通过 `qkv-search` 提供只读术语辅助。

## 5. 多格式知识库兼容矩阵（`v0.5.0`）

| 知识库格式 | 探测与支持状态 | 说明 |
|---|---|---|
| **Logseq（文件版）** | 完整原生支持 | 首块页面属性、块 UUID、`((uuid))`、`{{embed}}`、`#[[多词标签]]`、`../assets/` |
| **Logseq（纯数据库版 `db.sqlite`）** | 显式拒绝（`logseq_db_unsupported`） | 无法按纯 Markdown 文件安全读取与建档 |
| **Tine** | 原生 Markdown + 可选只读 CLI | 原生支持传递双向别名组；本地 `tine` CLI 可只读探测（MCP 工具规范未在公开文档确认） |
| **Obsidian（v1.9+）** | 原生 Markdown + YAML 子集 | 复数 YAML 列表（`aliases`/`tags`，v1.9+ 已移除单数键）、`[[page#h]]`、`[[page#^id]]`、`![[img\|400]]`；复杂 YAML 标 `complex_yaml_unsupported` |
| **通用 Markdown** | 原生支持 | CommonMark §4.5/§4.7/§6.3 代码屏蔽、ATX 标题、标准/引用式链接与图片、GFM 表格 |
| **混合知识库** | 原生支持（`mixed`） | 按文件安全组合解析规则，严格执行 `exclude` 与 `logseq_db_unsupported` |
