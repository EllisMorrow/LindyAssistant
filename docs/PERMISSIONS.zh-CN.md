[English](PERMISSIONS.md) · [简体中文](PERMISSIONS.zh-CN.md)

# 权限分级与范围控制

林迪助手通过**五档权限模型**防止敏感笔记被误读、误存或泄露，并保证权限收窄严格可验证。

---

## 1. 五档权限边界

| 权限档位 | 可编目？ | 可读正文？ | 可沉淀知识？ | 典型用途 |
|---|---|---|---|---|
| **`core`** | 是 | 是 | 是 | 你挑出的 2–3 篇核心起步笔记 |
| **`progressive`** | 是 | 是 | 是 | 后续分批批准学习的关联笔记（*代码硬边界与 `core` 相同*） |
| **`reference`** | 是 | 是 | 否（*仅临时参考*） | 临时查证或补充上下文 |
| **`catalog_only`** | 是 | **否** | **否** | 未分类页面的默认安全状态 |
| **`exclude`** | **否** | **否** | **否** | 隐私/敏感页面与前缀——不读、不存、不发模型、不回显 |

> **默认安全姿态**：未显式列入规则的页面一律按 `catalog_only` 处理，默认绝不把正文发给模型。**`exclude` 绝对优先**于其他所有规则（支持 `exclude_pages` 精确/子串匹配及 `exclude_prefixes` 前缀匹配）。

---

## 2. 持久化上限与最严格合并原则

通过 `rules-set` 保存的规则位于 `<DATA_ROOT>/rules/<graph_id>.json`，构成该图谱的**授权上限**：

- **命令行 `--rules` 只能收窄、不能放宽**：当持久化规则与命令行 `--rules` 同时存在时，`merge_rules()` 按**最严格口径合并**：
  - 限制类列表（`exclude_pages`、`exclude_prefixes`、`catalog_only_pages`、`reference_pages`）取**并集**。
  - 若调用方显式传入 `core_pages` / `progressive_pages`，可沉淀页面取**交集**——被移除的页面降为 `catalog_only`，`progressive` 不会升级为 `core`。
  - 调用方无法通过传入更宽的 `--rules` 重新放开已被撤销的页面。
- **规则损坏或意外缺失时默认拒绝（Fail-Closed）**：若 `rules/<graph_id>.json` 不可读/损坏（`rules_unreadable`），或曾持久化保存后意外缺失（`rules_missing_unexpectedly`），相关读取、召回、线索与检查点命令会直接拒绝执行，绝不回退到宽松默认。
- **撤权即时生效**：通过 `rules-set` 收窄或排除页面后，受影响知识条目会立即隔离，派生主题 Markdown 会同步脱敏重写；人工纠正不会被删除，且日后放宽规则**不会**自动复活已隔离条目。
- **块子树精确依赖与错误输出脱敏（`v0.11.1`）**：前向内容依赖校验仅检查实际被引用块的子树（避免无关兄弟块引发连带拦截，同时继续拦截被引用块子树自身及整页嵌入内的受限依赖）。`ingest` 拦截时仅输出匿名固定枚举 `dep_diag`，并将 `exclude` / `catalog_only` / `missing` 依赖名称在 `result` 与 `auto_unverified_notes` 中脱敏为 `[restricted]`。

---

## 3. 任务检查点自由文本脱敏

任务检查点（`task-save` / `task-list` / `task-show`）把轻量接力信息保存在 SQLite 之外。为防止侧信道泄露：

- `task-list` 与 `task-show` 在返回内容前会以只读方式核验实时持久化规则。
- 若规则损坏/意外缺失，或检查点引用了受限/已排除页面（或 `--completed` / `--pending` 含非白名单字符串），程序会自动脱敏自由文本：
  - `goal` → `"[restricted_free_text]"`
  - `topic` → `""`
  - `next_step` → `"[restricted_free_text]"`
  - `open_questions` → `[]`
  - `constraints` → `[]`
  - 并标记 `restricted_free_text: true`
- **保存建议**：`--completed` 与 `--pending` 仅填**真实图谱页面名**；非页面说明、待确认问题和拟申请授权清单应放入 `--open-questions` 或 `--next-step`。

---

## 4. 外部工具查询前先限定范围

林迪助手的权限规则**仅约束通过林迪助手执行的操作**，无法自动拦截宿主 AI 直接读盘或调用 Tine、Caelune、QuickKV 等外部工具。

配合外部工具使用时，必须遵守：

