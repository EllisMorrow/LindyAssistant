# DECISIONS.md｜重大技术决策记录

- D-001 ~ D-015：见历史记录。

## D-016：P2.4.2 保守关闭受限依赖下的 `--primary-only` 写入 + `--trial` 完全隔离
- **状态**：已采纳（P2.4.2）
- **决策**：
  1. 若主页面存在任何实际展开的 `reference`/`catalog_only`/`exclude`/缺失/过期/失败内容依赖，默认一律禁止 `--primary-only` 写入长期有效知识（保留只读查看与临时分析；普通 `[[page]]` 链接仍不阻断）。
  2. 新增 `--trial` 统一隔离 `<APPDATA>\LindyAssistant-Trial` 与 `<LOCALAPPDATA>\LindyAssistant-Trial`；自定义 `--data-root` 派生独立 `<data_root>\cache`，绝不共用正式缓存目录。

## D-017：P3.1 轻量多 Agent 协作与可移植知识资产
- **状态**：已采纳（P3.1）
- **决策**：
  1. 权限采用“持久化规则 ∪ 命令参数”最严格合并，避免旧规则绕过与全库重扫延迟；`ambiguous` 冲突在 `auto` 与 `tine` 模式下均拒绝静默读取。
  2. 多进程协调仅用标准库原子替换 + 短时合作文件锁 + SQLite WAL，不引入常驻服务或分布式锁。
  3. 知识贡献者标识（`created_by`/`updated_by`）仅用于追溯防污染，不作权限或可信度凭据；任务接续仅存精简检查点（不存聊天记录）。
  4. 备份采用 WAL 安全快照 ZIP + SHA-256 清单，明确排除本机 `config.json`、缓存、日志与原始笔记；换机后重新绑定图谱并重建派生 Markdown。

## D-018：P3.2 整页完整性与单条候选证据分离 + `PageIndex` 缓存
- **状态**：已采纳（P3.2）
- **决策**：
  1. 保留默认 `ingest`（含普通 `candidate --primary-only`）对 `partial`/`truncated` 的严格阻断，仅在显式 `--kind candidate --primary-only --independent-primary-evidence` 且主文指纹完全一致时，允许保存带有 `evidence_scope` 与 `unverified_notes` 的独立主文候选（仍严阻已知 `reference`/`exclude` 依赖与展开标记）。
  2. 候选知识通过 `recall --include-candidates` / `--candidates-only` 独立分区召回，绝不混入默认正式 `recall`。
  3. 仅在 `<cache_root>` 缓存 `PageIndex` 目录索引供 `read`/`read-batch` 快速定位；`scan` 与 `--fresh-index` 始终全量重扫以保证同名冲突检测准确。

## D-019：P3.3 表达层精简召回、通用加权排序与内容层命名消歧
- **状态**：已采纳（P3.3）
- **决策**：
  1. 保持 schema `v8` 与完整 `recall` JSON 契约兼容；压缩仅发生在表达层（`--compact`），严禁二次 AI 摘要压缩正文或先截断完整 JSON 再精简。
  2. 严格区分技术存储层（`L1` 主题地图 Markdown / `L2` SQLite 知识项）与知识内容层（`map` 体系地图 / `judgment` 独立判断 / `case` 案例证据）。
  3. 检索排序采用确定性分字段权重与通用意图识别，不硬编码任何领域术语；同义词扩展仅通过调用方显式 `--alias-file` 或仓库外 `config.json` 的 `query_aliases` 注入；已召回 ID 去重由调用方显式传 `--exclude-ids`，不引入隐式会话状态。
  4. 多证据来源支持（同页多块 + 跨页多主来源）留待 **P3.3.1** 独立设计，不在 P3.3 顺手改库结构。

## D-020：P3.3.1 多证据来源（保持 schema `v8`、单 `primary` + 多角色补充证据）
- **状态**：已采纳（P3.3.1）
- **决策**：
  1. 不升级至 schema `v9`：避免 `open_store` 在只读访问既有 V1/V2 `v8` 数据库时触发自动迁移；保留 `knowledge_sources` 现有主键 `(knowledge_id, graph_id, source_page, source_block_id)`。
  2. 保留单一 `primary` 兼容定位，补充证据限定为 `supporting`/`condition`/`exception`/`case`（禁止与自动依赖 `embedded`/`referenced` 混用）；同一 `(page, block_id)` 若声明冲突角色则显式拒绝，避免静默覆盖。
  3. 仅支持同图谱多证据；任一证据失效、撤权、冲突或缺失均整条保守隔离/拒绝；部分恢复不得复活仍含受限来源的知识。
  4. 极小预算低于空 JSON 包装成本时如实返回 `budget_too_small` 与 `min_budget_for_empty`。

