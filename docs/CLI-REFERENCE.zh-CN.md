[English](CLI-REFERENCE.md) · [简体中文](CLI-REFERENCE.zh-CN.md)

# CLI 命令参考（`v0.9.0` / schema `v11` / `REL_INDEX_VERSION=1`）

结构化研究命令默认关闭。命令及参数见扩展参考，包括 `structured-status`、`structured-config`、`structured-capture`、`structured-research`、`structured-evidence`、`structured-refresh`、`structured-cache` 和 `structured-backup`。 [结构化研究指南](STRUCTURED-RESEARCH.zh-CN.md)

截断结果输出 `truncated: true`，暂停不完整统计。仅指定 `positive_values` 得到匹配比例 `match_ratio`；同时指定 `negative_values` 得到分类成功率 `success_rate`。

> 所有参数均经 `python LindyAssistant/run_lindy.py <cmd> --help` 与源码逐项核对。  
> **快速合成体验**（免长参数）：`python scripts/demo.py [--json]`（仅标准库，使用 `examples/demo_garden/` 与自动清理的唯一临时目录）。  
> 通用数据参数：多数命令支持 `--data-root <DIR>`（显式指定目录）、`--trial`（自动隔离到 `<APPDATA>\LindyAssistant-Trial`）与 `--json`（结构化 JSON 输出）。  
> 统一调用前缀：`python "<SKILL_DIR>/run_lindy.py" <cmd> ...`（路径含中文或空格请加引号）。

## 命令总览（共 48 个子命令）

| 分组 | 子命令 | 可能本地写入 |
|---|---|---|
| 环境与诊断 | `status`、`doctor`、`tine-doctor` | **零写入**（未初始化目录返回 `initialized: false` 与 `env_state`） |
| 图谱管理 | `graph-list`、`graph-add`、`graph-default`、`graph-remove`、`graph-relocate` | `graph-list` **零写入**；其余写 `graphs.json`（`graph-add` 同时初始化 `instance.json`） |
| 外部工具 | `tool-status`、`tool-set`、`tool-locate`、`qkv-search` | `tool-status`/`tool-locate`/`qkv-search` **零写入**；`tool-set` 写 `config.json` |
| 权限规则 | `rules-set`、`rules-show` | `rules-show` **零写入**；`rules-set` 写规则并隔离/脱敏派生 Markdown |
| 扫描与读取 | `scan`、`discover`、`read`、`read-batch`、`image-hash` | `scan`/`discover` 建/开 SQLite 与缓存；`read`/`read-batch` 索引未命中时写缓存；`image-hash` 零写入 |
| 知识与检索 | `ingest`、`correct`、`retract`、`recall`、`resume`、`cue-set`、`cue-list`、`index-rebuild` | `ingest`/`correct`/`retract`/`cue-set`/`index-rebuild` 写 SQLite（与派生视图）；`recall`/`resume`/`cue-list` **未建库时不建库** |
| 本地关系索引（`v0.5.0` / `v0.5.1`） | `index-auth`、`index-build`、`index-status`、`index-query`、`index-prefer` | `index-status`/`index-query --read-only` **零写入**；`index-auth` 管理 `config.json` 中独立建档授权（`--mode catalog`/`--revoke`/`--purge` 自动剥离或删除派生库）；`index-build` 写派生 `<cache_root>/relations_<graph_id>.sqlite`；`index-prefer` 写 `config.json` |
| 可选离线语义 | `semantic-status`、`semantic-decline`、`semantic-install`、`semantic-import`、`semantic-verify`、`semantic-switch`、`semantic-rebuild`、`semantic-remove`、`semantic-idle`、`semantic-unload` | `semantic-status`/`semantic-verify` **零写入**（不拉起 Worker、不重置闲置计时）；其余按需写配置/模型目录/派生向量库或释放进程 |
| 任务检查点 | `task-save`、`task-list`、`task-show` | `task-list`/`task-show` **零写入**（`task-list` 以 `mode=ro` 校验权限并隐藏受限自由文本）；`task-save` 写检查点 |
| 备份与迁移 | `backup-export`、`backup-verify`、`backup-restore` | `backup-verify` 零写入；其余写归档或目标空目录 |

---

## 1. 环境与诊断

### `status` / `doctor`
- **参数**：`[--data-root DIR] [--trial] [--deep] [--json]`
- **用途**：纯只读查看 `initialized`、`env_state`（`missing_dir` / `empty_dir` / `config_only_no_db` / `db_corrupt` / `unverified_restore` / `initialized`）、`version`、`schema_version`、`instance_id`、`env_mode`、`data_root`、`cache_root`、默认图谱、工具状态，以及默认图谱存在时的只读 `relation_index` 摘要（`exists`、`status`、`index_mode`、`total_indexed_pages`、`needs_rebuild`）。`doctor` 额外汇总工作流健康度与 Skill 存在性；`--deep` 会执行外部工具运行时只读探活。遇 `db_corrupt` 返回 `ok: false`（`rc=2`）。
- **示例**：`python LindyAssistant/run_lindy.py doctor --trial --json`

### `tine-doctor`
- **参数**：`--tine-exe <EXE> --graph <DIR> [--json]`
- **用途**：只读检查 Tine Beta CLI 在指定图谱上的可用性（无本地目录/DB 写入）。
- **常见提示**：`tine_cli_timeout_possible_serve_handle_inheritance`（桌面端句柄继承导致 `doctor` 超时，但 `page show` 仍可能正常）。

---

## 2. 图谱管理

