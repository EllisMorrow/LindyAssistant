[English](KNOWLEDGE.md) · [简体中文](KNOWLEDGE.zh-CN.md)

# 知识体系、权限边界、纠正与备份迁移

## 1. 五类知识范围权限

| 状态 | 可编目 | 可读正文 | 可沉淀长期知识 | 说明 |
|---|---|---|---|---|
| `core` | 是 | 是 | 是 | 核心主干笔记 |
| `progressive` | 是 | 是 | 是 | 经批准逐步扩大的学习笔记 |
| `reference` | 是 | 是 | **否** | 仅作临时参考 |
| `catalog_only`（默认） | 是 | **否** | **否** | 仅保留定位，严禁正文入模型 |
| `exclude` | **否** | **否** | **否** | 绝对不可见，不读、不存、不发模型、不回显 |

- **重要说明（权限粒度边界）**：`exclude_pages` 按逻辑页名**精确或包含匹配**，`exclude_prefixes` 按逻辑页名**前缀匹配**（`startswith`），**不是**任意文件系统目录路径规则；如果某子目录内的页面名不带该前缀，请勿误以为设置前缀即可自动排除整个物理目录。
- **权限层级**：所有权限规则均属**应用层边界**，仅约束通过本程序执行的操作，无法替代操作系统文件权限或 Agent 沙箱（拥有独立文件系统权限的第三方 Agent 仍可能直接访问磁盘文件）；本地存储也不等于云端模型离线推理。新客户端接入请先用合成示例验证，并在开放真实资料前确认其数据处理政策与访问权限。

## 2. 保守间接权限边界

- 无论是否传入 `--primary-only`，只要主页面存在任何传递展开的受限（`reference`/`catalog_only`/`exclude`）或缺失/过期/失败依赖（含 `((uuid))` 与 `{{embed ...}}` 及其嵌套链），**一律拒绝持久化长期有效知识**。
- 普通未展开的 `[[Page]]` 链接不阻断主页面独立学习。

## 3. 回答来源分级与诚实原则

涉及个人知识的回答须明确区分：
1. **人工纠正**（最高优先级，受保护）
2. **正式原则**
3. **个人经验**
4. **历史观点**
5. **外部参考**
6. **AI 推断**

召回不到证据时明确回答“无证据”。**上下文截断（`truncated`）与原始知识缺失（`not_found`）必须明确区分。**

## 4. 增量更新、备份与版本升级

