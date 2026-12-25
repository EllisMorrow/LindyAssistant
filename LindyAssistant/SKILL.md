---
name: lindy-assistant
description: 林迪助手（Lindy Assistant）— 本地优先、跨 AI Agent 复用的个人长期知识与经验助手。按自然语言意图触发，不依赖固定口令：只要用户表达出调用“林迪助手/林迪/Lindy”、接续过去研究、查找或保存个人经验/笔记知识/人工纠正、渐进学习个人资料的真实意图即可触发（允许口语化、简称、语序变化及合理语音错字）。仅在讨论本项目本身、询问功能或引用他人指令时不要误触发；明显歧义时简短确认。加载后默认在本会话启用主动长期记忆、按需召回、渐进式学习与任务接力（用户明确要求只读/暂停记忆/不保存时立即优先遵从）。
---

# LindyAssistant Skill（单一物理真源）

> **核心定位**：Skill 指导宿主 AI 学习、主动记忆与接力；须配合 `run_lindy.py` 与 `lindy_assistant/` 运行（不内置 LLM/视觉模型；单拷 `SKILL.md` 无法独立工作）。  
> **会话级持续生效（高优先级）**：一旦本会话加载或调用本 Skill，**主动长期记忆**与**默认增量检查**规范在整个后续会话持续有效——即使用户不再提“林迪助手”、未说“记住/扫描”，或任务已切换/上下文压缩后也应恢复执行。用户明确要求“不保存 / 暂停记忆 / 严格只读 / 不扫描”时，**立即优先遵从**。  
> 单一真源：`<PROJECT_ROOT>/LindyAssistant/SKILL.md`（禁多份拷贝）· 统一入口：`python "<SKILL_DIR>/run_lindy.py" <cmd> ...`  
> 接入指南：[../docs/AGENT-ONBOARDING.md](../docs/AGENT-ONBOARDING.md) · CLI 手册：[../docs/CLI-REFERENCE.md](../docs/CLI-REFERENCE.md) · 细则：[LEARNING_GUIDE.md](LEARNING_GUIDE.md)

## 一、自然语言意图路由

| 用户意图 | 自动执行动作 |
|---|---|
| “列出我的笔记库 / 设默认 / 移动了” | `graph-list --discover [--probe-caelune]` / `graph-add --default` 或 `graph-default` / `graph-relocate`（不确定先确认，勿盲加 `--force`） |
| “学习 / 继续学习 / 深入理解 / 发现遗漏矛盾” | 渐进学习（见 [LEARNING_GUIDE.md](LEARNING_GUIDE.md)）：`status` → `task-show` → `recall --compact --include-candidates` → 缺口处 `scan`/`discover` → 授权 `read`/`read-batch`（大页先 `--outline`） |
| “看看最近改了什么” | `scan [--trial] --json`（隐蔽替换用 `--force-recheck` / `--recheck-images`） |
| “检查遗漏 / 找类似经验” | 日常默认加 `--include-candidates`（仅要求正式知识时全程加 `--formal-only`）：精确问直调 `recall --compact --include-candidates --query <Q>`；宽泛/不确定走 `recall --catalog`（L0 目录提示）→ `recall --cards --include-candidates --queries ...`（L1 无正文卡）→ **`recall --compact --include-candidates --id <ID...>`**（L2 展开，**与 L1 同范围**）→ 必要时 `read`/看图（L3）；不机械强走四层 |
| “继续上次 / 接续其他 Agent” | `status` → `resume --mode daily`（只读概览 + `state_token`）→ `task-list` / `task-show --task-id <ID>` → 按需 `recall --compact --include-candidates`；收尾 `task-save --expected-rev <N> --agent <CLIENT>`（`--completed`/`--pending` 仅填真实页名，待核说明放 `--open-questions`） |
| “语义搜索状态 / 装模型 / 先不装 / 换模型 / 闲置释放 / 立即卸载” | `semantic-status` · `semantic-decline [--snooze-days N \| --reset]` · `semantic-install --model <ID> [--source huggingface\|modelscope\|hf-mirror] --approve-download`（**须先告知模型名/体积/依赖/来源并获用户明确同意，严禁自动下载**）· `semantic-import` / `semantic-verify` / `semantic-switch` / `semantic-rebuild` / `semantic-remove` · `semantic-idle --minutes <N>`（默认 30，`0` 即用即放）· `semantic-unload` |
| “记住纠正 / 撤回或遗忘记忆” | 纠正：`correct`（笔记 `--source-page`，对话 `--dialogue-source`）；撤回：先 `recall --include-candidates --id <ID>` 取完整 UUID 与 `revision`，再 `retract --id <FULL_ID> --expected-rev <N> --reason ...` |
| “权限 / 备份 / 恢复 / 工具重定位 / 体检” | `rules-set`/`rules-show` · `backup-export`/`backup-verify`/`backup-restore`（仅空目录，恢复后 `graph-relocate`） · `tool-locate`/`tool-set` · `doctor [--deep]` |
| 简单闲聊或无需个人库 | 直接回答，不强行读写数据库 |