### `graph-list`
- **参数**：`[--discover] [--probe-caelune] [--data-root DIR] [--trial] [--json]`
- **用途**：列出已注册图谱（含 `graph_id`、`available`、`binding_verified`）；`--discover` 仅查已知配置（不扫全盘）；`--probe-caelune` 额外调用 Caelune 只读 CLI 发现其已索引库（冷启动较慢）。

### `graph-add`
- **参数**：`--path <DIR> [--name NAME] [--alias A1 A2 ...] [--default] [--data-root DIR] [--trial] [--json]`
- **用途**：注册笔记库至 `<data_root>/graphs.json` 并生成结构签名；拒绝覆盖未验证图谱签名。

### `graph-default` / `graph-remove`
- **参数**：`--name <NAME> [--data-root DIR] [--trial] [--json]`
- **用途**：切换默认图谱，或移除注册记录（**不会**删除原始笔记或 SQLite 历史数据）。

### `graph-relocate`
- **参数**：`--name <NAME> --path <NEW_DIR> [--force] [--data-root DIR] [--trial] [--json]`
- **用途**：迁移笔记库路径或解锁 `backup-restore` 后的 `binding_verified: false` 状态，保留原 `graph_id`、知识与纠正。
- **多重核验**：联合校验位移不变的 Bottom-k 结构签名（`v2_bottom_k_jaccard`，并安全兼容旧版签名 `v1_legacy_containment_count_ratio` 自动升级）、已授权 `primary_fingerprint`、块 UUID 与原目录是否存在（不读 `exclude`/`catalog_only`）；返回 `signature_mode` 便于审计。
- **常见状态**：`identity_mismatch`（签名/内容不匹配）、`confirmation_required`（原目录仍存在或证据不足）。**`--force` 仅在用户明确核实确认是同一图谱时才允许使用。**

---

## 3. 外部工具管理

### `tool-status` / `tool-locate` / `tool-set`
- `tool-status [--deep] [--data-root DIR] [--trial] [--json]`：分层报告 `configured` / `path_exists` / `executable` / `functional`。
- `tool-locate --tool {tine,caelune,lindy_engine,quickkv} [--data-root DIR] [--trial] [--json]`：在已知位置与 `PATH` 中定位候选（不扫全盘，零写入）。
- `tool-set --tool {tine,caelune,lindy_engine,quickkv} --path <PATH> [--data-root DIR] [--trial] [--json]`：仅更新 `<data_root>/config.json`，不修改外部工具。

### `qkv-search`
- **参数**：`--query <Q> [--limit N] [--quickkv-data-root DIR] [--mode {auto,ipc,offline}] [--data-root DIR] [--trial] [--json]`
- **用途**：只读调用 QuickKV CLI（`QKV_READ_ONLY=1`）。优先采用 `--quickkv-data-root` / `--mode` 或 `structured_research/config.json` 的隔离设置，并在路径无效、缺失、配置损坏或返回资料库不匹配时明确失败（绝不静默回退到活动桌面实例）；未配置时返回 `quickkv_unavailable`。

---

## 4. 权限规则

### `rules-set` / `rules-show`
- `rules-set --rules <RULES_JSON_FILE> [--graph G] [--data-root DIR] [--trial] [--json]`：保存图谱持久规则至 `<data_root>/rules/<graph_id>.json`。与命令行 `--rules` 按**最严格口径合并**。撤权后立即隔离受限条目并脱敏重写受影响派生 Markdown（不删人工纠正，也不因放宽规则自动复活）。
- `rules-show [--graph G] [--data-root DIR] [--trial] [--json]`：纯只读查看当前图谱持久权限规则（未初始化目录返回 `initialized: false` 与 `env_state`，不创建目录）。

---

## 5. 编目、发现与读取

### `scan`
- **参数**：`[--graph G] [--rules JSON] [--force-recheck] [--recheck-images] [--preview] [--details] [--data-root DIR] [--trial] [--json]`
- **用途**：使用统一 `admission.py` 准入规则递归编目 `pages/`、`journals/` 与可选自定义目录（剪枝内部/同步/系统目录、Logseq/Tine 内部目录、库根以下点前缀目录/文件、软链/联接与云盘占位；识别伪装二进制 `.md`）。`--preview [--details]` 为纯只读准入体检（零写入、零 `exclude` 泄露）。同步增量更新 `catalog_state`、`block_index`、`dependencies`、`unresolved_refs` 与含 `admission_hash` 的 `version=2` `PageIndex` 缓存。未排除页暂缺时暂停非纠正知识为 `stale` 并保留人工纠正；**只要当前持续缺失的非排除正文页 ≥ 50% 且总数 ≥ 5（不含 `catalog_only` 与显式 `exclude`），每次扫描均保持返回 `rc=3`、`status="partial"` 与 `mass_missing_detected`**，直至部分/全部恢复使缺失率降至 50% 以下。普通 `scan` 仅对已追踪 `image_evidence` 做 `stat()` 快筛（变化时才算 SHA-256）；传 `--recheck-images` 强制重算全部已追踪图片 SHA-256（去重）。

### `image-hash`
- **参数**：`--page <PAGE> --path <REL_OR_LINK_TARGET> [--graph G] [--rules JSON] [--data-root DIR] [--trial] [--json]`
- **用途**：只读计算指定已授权页面所引用本地图像的 SHA-256（兼容标准文件相对路径、多级 `pages/`/`journals/` 下的 Logseq 风格 `../assets/...` 与图谱根相对路径；多条规则命中不同实际文件时拒返 `image_path_ambiguous`，命中同一物理文件则去重；拒绝外部 URL、绝对路径、越界、软链接/联接与非图片扩展名）；返回 `{relative_path, size_bytes, mtime_ns, content_hash, verified_at}`。获得哈希不代表已完成视觉理解。

