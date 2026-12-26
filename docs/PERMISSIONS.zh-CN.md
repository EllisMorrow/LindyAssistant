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

## 5. 关系索引授权档位（`v0.5.0`）

可选的本地可重建关系索引（`<CACHE_ROOT>/relations_<graph_id>.sqlite`，`REL_INDEX_VERSION=1`）通过三档显式模式将“**建档范围**”与“**AI 正文可读权限**”严格分离：

| 模式 | 读取磁盘范围 | 本地存储内容 | 是否默认 |
|---|---|---|---|
| **`catalog`** | 仅文件名、路径、`mtime`、`size`（不读正文） | 目录条目 | **是** |
| **`metadata`** | 仅头部元数据/属性（`alias`/`aliases`、`tags`、YAML frontmatter）——**不扫正文链接与摘要** | 页面与头部声明（不含 `exclude`） | 须显式授权 |
| **`structure`** | 完整 Markdown 语法（别名、标签、双链/MD 链接、块 ID、嵌入、图片路径）——**零 LLM / 零语义模型** | 结构关系边、标题、块行范围（不为 `catalog_only` 存储摘要或标题） | 须显式授权 |

- **`exclude` 绝对优先**：任何模式下均绝不读取、解析、存储或回显被排除文件。
- **`catalog_only` 严格隔离**：即使在 `metadata`/`structure` 模式下，`catalog_only` 页面也不保存正文摘要或标题，且绝不作为隐藏桥梁泄露未授权关联。
- **撤权即时生效**：`index-query` 每次查询都会校验实时持久化规则，撤权后无需重建索引即可立即拦截。

---

## 6. 常用命令

```sh
# 只读查看当前默认图谱的持久化规则
python "<SKILL_DIR>/run_lindy.py" rules-show --json

# 保存规则（按最严格口径合并，并立即隔离受撤权影响的条目）
python "<SKILL_DIR>/run_lindy.py" rules-set --rules '{"core_pages":["Tomato Watering"],"exclude_prefixes":["Private/"]}' --json
```

完整参数见 [CLI-REFERENCE.md](CLI-REFERENCE.md)，存储与 IPC 边界见 [PRIVACY-AND-SECURITY.md](PRIVACY-AND-SECURITY.md)。