## D-021：P3.3.2 知识修订强制乐观锁与完整 ID 约束
- **状态**：已采纳（P3.3.2，P3.3.3 扩展至人工纠正修订）
- **决策**：
  1. 对已有知识（含人工纠正）修订强制要求 `--expected-rev`，并在 `BEGIN IMMEDIATE` 内完成存在性、权限、版本校验与替换写入，防止多 Agent 静默覆盖。
  2. 采用“未传保留、显式传空清空”语义（`None` vs `[]`），避免修订时误删既有补充证据/条件/例外/未验证限制/`supersedes_id`；主来源变更时要求显式重新确认证据。
  3. 修订目标严格要求完整 `knowledge_id`（方案 B：短 ID 仅用于召回），严禁 `--revise-id` 隐式转为新建记录或复活 `isolated` 纠正。
  4. **P3.3.4 补充**：修订改变 `topic` 时同步重绘旧主题与新主题 Markdown；显式 `supersedes_id` 仅允许替代 `active`/`candidate` 条目，严禁将 `isolated` 改为 `superseded`。

## D-022：个人工作流优先、现有工具复用与开发边界校准
- **状态**：已采纳（代码继续冻结于 `v0.3.12`）
- **决策**：
  1. 明确林迪助手首先服务于个人长期工作流，公开开源与第三方通用性属于附加价值，不得反过来推高复杂度与维护成本。
  2. 确立五项长期原则：个人实际需求优先、现有能力复用优先（宿主 AI → Skill → 现有软件/MCP/CLI 组合 → 才考虑开发）、Skill 优先程序克制、真实使用驱动、长期净收益优先。
  3. 原则上**不重复建设**：通用全文搜索引擎、向量数据库/检索、个人词库、结构化/正则分析引擎、内置 OCR/视觉/LLM、自建 PDF 阅读系统、GUI、插件市场、常驻后台/公网 HTTP 服务、文件监听队列、多机离线双向自动合并，以及仅为单个客户端临时工具故障建设的复杂适配层（如自建 MCP Server）。
  4. 个人工具组合与工作流偏好复用仓库外 `<DATA_ROOT>/USER_TOOLS.md` 约定沉淀，不新建第二套个人配置系统；公开文档只保留通用方法与虚构示例。

## D-023：原生对话来源（`__dialogue__`）与非破坏性撤回（`v0.3.18`，schema 保持 `v9`）
- **状态**：已采纳
- **决策**：
  1. 解决纯对话经验无法在不伪绑定笔记页前提下持久化的真实缺口：复用既有 `knowledge_items` / `knowledge_sources`（零 schema 升级），引入保留来源标记 `__dialogue__` 与显式 `--dialogue-source` 参数（与 `--source-page` 互斥），拒绝 `--source-block-id` 与 `--image-evidence-*`，内置凭据模式扫描拦截。
  2. 强制区分来源依据 `dialogue_user_statement` / `dialogue_user_approved` / `dialogue_ai_inference` / `dialogue_joint_conclusion`；`ai_inference` 仅允许写入 `candidate` 或 `ai_inference`；`user_principle` 仍须 `--user-approved`。
  3. 新增 `retract --id <FULL_ID> --expected-rev <N>`，将条目非破坏性置为 `status='withdrawn'`（保留审计行，立即从 `recall` 与派生视图隐藏）。
  4. 在 `SKILL.md` 顶部写入会话级持续生效的主动记忆核心指令，诚实区分程序硬约束与宿主 AI 遵循边界（不建后台监听服务）。

## D-024：阶段二 P0 检索基础优化与案例防饥饿（`v0.3.20`，schema 保持 `v9`）
- **状态**：已采纳（P0 完成，暂停待复核后再进 P1）
- **决策**：
  1. 保留完整 UUID 为唯一稳定身份；将 `_compute_short_id_map` 改为排序后相邻 LCP 的 $O(N \log N)$ 实现，并在召回时仅针对返回子集做冲突组消歧（含排除页侧信道防护）。
  2. 在 `store.py` 增加 3 个幂等二级索引（`idx_ki_graph_status_topic`、`idx_ks_graph_page`、`idx_ie_graph_page`），不升级 schema；将 `_collect_allowed_knowledge` 改为批量预取（~3N+1 SQL → 4–5 SQL）并延迟非匹配行的 JSON 解析。
  3. `--id` 完整 UUID/前缀查询采用纯 PK 范围扫描（避开 SQLite 在无 `ANALYZE` 统计时误选 `(graph_id, status)` 索引），`100k` 规模 `--id` 查询实测亚毫秒级。
  4. 无显式 `--layer` 时对已匹配 `case`（及无查询浏览时的 `map`）做软性预留并柔和降低未指定时的 `judgment` 加分（`1.5→0.5`），新增 `omitted_by_layer`、`omitted_critical` 与 `suggest_expand` 诊断；不强行填充无关内容，保留正式优先与人工纠正优先。