### `discover`
- **参数**：`--core <P1> [P2 ...] [--graph G] [--rules JSON] [--max-candidates N] [--data-root DIR] [--trial] [--json]`
- **用途**：基于核心笔记发现待学习的关联候选页。

### `read`
- **参数**：`--page <PAGE> [--graph G] [--rules JSON] [--reader {auto,markdown,tine}] [--tine-exe EXE] [--no-expand] [--outline] [--fresh-index] [--read-only] [--offset N] [--limit-chars N] [--compact] [--data-root DIR] [--trial] [--json]`
- **要点**：
  - 默认 `--reader auto`（本地唯一命中走 Markdown，缺失/异常按需路由 Tine）。
  - 同名冲突 `ambiguous` 在 `auto` 与 `tine` 下均拒绝静默读取。
  - `--offset`/`--limit-chars` **必须**配合 `--no-expand` 使用；默认保持精确字符切片（返回 `chunk.next_offset`），叠加 `--compact` 启用**边界安全 Markdown 分页**（保护代码块与表格）。
  - 当页面包含本地图片且存在 `image_evidence` 时，附带实时 `image_status`（`verified_unchanged` / `changed_recheck` / `unverified` / `missing`；零视觉调用）。
  - `--compact` 省去空默认数组与冗余读取器/缓存字段。
  - 当页面返回 `not_found` 且本地已建关系索引时，只读附带 `alias_matches` 提示已授权匹配的主页（不自动跳转读取，不泄露 `exclude` / `catalog_only` 目标）。

### `read-batch`
- **参数**：`--pages <P1> [P2 ...] [--graph G] [--rules JSON] [--mode {raw,overview,focused,deep,incremental}] [--query Q] [--goal TEXT] [--force-full] [--coverage-status] [--expand] [--resolve-aliases] [--discover-depth {0,1}] [--max-pages N] [--max-chars N] [--cursor C] [--compact] [--read-only] [--no-expand] [--outline] [--fresh-index] [--data-root DIR] [--trial] [--json]`
- **用途**：默认 `--mode raw` 保持完全向后兼容。可选智能模式（`overview` / `focused` / `deep` / `incremental`）提供纯标准库统一研究准备：别名去重（`also_requested_as`，绝不扩大正文权限）、共享块 UUID 单次展开（附 `usage_contexts` 保留父级语境）、实时 `image_status`（图片未变但周边正文变动时返回 `reverify_image_relation`）、无已有知识时的 `skip_warning`、否定/条件/数字/日期修改时的 `recheck_required`/`sensitive_signals`、更换 `--goal` 自动重读、`--force-full`、只读 `--coverage-status`、边界安全 `--max-chars`/`--cursor` 分页，以及**纯哈希**可重建覆盖缓存（`<cache_root>/read_coverage_<graph_id>.json`；零原文存储、撤权即清理）。`--read-only` 禁止写入覆盖缓存与自动刷新。
- **补充（`resume` 与 `index-query`）**：`resume --mode daily --with-handoff [--query Q]` 在单次只读调用内合并 `env` + `resume` + 最新 `active_task` + 可选定向召回；`index-query --compact` 省去冗余默认字段并保留完整解析/权限/匹配信息。

---

## 6. 知识写入、修订与人工纠正

### `ingest`
- **参数**：
  - 必填：`--topic`、`--title`、`--content`、`--kind`，以及 **`--source-page` 或 `--dialogue-source` 二选一**
  - 原生对话记忆：`--dialogue-source`、`--dialogue-basis {user_statement,user_approved,ai_inference,joint_conclusion}`、`--dialogue-context <TEXT>`（底层 `source_page="__dialogue__"`，禁传 `--source-block-id`/`--image-evidence-*`，内置敏感凭据模式拦截；`ai_inference` 仅允许 `candidate`/`ai_inference`）
  - 定位与新鲜度：`--source-block-id`、`--source-fp`
  - 多证据：`--evidence-json <JSON>` 或 `--evidence-file <PATH>`（优先文件避免转义歧义）；已学习图片证据：`--image-evidence-json <JSON>` 或 `--image-evidence-file <PATH>`（须带读取时的 `sha256`；未传保留旧值，传 `"[]"` 清空）
  - 修订：`--revise-id <FULL_ID>`、`--expected-rev <N>`
  - 替代与结构：`--supersedes-id`、`--conditions [...]`、`--exceptions [...]`、`--unverified-notes [...]`
  - 授权与边界：`--user-approved`、`--primary-only`、`--independent-primary-evidence`、`--agent <CLIENT>`、`--graph`、`--rules`
  - 可选稀疏检索线索（P1-B）：`--alias-cues [...]`、`--phenomenon-cues [...]`、`--confusable-cues [...]`（不影响事实 `revision`）
- **允许的 `kind`**：`experience`、`historical_view`、`case`、`external_reference`、`ai_inference`、`candidate`，以及带 `--user-approved` 的 `user_principle`（禁止用 `ingest` 写入 `manual_correction`）。
- **核心约束**：
  - **独立主文候选**：仅 `--kind candidate --primary-only --independent-primary-evidence` 允许在含未展开未知引用/图片的 `partial`/`truncated` 页面落库，仍严禁已知受限依赖与展开标记。
  - **多证据角色**：`supporting`、`condition`、`exception`、`case`（禁止传 `primary`/`embedded`/`referenced`）；仅支持同图谱；同一 `(page, block_id)` 不可绑定冲突角色（schema `v8` 约束）；任一证据权限、指纹、唯一性或磁盘 `id::` 块校验失败均整条原子拒绝。
  - **修订语义**：必须传**完整 36 位 `knowledge_id`** 与最新 `--expected-rev <N>`（短 ID 仅用于查询，修订绝不隐式新建）；未传 `--evidence-*`/`--conditions`/`--exceptions`/`--unverified-notes` 默认保留既有值并重验权限/新鲜度（主来源变更须显式确认证据）；显式传 `--evidence-json "[]"` 才清空补充证据；变更 `topic` 时同步重绘并清空旧主题 Markdown。