- **指纹检测**：`scan` 仅对元信息变化、未新鲜或 `--force-recheck` 的页面重算指纹；未变页面直接跳过。
- **跨依赖失效**：当被引用的块/页变更、降级或读取失败时，反向依赖页面自动标 `stale`，关联知识同步失效。
- **数据库备份与迁移**：`open_store` 在 schema 升级前自动执行 WAL 安全的 `sqlite3.Connection.backup()`（生成 `.bak-v<N>`），遇到未知更高版本 schema 会安全拒绝而非盲目改写。
- **建议备份范围**：定期备份 `<data_root>\state.db`、`<data_root>\graphs.json`、`<data_root>\config.json` 与 `<data_root>\knowledge\`。

## 5. 知识内容层命名消歧、精简召回与稀疏检索线索（P3.3 / P1-B）

- **稀疏检索线索（P1-B，schema `v11`）**：独立存于 `knowledge_cues` 表（并由 `knowledge_cue_meta` 持久化单调 `cue_rev`，清空全部线索也不归零；若已完成 `v11` 初始化的库中 `knowledge_cue_meta` 意外缺失或损坏，系统**不会**伪造回填版本，而是记录异常状态、拒绝线索写入并需从完整备份恢复），不改写事实正文或事实 `revision`，分为 `alias`（等价同义/英文/缩写）、`phenomenon_cue`（自然现象/困惑，仅作低权候选召回，不等于结论）和 `confusable`（易混淆概念，绝不作为正向同义词扩展，仅 `--explain` 时作 `cf` 区分提醒）。所有公开线索读写入口（含未传可选参数的 Python API）均复用权威可见性校验并自动加载所属实例实时持久化规则（`withdrawn`/`isolated`/动态撤权均立即拒绝，`--include-stale` 绝不绕过撤回与撤权；缺权限上下文报 `permission_context_required`，规则损坏报 `rules_unreadable`）；支持噪声与密钥过滤、本地去重、`cue_rev` 乐观锁；事实实质修订（不含纯时间戳）自动将旧线索标 `stale`；旧知识无需重洗，可按需渐进补全。无模型、无外部工具时仍可通过本地经典索引与已有线索工作。
- **主动知识联想与渐进召回（P1-C，schema `v11`）**：新增 `recall --catalog`（L0 极简目录，纯 SQL 聚合、零正文、零持久缓存，仅作存在性提示，不作事实依据；支持 `--candidates-only`/`--topic` 严格限域并拒绝不兼容参数；`budget.returned_chars` 与最终 CLI JSON 长度精确一致并另报 `payload_chars`）与 `recall --cards`（L1 低成本索引卡，无截断正文，仅带最小 `cond`/`exc`/`img`/`src`/`sup` 信号与精确遗漏统计 `omitted_corrections`/`omitted_with_exceptions`/`omitted_with_conditions`），复用 `recall --compact --include-candidates --id ...`（L2 批量展开，保持与 L1 相同的候选范围）与 `read`/图片核验（L3）；会话主动联想与克制边界由 `LindyAssistant/SKILL.md` 规定，**规范写入不等于宿主 AI 必然遵循，真实 GUI 聊天效果待实测**。

- **存储层 vs 内容层**：仓库技术术语 `L1`/`L2` 分别指主题地图 Markdown 与 SQLite 知识项；面向检索的知识内容层统一命名为 `map`（体系地图）、`judgment`（独立判断）、`case`（案例证据）。
- **精简召回边界**：日常调用优先 `recall --compact`（通过共享 `sources`/`notes` 字典与唯一短前缀 `id` 减少重复包装字符；**对已返回条目**保留其核心字段、条件、例外与未验证限制，但**不等于**无遗漏或已涵盖全库——必须同时检查 `budget.omission_reason` / `omitted_due_to_budget` / `omitted_due_to_limit`）。精简结果不替代深度核验；涉及完整 UUID、全部证据、指纹与原文核查时仍须用 `recall --id <SHORT_ID>` 与按授权 `read-batch --no-expand`。完整提炼与召回规范见按需加载文档 `LindyAssistant/LEARNING_GUIDE.md`。
- **多证据来源与修订一致性（P3.3.1–P3.3.3）**：保留单一 `primary` 主定位，可通过 `--evidence-file`/`--evidence-json` 关联同页多块或跨页补充证据（`supporting`/`condition`/`exception`/`case`，禁止与 `embedded`/`referenced` 混用）；任一必要证据撤权、变更或冲突即保守拒绝/隔离整条知识。修订已有知识及人工纠正均须先读最新完整 36 位 `knowledge_id` 与 `revision`，强制传 `--revise-id <FULL_ID> --expected-rev <N>`（短 ID 拒改不新建，已隔离纠正不可通过修订复活）；未传证据/条件/例外/限制参数默认保留既有值并重验权限，显式传 `--evidence-json "[]"` 才清空补充证据。

## 6. 知识生命周期与可信度（核对当前源码实现）

```mermaid
flowchart LR
    R["原始资料<br/>（严格只读）"] -->|受控读取与提炼| C["candidate<br/>候选知识"]
    R -->|完整来源 + 用户确认| F["active<br/>正式知识（如 user_principle）"]
    U["用户明确纠正"] -->|correct| M["manual_correction<br/>人工纠正（最高保护）"]
    C -->|来源变化 / 缺图 / 暂缺| S["stale<br/>过期 / 待重新核验"]
    F -->|来源变化 / 缺图 / 暂缺| S
    S -->|原文件未改恢复并重扫| C
    S -->|原文件未改恢复并重扫| F
    C -->|显式 supersedes_id 替代| P["superseded<br/>被替代的历史判断"]
    F -->|显式 supersedes_id 替代| P
    C -->|规则撤权| X["isolated<br/>已隔离（禁止复活）"]
    F -->|规则撤权| X
    M -->|规则撤权| X