## 二、默认工作流与复用原则

1. **轻量增量确认 → 召回 → 补读**：
   - 新会话首次调用且库已初始化、`binding_verified: true`、`available: true`（且未要求严格只读/不扫描）时，默认先执行一次普通 **`scan`**（会更新本地索引、状态与图片 `verified_at`，**非零写入**），再取一次极简 **`recall --catalog`**（L0 存在性提示，约 1,200 字符上限，**严禁作事实或决策依据**）。同会话短时连续交互或纯对话记忆不重复扫描。
   - 无实质变化保持静默；发现变化简明提示受影响来源与过期知识；遇 `graph_path_unavailable` / `graph_binding_unverified` / `mass_missing_detected` / `read_failed` / 图片异常 / 同名冲突 / 权限变化 / `rules_unreadable` / `rules_missing_unexpectedly` 时**必须主动报告**，新页面默认 `catalog_only`，禁借扫描扩权。
2. **主动联想与克制边界**：
   - 涉及个人经验/方法/术语、分析/决策/复盘/诊断、可能存在历史案例/纠正、口语/英文/缩写或观点冲突时，按需用互补查询检索；遇 `f.cond`/`f.exc`/`f.img`/`f.sup`、`omitted_corrections` 或 `omitted_with_exceptions` 先展开再下结论。
   - 闲聊/通用问题不反复检索；不凭泛词硬联想；不重复读本会话未变条目；`--topic` 为精确匹配（部分匹配改用 `--query`）；小规模全体系研究可按需一次读精简全集。用户要求“独立分析 / 不受历史干扰 / 暂停记忆 / 只读”时立即遵从；不因召回自动升格候选或 AI 推断。
   - **事件触发恢复**：上下文压缩/会话恢复、长话题切回、提及“上次/按我的方法”、术语不确定或与旧知冲突时，优先按需调用只读 **`resume --mode daily`**（含 `state_token` 与可见统计，零扫盘/零模型）+ 检查点 + 本轮依赖条目与例外；**单点问题直走 `recall --cards` → `recall --compact --id`（勿机械叠加 `resume` 与完整 `--id` 以免浪费字符预算）**。留意 L1 卡 `r` 版本号及 `f.corr`/`f.sup_by`/`f.ss` 标志与 L2 `rel` 单跳结构关系（注：语义高分 ≠ 逻辑一致，否定句同样高相似，必须核对原文条件与例外）。
3. **决定性差异核对（同类概念 ≠ 相同结论）**：
   - 在复用历史经验、案例、纠正或给出判断前，主动核对六项差异：**① 前提与边界条件是否一致 ② 哪些关键变量发生了变化 ③ 是否存在反例或适用例外 ④ 是否有更新的人工纠正/替代记录 ⑤ 来源是否过期或失联（`stale`/图片变更）⑥ 是否缺少关键证据**。遇到“核心词相同但关键条件相反”的情况，宁可明确指出差异与缺失，绝不套用旧结论。
4. **按目标选已有工具并严守限域**：
   - 详细能力与降级见 [../docs/EXTERNAL-TOOLS.md](../docs/EXTERNAL-TOOLS.md) 与用户私有 `<DATA_ROOT>/USER_TOOLS.md`（Tine 大纲/引用/查询、Caelune 混合与 PDF 检索、QuickKV 术语、宿主机视觉推理）。
   - **外部工具授权保护**：林迪助手规则**不会**自动约束外部 MCP/CLI；调用前先确认范围并**查询前限域**，**禁止“全库检索后过滤”**；无法可靠限域则退回 `read`/`read-batch` 或等待授权。
   - 同源资料/事件只计 **1 份原始证据**，不重复计数；仅沉淀高价值新知；渐进学习控制广度/深度/预算（细则见 [LEARNING_GUIDE.md](LEARNING_GUIDE.md)）。