- **典型错误码**：`source_changed_on_disk_rescan_required`、`source_missing_or_moved_rescan_required`、`source_ambiguous_rescan_required`、`source_block_id_invalid`、`source_block_missing_on_disk_rescan_required`、`duplicate_evidence_source_role_conflict`、`evidence_conflict_use_revise_id`、`expected_rev_required_for_revision`、`revision_conflict`、`revise_requires_full_id`、`ambiguous_revise_id_use_full_id`、`revise_target_not_found`、`revise_target_isolated`、`primary_changed_explicit_evidence_required`、`protected_by_manual_correction`、`cross_graph_evidence_forbidden`。

### `correct`
- **参数**：`--topic`、`--title`、`--content`、`--source-page | --dialogue-source`、`[--evidence-json | --evidence-file]`、`[--supersedes-id]`、`[--revise-id <FULL_ID>]`、`[--expected-rev N]`、`[--conditional]`、`[--conditions ...]`、`[--exceptions ...]`、`[--agent]`、`[--graph]`、`[--rules]`
- **要点**：仅在用户明确纠正后调用。新建保持兼容（无需 `--expected-rev`）；修订已有纠正强制要求完整 ID 与 `--expected-rev`，未传字段/证据/`supersedes_id`/指纹默认保留并重验权限，禁止复活 `isolated` 纠正；`--supersedes-id` 仅替代 `active`/`candidate` 条目，绝不将 `isolated` 改为 `superseded`。

### `retract`
- **参数**：`--id <FULL_ID> --expected-rev <N> [--reason <TEXT>] [--graph G] [--rules JSON] [--agent CLIENT] [--data-root DIR] [--trial] [--json]`
- **要点**：非破坏性撤回指定活动/候选/纠正记忆，强制要求完整 36 位 `knowledge_id` 与匹配 `--expected-rev`；将 SQLite 记录置为 `status='withdrawn'`（保留审计痕迹），立即从 `recall` 与派生主题 Markdown 完全隐藏（不含标题、正文、条件、例外、来源、对话上下文、图片证据或撤回原因）。`withdrawn` 属终态：普通 `ingest`/`correct` 修订拒返 `revise_target_withdrawn`，精确重复写入拒返 `previously_withdrawn_do_not_auto_recreate:<ID>`，且扫描/图片/权限变化不会将其复活。

---

## 7. 知识召回

### `recall`
- **参数**：`[--graph G] [--rules JSON] [--topic T] [--query Q] [--queries Q1 Q2 ...] [--limit 20] [--max-chars N] [--include-candidates | --candidates-only | --formal-only] [--catalog | --cards | --compact | --nav [--brief]] [--with-context [--max-neighbors 5] [--max-context-chars 1600]] [--trace-chain [--max-hops 10]] [--include-superseded] [--explain] [--semantic {auto,on,off}] [--layer|--layers map judgment case] [--prefer-layer {map,judgment,case}] [--exclude-ids ID...] [--id|--ids ID_OR_PREFIX...] [--alias-file JSON] [--data-root DIR] [--trial] [--json]`
- `--brief`（搭配 `--nav`）：返回极简领域知识地图与用户明确思维锚点（排除 AI 候选推断与冗余库统计）。
- `--with-context [--max-neighbors 5] [--max-context-chars 1600]`（`--id` 展开时按需启用）：附加纵向父级背景（兼容 Logseq/Tine `parent_line_no` 与普通 Markdown `heading_path`）、最多 `N` 个实时鉴权 1 跳邻居（自适应 Hub 过滤；跨条目共享邻居去重；含带 `rel_view` 方向语义的 `concept_links`）及精简 `evo` 演进提示。在 `budget` 中诚实记录 `base_chars`、`context_chars`、`returned_chars_total`、`context_truncated` 与 `context_deduped_neighbors`。关系索引缺失或损坏时安全降级。
- `link-set --from <FULL_ID> --to <PAGE_OR_FULL_ID> [--role related] [--basis user_confirmed] [--note "..."]` / `link-list --id <FULL_ID>` / `link-remove --from <FULL_ID> --to <PAGE_OR_FULL_ID>`：管理 `<data_root>/concept_links/<graph_id>.json` 旁路跨来源概念关联（零 DB schema 升级；纳入 `backup-*` 备份恢复；遇损坏或 `graph_id` 不匹配拒绝静默覆盖；双向实时权限校验；拒绝疑似密钥与自引用）。
- `priority-discover [--max-items 300]`：按需只读抽样已授权知识块，呈现重复出现的待确认候选标记与标签（`candidate_unconfirmed`；绝不写入 `config.json` 或自动赋权）。
- **主题语义导航、多步演变链与历史回查**：
  - `--nav`（别名 `--overview`，独立使用且必填 `--topic <T>`，默认 `max_chars=2800`）：只读返回本主题语义经验系列（含分支计数的演变链族、`map` 锚点、同源分组、独立条目；概要与标题重复时省略 `gist` 并统一使用 `st`）、已授权单跳 `related_topics` 及三层学习边界（`evidence`、含真实 `checkpoint_pending_overlap` 的 `gaps`、`understanding: unverified_by_program`）。不扫描无关主题，绝不泄露 `exclude` 数量/布尔值/名称；仅在本图谱启用 `structured_research` 时附带旁路 `structured_evidence` 摘要（零外部进程启动）。
  - `--trace-chain [--max-hops 10]`：在 `--id` 展开时附加有界、实时鉴权的 `supersedes_id` 多步演变链（`queried: true`、`chain_tail: true`、`earlier`、`later`、`branches`、`date_basis: record_updated_not_event_time`）。遇受限节点静默停止，仅在授权节点触及跳数/节点数/字符上限时标记 `chain_truncated: true`。
  - `--include-superseded`：将已授权的 `status='superseded'` 历史记录放入独立的只读 `superseded` 分区（`history_role: superseded_not_current`），不混入现行 `items`、不恢复活跃状态。