```

| 状态 / 概念 | 含义与可信度边界 |
|---|---|
| **原始资料** | 你的笔记与附件，程序严格只读；未经授权不读、不存 |
| **候选知识（`candidate`）** | AI 提炼的待审成果（独立隔离于默认正式召回之外）；**正式数据库里也可以存大量 `candidate`，不等同于全部已正式确认** |
| **正式知识（`active`）** | 经完整来源校验写入的长期知识（如 `user_principle` / `experience` / `case` 等） |
| **人工纠正（`manual_correction`）** | **仅在用户明确纠正后写入**，AI 禁止自行冒充；受保护且优先召回 |
| **待重新核验（`stale`）** | 来源变更、图片替换/缺失或同步半途暂缺导致暂不可信；原样恢复且指纹一致后重扫可回到原状态（`active` 或 `candidate`，**绝不误升格**） |
| **已替代（`superseded`）** | 被显式 `--supersedes-id` 替代的历史判断；**仅允许替代 `active`/`candidate`，不得替代 `isolated`** |
| **已隔离（`isolated`）** | 权限撤销后立即隔离并隐藏派生正文；**放宽规则、修订或替代操作均不会将其自动复活** |
| **已撤回（`withdrawn`）** | 由用户通过 `retract --id <FULL_ID> --expected-rev <N>` 非破坏性撤回；从 `recall` 与派生 Markdown 完全隐藏（不泄露标题/正文/条件/例外/来源/上下文/图片/撤回原因），仅 SQLite 保留审计痕迹；普通修订拒返 `revise_target_withdrawn`，精确重复写入拒返 `previously_withdrawn_do_not_auto_recreate:<ID>`；扫描/图片/权限变化均不会复活。**注：历史备份包内仍可能包含撤回前副本** |
| **原生对话来源（`__dialogue__`）** | 经 `--dialogue-source` 写入的纯对话经验/偏好/纠正（无需伪绑定笔记），通过 `evidence_scope` 区分 `dialogue_user_statement` / `dialogue_user_approved` / `dialogue_ai_inference` / `dialogue_joint_conclusion`；正则拦截密钥类内容；仅在用户显式 `exclude_pages` 含 `__dialogue__` 时被排除 |

**区分五类易混概念**：当前会话上下文 ≠ AI 平台自带记忆 ≠ **林迪助手长期记忆（`state.db`）** ≠ 任务检查点（`checkpoints/*.json`） ≠ 原始笔记库（严格只读）。

**八条不可混淆的原则**：
1. **正式数据库 ≠ 所有知识均已正式确认**：正式库只是存放长期资产的容器，里面可以同时包含 `candidate` 与正式知识。
2. **默认正式召回为空 ≠ 没有候选知识**：研究与接手须按需传 `--include-candidates`。
3. **用户认可 ≠ 客观实证**：用户确认仅表达主观认可或当前采用，不代表获得独立客观统计验证。
4. **不存在“候选一键升格”捷径**：`--independent-primary-evidence` 仅限 `candidate` + `--primary-only`；传 `--user-approved` **不能**绕过来源完整性、依赖校验或修订版本约束直接把不完整页候选转为 `user_principle`。
5. **人工纠正不得由 AI 冒充**，须来自用户明确表达。
6. **历史观点与当前采用观点必须区分**，用时间、状态、`--supersedes-id` 保留演变。
7. **多个 Agent 重复同一结论 ≠ 增加独立证据数量**；同源资料仅算 1 份原始来源。
8. **单次有限预算召回 ≠ 全部知识**，必看 `budget.omission_reason` 与遗漏数。