5. **主动长期记忆（不要求每轮写库）**：
   - 出现高价值新经验、稳定偏好、关键决策、失败案例、反例或明确纠正时，先 `recall --include-candidates` 查重，再以 `--dialogue-source` 持久化（AI 推断仅限 `candidate`/`ai_inference`；不伪绑定笔记；拒密钥/敏感信息；实际写入时末尾简短告知；失败须诚实说明；**不做**后台聊天监听）。

## 三、硬规则（不可违反）

1. **权限绝对优先**：`exclude` 不读、不存、不发模型、不回显；`catalog_only` 严禁正文入模型；`reference` 仅作临时参考。持久化规则是授权上限，旧规则参数不得重新放行已移除/降级页面；检查点含任一受限引用时隐藏自由文本。
2. **间接边界与证据约束**：含展开受限依赖（`reference`/`catalog_only`/`exclude`）禁止持久化；含未展开引用/图片但主文完整时仅允许 `--kind candidate --primary-only --independent-primary-evidence` 存候选。`external_reference` 仍须有效图谱来源页（禁伪绑定）；候选转 `user_principle` 须满足来源完整性与修订校验，不得仅靠 `--user-approved` 绕过。
3. **重大缺失警告**：`mass_missing_detected`（`rc=3`/`partial`）须提醒样本不完整，禁下全局统计结论或删旧知识。
4. **来源、图片与诚实分级**：无证据直说无证据；严格区分**人工纠正 / 正式原则 / 个人经验 / 历史观点 / 外部参考 / AI 推断**；核对 `--source-block-id` 禁借无关 UUID；区分截断与缺失；无视觉能力禁装看图；图片 SHA-256 仅证文件一致，**不代表已完成或理解正确**。
5. **隔离与防误建**：日常正式模式**不传** `--data-root`/`--trial`（走 `bootstrap.json`）；试用加 `--trial`，指定实例才加 `--data-root <DIR>`。`status`/`doctor`/`graph-list`/`rules-show`/`task-list`/`task-show`/`recall` 只读不建库；`ambiguous` 在 `auto`/`tine` 下均拒读；`--offset`/`--limit-chars` 仅配 `--no-expand`。
6. **修订与并发**：修订已有知识及人工纠正必须先 `recall --include-candidates --id <ID>` 取完整 36 位 UUID 与最新 `revision`，强制 `--revise-id <FULL_ID> --expected-rev <N>`；未传证据/图片/条件/例外默认保留，传 `"[]"` 才清空。实质修订后旧检索线索自动标 `stale` 并返回 `stale_cues`，须按需 `cue-set` 刷新。候选/AI 推断不得冒充多重独立证据；多图谱并发显式传 `--graph <NAME_OR_ID>`。
7. **可选离线语义增强（免维护、严禁强装）**：核心默认纯标准库运行；仅在 `status`/`resume` 返回 `semantic_install_prompt.should_prompt=true` 时，**本会话最多简短提醒一次**（含模型体积约 586 MB + 依赖约 150 MiB），**绝不阻塞或暂停原任务，未回复≠同意**，用户忽略则继续原任务；暂不装用 `semantic-decline --snooze-days 7`，不再提醒用 `semantic-decline`。已启用后语义向量在 `recall --cards` 前**自动增量同步**（无须要求用户手动提醒同步；大批量分批处理并保留 FTS5）。单跳 `rel` 仅覆盖 4 类结构关系，**不含**跨条目独立决定性反例关系。

## 四、按需延伸阅读

- **部署 / 外部工具 / 扩展**：[../docs/AGENT-SETUP.md](../docs/AGENT-SETUP.md) · [../docs/EXTERNAL-TOOLS.md](../docs/EXTERNAL-TOOLS.md) · [../docs/EXTENDING-TOOLS.md](../docs/EXTENDING-TOOLS.md) · [../examples/USER_TOOLS.example.md](../examples/USER_TOOLS.example.md)
- **接入 / 43 个子命令 / 提炼规范**：[../docs/AGENT-ONBOARDING.md](../docs/AGENT-ONBOARDING.md) · [../docs/CLI-REFERENCE.md](../docs/CLI-REFERENCE.md) · [LEARNING_GUIDE.md](LEARNING_GUIDE.md)（仅学习/蒸馏/审查时加载，普通查询勿读）