- **分层渐进召回（P1-C，零新增子命令）**：
  - `--catalog`（L0 极简知识目录，默认 `max_chars=1200`）：纯本地 SQL 聚合确定性生成（零 LLM、零正文加载、零持久缓存、零 N+1，兼容只读连接），默认含候选以提供意识，显式传 **`--formal-only`** 严格限正式、`--candidates-only` 严格限候选、`--topic <T>` 严格限主题（范围参数互斥）；不兼容参数（`--query`/`--queries`/`--id`/`--exclude-ids`/`--layer`/`--prefer-layer`/`--alias-file`/`--explain`/`--compact`/`--cards`）显式拒返 `rc=2`。`budget.returned_chars` 为所有字段（含 `rules_changed_rescan_recommended`）填充后的**精确最终 CLI JSON 长度**，并另报 `budget.payload_chars`（有效目录载荷长度，**不**宣称为精确 Token）；极小预算无法容纳最小响应时显式返回 `budget_exceeded: true`、`omission_reason: "budget_too_small"` 与 **`min_budget_for_empty`**（准确表达**正常空目录**所需的最低字符预算，不含超限诊断本身）。
  - `--cards`（L1 低成本索引卡，默认 `max_chars=2000`）：复用与 `--compact` 相同的排序、正式优先、软性案例预留、实时鉴权与精确预算控制，返回唯一短 `id`、身份（`k`/`st`）、版本号 `r`（便于低成本识别同数量原地修订）、`tp`、`t`、`ly` 与最小标志 `f`（`cond`/`exc`/`img`/`src`/`sup`，以及基于实时权限过滤的单跳结构关系计数标志 `corr`/`sup_by`/`ss`），**不含截断正文**以免裁掉否定词/条件；显式标记 `role: "index_cards_expand_before_deciding"`；当启用可选离线语义引擎且 `--semantic auto|on` 时与 FTS5 执行 RRF（`k=60`）融合并返回 `semantic_status`（如 `hybrid_rrf` / `not_installed`）；`budget.returned_chars` 精确收敛为最终输出 JSON 长度。
  - `--topic <T>` 为**精确匹配**（部分主题名检索请用 `--query`）；日常正式模式默认**不传** `--data-root`/`--trial`（由 `bootstrap.json` 决定）。
  - L2 批量展开：`recall --compact --include-candidates --id <ID1> <ID2> ...`（返回实时权限过滤的 `rel` 单跳结构关系：`manual_correction`、`superseded_by`、`same_source_non_independent`、`supersedes`；**不含**跨条目独立决定性反例关系。**保持与 L1 相同的范围**：日常研究用 `--include-candidates`，仅正式时用 `--formal-only`，仅候选时用 `--candidates-only`；简单问题可直接一次召回，无需强走四层）。
  - L3 核验：复用 `read`、`read-batch`、`image-hash`、`cue-list`。
- **关键口径**：
  - **分区隔离**：默认 `recall` **不包含**候选知识；使用 `--include-candidates` 同时返回独立的 `items` 与 `candidates` 分区，或 `--candidates-only` 仅查候选。
  - **预算口径**：普通模式 `max_chars` 严格约束返回知识列表的 JSON 序列化长度；`--compact` 模式下 `budget_basis: "compact_payload"` 严格约束精简载荷（`sources`/`notes`/`items`/`candidates`）的 JSON 长度（不含外围控制信封）。`max_chars` 与 `limit` 相互独立，各自触发。
  - **遗漏诊断**：`budget.omission_reason` 取值为 `none` / `no_match` / `budget` / `limit` / `budget_and_limit` / `budget_too_small`（当 `max_chars` 小于空 JSON 包装长度时返回 `min_budget_for_empty` 与诚实 `returned_chars`）。自 `v0.3.20` 起新增 `omitted_by_layer`、`omitted_critical`、`suggest_expand`；`v0.3.21` 起新增 `omitted_with_exceptions`（统计任意层级中携带非空 `exceptions` 的被省略条目数，避免把所有带例外的判断夸大为关键反例，也不作“无遗漏”承诺）；`v0.3.22` 起软性补位仅限安全尾部（`pos >= max(1, len(sel_idx) // 2)`），绝不置换排名第 1 或上半部核心知识。`v0.3.23` 起关键词召回默认走 SQLite FTS5 + BM25 经典索引（缺 FTS5 或只读脏索引自动安全降级）；`v0.3.24` 起 `include_candidates` 下正式池与候选池独立受限召回（防止大量候选挤掉合法正式知识），触及上限时如实返回 `matched_count_is_lower_bound: true`、`candidate_pool_capped: true`（及 `formal_pool_capped: true` 若正式池触顶）。**诚实口径**：`recall` 不修改知识事实，但可能按需维护可派生的 `knowledge_fts` 索引（区别于严格物理只读 `mode=ro` 与会更新状态表的 `scan`）。所有计数均在权限校验后计算，严防侧信道。
  - **短 ID 与精确回查**：`--compact` 对全部最终返回项在授权同行范围内（含跨主题与 Top-K 外）计算唯一短前缀 `id`（≥ 8 位，碰撞自动延长且不突破 `max_chars`）；`--id` 支持短前缀或完整 UUID 回查（歧义返回 `ambiguous_id`）。
  - **去重与别名**：`--exclude-ids` 由调用方显式传入（无隐式会话状态）；`--alias-file` 可覆盖仓库外 `config.json` 中的 `query_aliases`（兼容旧扁平 `{"词": ["同义"]}` 与新可选作用域 `{"词": {"global": [...], "topics": {"主题": [...]}}}`，单跳定向不递归）。传 `--explain` 时才返回 `why`（`dir`/`alias`/`phen`）与易混淆提醒 `cf`（默认不返回以节省 Token）。