## D-025：第二代检索原则、可替换语义增强与 `GPL-3.0-only` 开源发布（`v0.3.37`）
- **状态**：已采纳
- **决策**：
  1. **检索优先级**：**关键条件与纠正不遗漏 > 相关知识召回 > 精确率与排序 > Token 成本 > 响应速度**。保持全局 `bge-m3` 阈值 `0.50` 不抬高，不机械缩减 `Top-K`；修复 RRF `target_ids` 截断排序缺陷（先按真实 RRF 排序再执行 `limit`/`max_chars`），并仅在存在高置信锚点（`top_sc >= 0.65`）时温和裁剪远低于锚点的纯语义尾部噪声（`max_drop=0.12`，绝不裁剪关键词命中项）。
  2. **语义相似 ≠ 逻辑一致**：本地嵌入模型会对反义否定句给出高相似度，仅用于跨表述召回候选，不可替代否定词、条件、例外与人工纠正核验。
  3. **可更换、可重建增强组件**：核心保持纯 Python 标准库零依赖；模型权重与派生向量库严格存放于仓库外，检索前自动增量同步，默认闲置 30 分钟释放；任何模型/运行库损坏或缺失均优雅降级至 FTS5。
  4. **开源许可与隐私**：项目正式采用 **`GPL-3.0-only`**（`SPDX-License-Identifier: GPL-3.0-only`，见 `LICENSE` 与 `THIRD_PARTY_NOTICES.md`）；第三方模型/运行库/外部工具保持各自原许可证；用户个人知识与资产始终本地归用户所有。

## D-026：2026-12-26｜ChatGPT Instant 本地 Skill 与 MCP 接入可行性研究及暂缓开发决策
- **English title**: `2026-12-26 — ChatGPT Instant local Skill and MCP integration feasibility assessment`
- **状态**：已采纳（阶段性结论：暂缓正式开发 MCP 与 ChatGPT 插件；可按触发条件复核）
- **背景与目的**：探索能否在 Windows 的 ChatGPT/Codex 统一桌面客户端中，使用 **ChatGPT Instant 即时模式**（个人 Plus 账户、不进入 Codex、不开放公网、不引入常驻服务）完整调用现有林迪助手 `v0.7.1`，减少日常轻量问答时的高推理额度消耗与模式切换成本。
- **官方资料（核实日期：2026-12-26）**：
  - OpenAI Help Center: `20001256-plugins-in-chatgpt`、`20001354-choosing-a-model-in-chatgpt`、`20001275-agentic-tools-in-chatgpt`、`20001733-bringing-chat-and-work-together-in-chatgpt`
  - OpenAI Developers: `developers.openai.com/plugins/deploy/desktop-only`（公开目录提交含本地 `stdio` MCP 的桌面插件仅限批准的合作方组织）
- **测试环境**：Windows 10/11 (x64) · ChatGPT/Codex 统一桌面客户端（包版本 `26.1218.6710.0`）· 个人 ChatGPT Plus · 林迪助手 `v0.7.1` / schema `v11`。
- **职责区分**：**Skill**（行为与工作流规范）· **CLI**（本地确定性存储、权限、检索与证据核心）· **Plugin**（发现、分发与清单包装层）· **MCP**（标准化工具调用协议层）。能够安装或 `@` 选中插件，**不等于**当前会话的模型获得了本地脚本执行或工具调用权限。
- **实测矩阵（严格区分事实、推断与未知）**：
  - **Codex 编程模式**：原生 Skill 可用；直接注册的 `stdio` MCP 探针调用成功（已通过动态随机验证码、PID、UTC 时间与本地日志核实）。
  - **ChatGPT 非即时模式**：原生 Skill 可用（用户日常实测）；直接注册的 `stdio` MCP 探针存在有效 `tools/call` 返回（本地日志记录 2 次独立 PID 调用，注：日志本身不记录 UI 模式名称）。
  - **ChatGPT Instant — 方案 A（原生 Skill）**：未发现 Skill，无本地执行接口，无法访问本机目录，未进入林迪助手自身功能测试。
  - **ChatGPT Instant — 直接注册 `stdio` MCP**：此前相关测试未发现工具（未能仅凭日志锁定当时具体推理档位，保留不确定性）。
  - **ChatGPT Instant — 方案 B（Plugin + 原生 Skill + CLI 薄包装，零核心分叉）**：插件已安装并可通过 `@` 显式选中，但模型未获得 Skill 内容与本地执行能力，未读取 `SKILL.md`、未写入执行日志。
  - **ChatGPT Instant — 方案 C（Plugin + 独立 `stdio` MCP 探针 `get_plugin_probe_status`）**：插件已安装并可显式选中；**关键日志证据显示桌面宿主已启动子进程并完成 `initialize`、`initialized`、`tools/list`（排除配置与路径错误），但发生了 0 次 `tools/call`**，模型未发现该工具。
  - **未执行 / 未知事项**：未在当前 UI 中找到 `Higher Intelligence` 自动升档开关；未执行方案 B/C 在高推理模式下的同条件对照；未完成 Instant 20 项完整功能与学习质量对照；Instant 真实后端路由与精确共享额度扣费粒度仍未知。
