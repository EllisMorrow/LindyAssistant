[English](STRUCTURED-RESEARCH.md) · [简体中文](STRUCTURED-RESEARCH.zh-CN.md)

# 可选结构化研究扩展（`v0.9.0`）

> **默认状态**：**`disabled`（完全关闭）**。未开启的普通用户**零**额外依赖、**零**额外扫描、**零**核心数据库变更（`state.db` 保持 schema `v11`）、**零**日常 Token 开销。

## 1. 定位与三项目责任边界

用户明确开启后，扩展通过稳定的公共 CLI / JSON 接口协同三个独立本地工具，不将任何私有引擎源码耦合进公开仓库：

| 组件 | 职责 |
|---|---|
| **QuickKV**（可选） | 词汇词组、前后缀、键值表达、组合规则与模块；严格只读校验（`--read-only --json`），不干扰桌面草稿 |
| **外部查询引擎**（可选兼容槽位 `lindy_engine`） | Markdown 结构化记录解析、父子层级与背景继承、多条件查询、查询前权限过滤、交叉统计 |
| **林迪助手**（本仓库） | 意图编排、安全幂等 Markdown 记录、独立事件去重、统计可靠性校验、版本化缓存、旁路证据关联与认知融合 |
| **Markdown / Tine** | 长期保存纯文本事实与思考（即使停用三个程序，原始记录仍可正常阅读） |

## 2. 开启、关闭与彻底移除

所有扩展状态独立保存在 `<DATA_ROOT>/structured_research/`（与 `state.db` 完全分离）：

完整联动已针对 QuickKV v2.1.3 的 Windows CLI（`comp.compose`、片段查询和逐位置回检）及林迪引擎 v0.3.11（Python 3.13+，`parse`、`scope_filter`、`scope_manifest`、`vault_root_filter`、`scoped_node_lookup`、`parent_chain_truncation`、`incremental_scope_scan`）验证。较旧的 QuickKV `v2.1.2` 不支持 `comp snippet list --summary/--limit/--query/--id` 参数。显式配置的 `quickkv_data_root` / `mode` 在 `qkv-search`、`tool-status --deep` 与结构化研究路径均执行 fail-closed 校验（绝不静默回退到活动桌面实例）。引擎仓库由其维护者控制访问，公开安装包不包含引擎。缺少 QuickKV 时可用基础 Markdown 渲染，回执会标明角色未验证。缺少兼容引擎时无法执行结构化研究。基础学习、召回和接续可照常运行。

```sh
# 1. 只读检查状态（默认 disabled）
python "<PROJECT_ROOT>/LindyAssistant/run_lindy.py" structured-status --deep --json

# 2. 配置可选外部工具（真实路径仅存于仓库外）
python "<PROJECT_ROOT>/LindyAssistant/run_lindy.py" tool-set --tool quickkv --path "<QKV_CLI_EXE>"
python "<PROJECT_ROOT>/LindyAssistant/run_lindy.py" tool-set --tool lindy_engine --path "<ENGINE_ROOT>"

# 3. 为指定图谱显式开启（模式：disabled | read_only | capture | full）
python "<PROJECT_ROOT>/LindyAssistant/run_lindy.py" structured-config \
  --mode full --allow-graph "<GRAPH_ID>" \
  --write-mode journal --write-template "journals/{year}_{month}_{day}.md" --json
```
先用 `rules-show --graph <GRAPH_ID>` 核查授权。按需授予目标笔记正文读取权限，再用 `structured-capture --dry-run` 预览。


- **关闭（保留全部配置、研究定义、台账与证据）**：执行 `structured-config --mode disabled`。
- **仅清理可重建缓存（保留 `config.json`、`studies.json`、写入台账与证据关联）**：执行 `structured-cache clear`。
- **永久删除全部扩展用户资产**（先自行备份需保留项）：删除 `<DATA_ROOT>/structured_research/`（不影响 `state.db`、原始笔记与 QuickKV 词库）。

## 3. 8 个统一分层 CLI 命令（L0–L3）