### `cue-set`
- **参数**：`--id <FULL_ID> [--expected-cue-rev N] [--alias ...] [--phenomenon ...] [--confusable ...] [--graph G] [--rules JSON] [--agent CLIENT] [--data-root DIR] [--trial] [--json]`
- **用途**：为已有且仍可访问的知识独立维护三类稀疏检索线索（复用权威可见性核验，动态撤权无需先 `scan` 即生效；不修改事实正文或事实 `revision`；`knowledge_cue_meta` 持久保留单调 `cue_rev`，清空全部线索也不归零；拒绝 `withdrawn`/`isolated`/`superseded`/`stale`/`read_failed`/图片异常/跨图谱目标、损坏规则 `rules_unreadable`、异常缺失元数据表 `cue_meta_unavailable_restore_from_backup`、过长/高频泛词与密钥类文本）。在 `ingest`/`correct` 内联附带线索时，若事实已保存但线索更新失败，返回 `rc=3` 及 `ok=false`、`partial=true`、`fact_saved=true` 与 `next_action`，提醒调用方**勿重复提交事实**，改用 `cue-set` 补写。

### `cue-list`
- **参数**：`--id <FULL_ID> [--include-stale] [--graph G] [--rules JSON] [--data-root DIR] [--trial] [--json]`
- **用途**：按实时权威权限只读查看指定知识的检索线索；授权成功响应顶层额外返回当前整体 `cue_rev`（空线索初始为 `0`、全部清空或局部更新后仍为整体最新版本；`knowledge_cue_meta` 异常时返回 `cue_rev: null`、`cue_meta_status: "unavailable"` 与诊断提示）。`withdrawn`/`isolated`/动态撤权/跨图谱/规则损坏即使加 `--include-stale` 也一律拒绝，返回中性错误且**不泄露** `cue_rev` 或任何元数据；`--include-stale` 仅用于查看**仍有权限**但来源过期或已替代条目的历史线索。

### `resume`（`v0.3.36`）
- **参数**：`[--mode {daily,deep}] [--max-chars N] [--graph G] [--rules JSON] [--data-root DIR] [--trial] [--json]`
- **用途**：纯只读（`mode=ro`、零扫盘、零模型加载）生成当前实时授权可见的知识概览、`state_token`（16 位哈希，可识别同数量原地修订与撤回替换）与主题/原则/纠正/检查点摘要。默认 `daily` 为 `1800` 字符，`deep` 为 `5000` 字符。

### 可选离线语义增强命令（`v0.3.36`）
- `semantic-status [--graph G] [--data-root DIR] [--trial] [--json]`：纯只读查看启用状态、模型目录、Worker 运行状态、已索引分块数、宿主/隔离运行库区分（`runtime_source`、`runtime_ready`、`runtime_note`）、已验证下载源清单 `download_sources`、以及只读提醒判定 `install_prompt`（**不拉起 Worker、不重置闲置计时、不联网**）。
- `semantic-decline [--snooze-days N | --reset] [--data-root DIR] [--trial] [--json]`：记录永久不再提醒、按 N 天冷却暂缓提醒（`--snooze-days`），或 `--reset` 恢复提醒。
- `semantic-install --model {bge-m3,multilingual-e5-base} [--source {huggingface,modelscope,hf-mirror}] --approve-download [--data-root DIR] [--trial] [--json]`：仅在用户明确同意后从已验证源下载（支持重试、HTTP 206 `.part` 断点续传与固定 SHA-256 原子校验；已完整校验安装时跳过重下）。
- `semantic-import --model <ID> --from-dir <DIR>` / `semantic-verify --model <ID>`：离线导入本地模型目录及重新校验完整性。
- `semantic-switch --model <ID> [--disable]` / `semantic-remove --model <ID>`：切换/禁用或移除模型（自动卸载旧 Worker）。
- `semantic-rebuild [--graph G] [--full]`：手动增量同步或全量重建 `<cache_root>/semantic_vectors_<graph_id>.sqlite`（**日常无需手动调用**，`recall --cards` 会在检索前自动按需增量同步）。
- `semantic-idle --minutes <N>`：配置闲置自动释放分钟数（默认 `30`；设为 `0` 表示即用即放并立即卸载当前 Worker）。
- `semantic-unload [--model <ID>]`：手动立即卸载驻留 Worker 并释放内存。