- **阶段性结论与工程决策**：
  1. 截至 2026-12-26，在本次 Windows 桌面客户端（`26.1218.6710.0`）与个人 Plus 账户测试环境中，未能通过原生 Skill、Skill 插件或本地 MCP 插件实现 ChatGPT Instant 完整调用林迪助手。当前证据倾向于即时模式或会话执行环境的能力限制，但尚未完全排除插件发现、注册及权限差异。
  2. **不将本次失败外推**为“所有用户、所有版本或未来模型均不支持”。
  3. **暂缓正式开发 MCP 与 ChatGPT Plugin**：当前原生 `Skill + CLI` 已满足主要使用需求；不为重复提供相同功能而增加 MCP、Plugin 及双端维护成本。
  4. **不引入公网服务或远程隧道**：避免破坏本地优先、隐私边界与零常驻服务原则。
  5. 全部实验临时插件、临时市场、探针 MCP 与合成数据已卸载清理，脱敏归档保留于仓库外。
- **低成本复核方法与重启研究触发条件**：
  - 仅在满足以下任一条件时重新启动验证：① OpenAI 明确宣布 Instant 支持本地 Skill 执行；② OpenAI 开放 Instant 本地 `stdio` MCP；③ ChatGPT Desktop 插件机制或本地执行权限发生实质变化；④ 出现可信、可复现的同类插件成功案例；⑤ MCP 为其他重要 AI 客户端带来原生 Skill 无法实现的价值；⑥ 真实用户提出具有足够实际价值的兼容性需求。
  - 复核时只需从仓库外归档包解压最小探针，临时注册验证 `tools/call`（带随机验证码与独立日志），测完即卸，无需先开发完整 MCP。

## D-027：2026-12-27｜可选结构化研究扩展架构决策（`v0.8.0`，保持 schema `v11`）
- **English title**: `2026-12-27 — Optional structured-research extension architecture (v0.8.0, schema v11 unchanged)`
- **状态**：已采纳（默认 `disabled`，零核心侵入）
- **决策**：
  1. **旁路扩展而非改库**：新增 `lindy_assistant/structured/` 独立包与 6 个分层 CLI 命令（`structured-status`/`config`/`capture`/`research`/`evidence`/`refresh`），所有配置、QuickKV 摘要缓存、幂等写入台账、研究结果缓存与旁路证据关联均存于 `<DATA_ROOT>/structured_research/`，**不修改核心 `state.db` schema `v11`**。
  2. **公开/私有严格解耦**：公开仓库仅保留通用协议接口与标准库适配器，零私有引擎源码、零个人路径、零领域硬编码；外部引擎（`lindy_engine`）通过 CLI + `capabilities` 契约接入。
  3. **查询前权限拦截**：引擎无 `scope_filter` 能力时 fail-closed 拒绝查询；有效范围为 `ScopeRules ∩ allowed_prefixes`，查询前落地，绝不后置过滤。
  4. **单行多 KV 语义一致性**：经真实 `lindy-engine` `parse_document()` 往返实测发现，同一事件若拆成兄弟列表项会裂解为多条独立记录，导致 `query`/`cross` 与结果字段分离；统一渲染为**单条多键值大纲行 + 下行 `lindy-event-id::` 块属性**，确保 QuickKV 识别、引擎记录聚合与幂等去重三者一致。
  5. **统计证据与知识状态分离**：新增事件、索引重建与词库变更只更新旁路 `evidence_freshness`（`fresh`/`data_updated`/`vocab_changed`/`review_suggested`），绝不将已有核心知识级联标记为 `stale`。
  6. **空 WAL 稳定摘要**：`compute_index_digest()` 仅在 `-wal` 字节数大于 0 时纳入其修改时间，避免只读打开数据库产生空 `-wal` 时误触发缓存失效。