| 命令 | 说明 |
|---|---|
| `structured-status` | L0 可用性、模式、授权图谱、QuickKV 目录摘要；可选 `--deep` 探测引擎能力、`--discover` 一次发现非空模块/角色/可选值/分类、`--schema` 输出写入结构、`--query` 发现相关片段与词组、`--template-id` 读取指定片段 |
| `structured-config` | 设置运行模式、授权图谱、文件名前缀、写入模式（`journal` / `topic_prefix` / `explicit_file`）与隔离路径覆盖 |
| `structured-capture` | 单条或零 LLM `--events-file` 批量写入（统一支持 `ordered_fields`、`time_prefix`、任意合理深度 `children`，拒绝未知字段与无效/空批）→ 原生 `+`/`-`/`、` 渲染 → 完整 `comp recognize` token 回检 → 可选 `lindy-engine parse` 预解析 → 原子幂等追加并诚实返回 `validation_status` 与磁盘对账 `disk_state` |
| `structured-research` | 权限内独立引擎查询（`query` / `parent` / `cross` 及单次 `--compare-json` 多组对比）、完整分页、默认 `strict` 防静默覆盖聚合（显式可选 `mean`/`min`/`max`/`sum`/`first`/`latest`）、缺失/零值/未知/不适用/否定分离、基准对比、版本化缓存与 `--level 0\|1\|2\|3` 输出 |
| `structured-evidence` | 旁路 `attach` / `list` / `check` / `suggest-old`：关联知识与结构研究，独立维护新鲜度，绝不误触发核心知识 `stale` |
| `structured-refresh` | 刷新 QuickKV 词库变更差异（新增/删除/修改/改名）、引擎增量扫描与证据新鲜度检查 |
| `structured-cache` | 仅清理可重建缓存（`research_cache.json`、`qkv_catalog_cache.json`、`scope_allowlist_*.txt`、引擎索引库），绝不删除用户资产 |
| `structured-backup` | `export` / `restore` 仅备份与保守合并恢复不可重建资产（`studies.json`、`capture_ledger_*.json`、`evidence_links_*.json`），带 SHA-256 清单，显式排除 `config.json`、权限与缓存 |

## 4. 安全、隐私与量化研究护栏

1. **查询前权限交集**：若引擎未声明 `scope_filter` 能力，直接拒绝查询（`engine_scope_filter_unsupported`）。`ScopeRules`（`exclude`、`catalog_only`）与 `allowed_prefixes` 均在查询前生效，绝不先取回敏感内容再做后置过滤。
2. **草稿、原生格式与笔记安全**：QuickKV 强制 `--read-only --json` 与 `QKV_READ_ONLY=1`。林迪助手遵循 QuickKV 原生分隔符（修饰词间 `-`、角色间 `+`、多值间 `、`，绝不破坏路径/URL 中的 `/`），将时间前缀与业务组合词分离；目标 QuickKV 支持只读 `comp.compose` 时优先调用原生构造，否则在兼容范围内回退。`lindy-engine` 提供只读 `parse --stdin`、`--vault-root` 严格来源隔离并修复 `prune_deleted_files` 白名单收缩。`ScopeRules.core_prefixes` 显式授权的子目录（如 `structured/`）会纳入结构化发现与 `read` 读取，同时 `exclude` 始终优先。仅当涉及角色 token 时角色校验通过且引擎预解析通过，才报告 `validation_status: "validated_full"`；若写入后索引可查性回检失败，则保留磁盘文件并诚实返回 `written_not_queryable`。`structured-refresh` 任一阶段失败均顶层返回 `ok: false`、`status: "partial_failure"` 与退出码 `2`。层级大纲沿用普通 Markdown 缩进（`O000`/`O001`/`O002` 为引擎内部层级编号，用户无需手输）。Markdown 写入使用内容寻址白名单清单、文件锁、原子替换、乐观锁 `expected_sha256`、BOM/CRLF/块 UUID 保留、磁盘对账重试（`present_matched` / `modified_on_disk` / `deleted_on_disk`）与整行 `lindy-event-id::` 幂等台账。*（说明：`file_lock` 仅协调林迪助手进程；Tine/Logseq 等外部编辑器不持有该锁。）*
3. **事实与知识不重复及接入边界**：原始事件留在 Markdown 与引擎索引，不批量转成知识卡片或向量。仅长期经验、规则、人工纠正、重要反例与典型案例进入 `knowledge_items`。`resume`（启用时注入 L0，关闭时零字节）、查询前 `ScopeRules` 交集、`structured-cache` 与 `structured-backup` 由程序直接接线；`recall`、`read-batch`、`evidence_pack`、人工纠正、检查点与 `structured-*` 的协同调用由宿主 AI 按意图编排。
4. **证据新鲜度与知识有效性分离**：新增事件、索引重建或词库改名仅更新旁路 `evidence_freshness`（`fresh` / `data_updated` / `vocab_changed` / `review_suggested`），绝不将已有核心知识级联标记为 `stale`。
5. **统计诚实**：分开报告结构链数、关联记录数与去重独立事件数；区分缺失、未知、不适用、否定与零值；标注小样本警告与“描述性相关 ≠ 因果”，不自动将探索发现升格为正式个人原则。
6. **公开与私有边界**：私有引擎实现、真实路径、词库与个人交易方案严格留在仓库外；可通过 `<DATA_ROOT>/structured_research/config.json` 中的 `engine_cli` / `engine_python` 指向外部引擎（`private_adapter` 为预留配置槽位，`v0.8.1` 暂不动态加载外部代码）。