### `index-rebuild`
- **参数**：`[--graph G] [--data-root DIR] [--trial] [--json]`
- **用途**：纯本地从 SQLite `knowledge_items`/`knowledge_sources` 重建可派生的 FTS5 检索索引 `knowledge_fts`（无需 AI 重新学习原始资料；自动跳过 `withdrawn` 与 `isolated` 条目；`doctor` 可只读查看 `fts5_available` 与 `fts_indexed_count`）。

### 本地关系索引（`v0.5.0` / `v0.5.1`，`REL_INDEX_VERSION=1`，零 LLM / 零语义模型）

- `index-auth [--graph G] [--show] [--mode {catalog,metadata,structure}] [--allow-non-excluded-index] [--expose-metadata | --hide-metadata] [--revoke] [--purge] [--rebuild] [--vault-format FMT] [--cooldown-seconds N] [--data-root DIR] [--trial] [--json]`：管理独立、显式的关系索引授权（所有新增授权默认 `false`）。严格分离“默认未授权非排除页面的本地建档”与“AI 正文阅读权限（`ScopeRules`）”，绝不覆盖 `exclude` 或显式 `catalog_only_pages`，`rules_unreadable` 默认拒绝，`--revoke`/`--mode catalog` 自动剥离并 `VACUUM` 派生库，`--purge` 在锁保护下删除派生文件。
- `index-build [--graph G] [--mode {catalog,metadata,structure}] [--vault-format {auto,logseq_file,logseq_db,tine,obsidian,markdown,mixed}] [--force-recheck] [--full-rebuild] [--set-mode] [--data-root DIR] [--trial] [--json]`：基于 `os.scandir` 缓存 `stat` 与预编译 `O(1)` 规则集合增量构建 `<cache_root>/relations_<graph_id>.sqlite`（无变化快路径跳过全局重建）。
- `index-status [--graph G] [--data-root DIR] [--trial] [--json]`：纯只读查看 `<cache_root>/relations_<graph_id>.sqlite` 状态（含 `policy`、`freshness`、`body_authorized_pages`、`discovery_indexed_pages`、`catalog_only_pages` 与实时规则过滤计数）。
- `index-query [--graph G] [--read-only] [--target <名称或别名>] [--tag <标签> [--include-children]] [--mentions <术语>] [--insights] [--context --page <页面> [--line N | --block-id ID]] [--include-backlinks] [--include-neighbors] [--max-chars 1800] [--limit 30] [--rules JSON] [--data-root DIR] [--trial] [--json]`：按实时持久化规则与独立发现授权执行查询（`body_allowed=false` 页面不返回正文摘要、标题锚点或自定义属性；`insights.unresolved_refs` 过滤未授权及 `exclude` 目标）。未传 `--read-only` 且未传 CLI `--rules` 收窄时支持带冷却期的自动增量刷新。
- `index-prefer [--graph G] [--alias <别名> --page <页面>] [--clear] [--list] [--data-root DIR] [--trial] [--json]`：在 `config.json` 中查看、设置或清除冲突别名的显式消歧偏好。

---

## 8. 任务检查点与深度学习前沿

- `study-frontier [--topic <T>] [--pages <P...>] [--goal <G>] [--task-id <ID>] [--max-hops 8] [--include-mentions] [--limit 8] [--offset 0] [--max-chars 1400] [--check] [--graph G] [--rules JSON] [--data-root DIR] [--trial] [--json]`：纯只读（`mode=ro`，绝不初始化目录或数据库）多跳深度学习前沿，支持四面发现、普通 Markdown 降级、`nav_entry` 导航透传、`__dialogue__` 纳入与分页。显式返回截断边界（`stop_reasons`：`depth_cap|branch_cap|visit_cap|hub_throttled|output_budget|pagination_has_more`，以及用于分阶段突破单次 `max_hops=15` 的已授权 `boundary_pages`）。宣布完成前加 `--check`（返回 `can_claim_complete`、`discovered_authorized_pages` [兼容旧名 `visited_authorized_pages`，表示 BFS 可达授权页而非已阅读页]、`gaps.case_evidence_status`：`linked|partial|keyword_hint_only|unknown|not_required` 与固定 `understanding: "unverified_by_program"`）。`read-batch --discover-depth` 现支持 `{0,1,2,3}`（默认 `0`）。
- `task-save --task-id <ID> [--graph G] [--goal] [--topic] [--status] [--agent] [--completed ...] [--pending ...] [--knowledge-ids ...] [--open-questions ...] [--constraints ...] [--next-step] [--study-stage-json JSON] [--frontier-remaining ...] [--pause-reason TEXT] [--expected-rev N] [--data-root DIR] [--trial] [--json]`：更新既有检查点**必传** `--expected-rev`。`--completed`/`--pending` 仅用于真实图谱页面名；非页面说明、待核问题与拟申请授权清单应放入 `--open-questions` 或 `--next-step`（避免任意非白名单字符串触发 `restricted_free_text`）。即时返回同样经过实时权限脱敏（不回显受限页名）。可选 `--study-stage-json` / `--frontier-remaining` / `--pause-reason` 保存跨窗口深度学习进度（拒绝非法阶段枚举；新增已完成页自动从保留的 `pending_pages`/`frontier_remaining` 移除；`--status completed` 自动清空旧 `pause_reason`；显式传空列表或 `--pause-reason ""` 可主动清空）。
- `task-list [--graph G] [--data-root DIR] [--trial] [--json]`：列出已有检查点摘要。
- `task-show --task-id <ID> [--graph G] [--data-root DIR] [--trial] [--json]`：查看详情与 `stale_sources`（自动隐藏已 `exclude` 的页面名）。