1. **查询前先限定范围**：只对已获授权的页面或目录执行外部检索。
2. **严禁“全库搜索后再过滤”**：否则 `exclude` 或 `catalog_only` 的正文仍可能先进入模型上下文。
3. **严禁泄露被排除的名称或计数**：在摘要、诊断或检查点中均不得提及被排除页面的标题、命中数或推测主题。
4. **语义检索实时权限预过滤**：启用可选离线语义增强时，`allowed_ids` 会在余弦打分与 Top-K 排名**之前**完成实时权限过滤（`search_semantic_vectors`）。

---

## 5. 关系索引独立授权档位（`v0.5.0` / `v0.5.1`）

可选的本地可重建关系索引（`<CACHE_ROOT>/relations_<graph_id>.sqlite`，`REL_INDEX_VERSION=1`）通过 `index-auth` 将 **4 个层级**彻底解耦：

| 层级 | 控制方式 | 默认状态 | 说明 |
|---|---|---|---|
| **A. 文件目录编目（`catalog`）** | `ScopeRules`（跳过 `exclude`） | 建档时启用 | 仅文件名、路径、`mtime`、`size` |
| **B. 页头元数据索引（`metadata`）** | `index-auth --mode metadata --allow-non-excluded-index` | **关闭** | 仅对默认未列出的非排除页读取 `title`/`aliases`/`tags` |
| **C. 本地结构关系图（`structure`）** | `index-auth --mode structure --allow-non-excluded-index` | **关闭** | 双链、反链、标签、块范围（`body_allowed=false` 页不存摘要、标题锚点或自定义属性） |
| **D. AI 正文阅读与学习权限** | `ScopeRules`（`core`/`progressive`/`reference`） | **不变** | **绝不**被 `index-auth` 自动扩大；`--expose-metadata` 仅暴露发现级元数据 |

- **`exclude` 绝对优先**：任何模式下均绝不读取、索引、计数、回显或作为关联桥。
- **显式 `rules.catalog_only_pages`**（及 `index_catalog_only_pages`）**绝不**被全局 `--allow-non-excluded-index` 覆盖。
- **即时撤权与清理**：`index-auth --revoke` 或 `--mode catalog` 会立即拦截查询暴露、剥离并 `VACUUM` 派生库（绝不触碰 `state.db` 或误失效已有知识）；`--purge` 在锁保护下删除派生库。
- **纯哈希增量覆盖缓存（`v0.6.0`）**：`<CACHE_ROOT>/read_coverage_<graph_id>.json` 仅记录已授权页面的块级 SHA-256 哈希指纹（绝不保存正文原文、`exclude` 或 `catalog_only` 页面）；权限撤回时立即忽略并清理对应条目。
- **统一文件准入规则（`v0.7.0`）**：`lindy_assistant/admission.py` 将文件系统准入与 `ScopeRules` / 关系索引授权彻底分离。可在 `config.json` 的 `admission_prefs[graph_id]` 中按需配置 `extra_exclude_dirs`、`keep_dirs`、`keep_files`、`obsidian_config_dir`、`extra_page_dirs` 与 `extra_journal_dirs`；`keep_dirs` **绝不可**覆盖 `.git`、软链/联接、路径越界或 `ScopeRules.exclude`，且允许发现绝不自动扩大 AI 正文阅读权限。
- **多库隔离与回环 LLM 边界（`v0.13.0`）**：经 `--vault <ALIAS>` 或 `LINDY_DATA_ROOT` 切换实例时，未知别名严格失败（绝不回退默认库），配合 `--expect-instance` 校验 `instance_id`，解析软链/联接拦截共享 `cache_root` 冲突，并在 `--session-readonly` 下拦截写命令。虚拟概念页查询（`refs.target_norm`）逐页经实时 `ScopeRules` 过滤。可选 `local_llm` 仅允许本机回环地址，禁用代理与重定向，仅存 `api_key_env`，且只接收调用方已授权片段。

---

## 6. 常用命令

```sh
# 只读查看当前默认图谱的持久化规则
python "<SKILL_DIR>/run_lindy.py" rules-show --json

# 保存规则（按最严格口径合并，并立即隔离受撤权影响的条目）
python "<SKILL_DIR>/run_lindy.py" rules-set --rules '{"core_pages":["Tomato Watering"],"exclude_prefixes":["Private/"]}' --json
```

完整参数见 [CLI-REFERENCE.md](CLI-REFERENCE.md)，存储与 IPC 边界见 [PRIVACY-AND-SECURITY.md](PRIVACY-AND-SECURITY.md)。