## 5. 模板、录入与统计口径

- 已启用且授权图谱可运行 `structured-status --query "<主题>" --json` 查找 QuickKV 已保存的模板。用 `--template-id <ID>` 展开指定片段及相关词组。用 `structured-config --graph <图谱> --template-topic "<主题>" --template-id <ID>` 保存跨窗口关联，传入空 ID 可解除。知识或人工纠正也可以记录所用模板 ID，再通过 `recall` 召回。显式配置只保存关联，模板和词组随 QuickKV 的已保存版本实时读取。输出区分 `live_committed`、`cached` 和 `unavailable`。
- 录入可传 QuickKV `module_id` 及词项的 `group_id`、`option_id`。默认用空格分隔同一行字段，可用 `--field-separator "，"` 或事件中的 `field_separator` 委托新版 QuickKV 渲染，`、` 仍分隔同键多值。需要分别录入内容相同的事件时，给每次事件分配不同 ID。重试复用原 ID。未指定 ID 时按日期和事件内容生成幂等 ID。
- 现有目标必须有正文授权和文件准入资格。显式 `exclude` 与 `catalog_only` 会拒绝新建、追加与预解析。已授权批量录入先写入，再共用一次索引扫描。新版引擎按来源和实际节点回查。旧版引擎无法完成节点验证时，回执标明索引验证未完成。
- 查询先检查授权来源清单与文件元数据，变化时更新派生索引。支持增量扫描的引擎仅重新解析变化的文件，并移除清单之外的索引项。清单、索引与文件状态一致时才复用缓存。`--refresh` 跳过结果缓存。
- `outcome_level` 可选定统计层级。严格模式排除同一记录中的不同结果。提供 `positive_values` 和 `negative_values` 可限定成功率的有效分类，待跟踪、未知、缺失、不适用及其他未分类值单列。仅设置 `positive_values` 时输出 `match_ratio`；同时指定 `negative_values` 才输出 `success_rate`。未分类状态不计为失败。单位价格、数值结果和成功率分别报告有效样本数。
- `unit_basis` 支持 `distinct_event`（默认）、`record`、`enclosing_event` 和 `field`。用 `field` 时提供 `event_unit_key`，可配合 `event_unit_level` 指定预测对象或反馈的显式关联字段。连接依据须出现在相应记录上下文中。

- 多条件父子查询需要支持 `parent_chain_truncation` 的引擎。资源上限或分页上限导致 `truncated: true` 时，输出保留截断标记和已观察数量，暂停基于不完整结果的统计和比较。旧研究缓存不会复用。