---

## 9. 备份与迁移

- `backup-export --out <ZIP> [--include-query-aliases] [--include-user-tools] [--data-root DIR] [--trial] [--json]`：导出 WAL 安全快照 ZIP + SHA-256 清单（格式保持 `v1` 兼容旧包）。默认**不会**打包 `config.json`、`USER_TOOLS.md`、缓存、日志或原始笔记/附件；显式传 `--include-query-aliases` 仅导出 `query_aliases`（不含任何本机路径或凭据）；显式传 `--include-user-tools` 在通过敏感信息模式检查后才导出 `USER_TOOLS.md`（发现疑似凭据立即拒绝且不回显密钥值）。
- `backup-verify --archive <ZIP> [--json]`：离线校验归档完整性、SHA-256 与 schema 兼容性（零写入）。
- `backup-restore --archive <ZIP> --target-data-root <EMPTY_DIR> [--json]`：仅允许恢复至**全新空目录**（旧 `--force` 参数已弃用、从 `--help` 隐藏并在传入时被忽略，永久禁止覆盖非空目录）。恢复后所有图谱持久化标记 `binding_verified: false`，须经 `graph-relocate` 核验后解锁；若包内含 `query_aliases` 则写入仅含别名的最小 `config.json`，若含 `USER_TOOLS.md` 则暂存于 `USER_TOOLS.imported.md` 等待人工核验（不自动启用、不构成授权）。

---

## 10. 多知识库隔离与可选本地 LLM 辅助（`v0.13.0`）

- 全局保护参数：`--vault <ALIAS>`（自动启用 `--no-create`，与 `--data-root` 互斥）、`--expect-instance <ID>`（环境变量 `LINDY_EXPECT_INSTANCE`）、`--no-create`、`--session-readonly`（环境变量 `LINDY_SESSION_RO`）。未传 `--data-root`/`--trial` 时支持进程级 `LINDY_DATA_ROOT`。
- `vault-list [--json]` · `vault-show [--data-root DIR] [--trial] [--json]`：只读查看别名表与当前激活实例（绝不修改 `bootstrap.json`）。
- `vault-add --alias <A> --path <DIR> [--json]` · `vault-remove --alias <A> [--json]`：在 `vaults.json` 中注册/移除别名（不删用户数据；拒绝误指原始笔记目录及 `cache_root` 冲突）。
- `vault-init --path <DIR> [--alias <A>] [--json]`：显式初始化全新隔离实例（拒绝已有 `instance.json`/`state.db`、仓库内路径、原始笔记目录及共享 `cache_root`）。
- `read ... [--all-warnings]`：展开模式 `--compact` 自动将重复告警折叠为 `warnings_summary`，需全量明细时加 `--all-warnings`；无独立文件但存在已授权 `refs.target_norm` 反链时返回 `status: "virtual_concept"`；`--outline` 附加 `unexpanded_block_refs_count` 与 `collapsed_blocks_count`。
- `llm-status | llm-configure --base-url <LOOPBACK_URL> --model <M> [--api-key-env <ENV>] [--timeout 45] [--max-tokens 2048] [--mode off|on_demand|smart] [--enable] | llm-mode --mode off|on_demand|smart | llm-enable | llm-disable | llm-remove | llm-probe | llm-rerank --query <Q> --candidates-json/--candidates-file [--offset N --batch-size 50 --max-batches 4] | llm-classify --candidates-json/--candidates-file [--offset N --batch-size 50 --max-batches 4]`：可选、默认关闭、仅限本机回环的 OpenAI 兼容辅助接口，支持有界分批（零静默截断）与按实例冷却保护。仅存 `api_key_env`（绝不存明文密钥）；`llm-configure`/`mode`/`enable`/`disable`/`remove` 在 `--session-readonly` 下被拒绝。
- `recall ... [--local-filter off|auto|on]`：进程内端到端本地证据筛选（`auto` 仅在 `smart` 模式且候选 >= 5、总字符 >= 600 时触发——这是简单的规模启发式规则，并非理解任务复杂度；保护 `manual_correction`；宿主 AI 不接收未入选候选正文），返回 `retrieval_mode`（`basic|semantic_only|llm_only|dual_model`）。
- `read --block-id <UUID> [--page <P>]`：直接按授权核验读取指定块 UUID 及其子树正文。
- `index-query --target <NAME> [--offset N --limit M]`：虚拟概念反链支持游标式分页，避免前置受限引用遮蔽后方合法结果。
- `status [--graph G]` · `status --summary [--graph G]` · `dashboard [--out <PATH>] [--with-memory] [--open] [--deep] [--text] [--clean-snapshots [--dry-run]]` · `memory [--graph G] [--out <PATH>] [--open] [--topic T] [--status S] [--query Q] [--before-cursor C] [--max-items 2000] [--clean-snapshots [--dry-run]]` · `runtime-calls [--limit N | --enable | --disable]`：统一运行状态（`status`、`status --summary`、`dashboard` 与 `memory` 共用互斥的 `knowledge` 统计口径；规则异常/缺失或未知 `--graph` 均 fail-closed）、单文件本地 HTML 控制面板（完整本地路径仅出现在私有 HTML 中，聊天摘要与诊断文本继续脱敏）、带三阶段有界游标分页与 `--query` 全库授权 SQL 搜索的只读记忆库浏览器（零服务端/无 CDN/零模型/严格 CSP/拒写仓库、软链与归属不明文件/只读回退摘要）、经归属校验的快照清理（支持 `--dry-run` 预览）以及默认关闭的可选调用记录。
