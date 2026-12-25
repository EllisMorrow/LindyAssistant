[English](AGENT-ONBOARDING.md) · [简体中文](AGENT-ONBOARDING.zh-CN.md)

# 第三方 Agent 零背景接入指南

> **定位**：以 AI Skill 为核心使用入口、以轻量级本地 Python 程序为配套运行基础的个人长期知识与经验助手（不内置 LLM；仅复制 `SKILL.md` 无法独立运行；支持 CLI 独立调用）。从零安装流程统一见 [AGENT-SETUP.md](AGENT-SETUP.md)。  
> 本文档面向**从未参与本项目、看不到历史聊天记录**的新 AI Agent。

## 0. 如果用户尚未安装项目

直接按 [AGENT-SETUP.md](AGENT-SETUP.md) 检测环境并部署；验证时优先运行 `python scripts/demo.py --json`，切勿触碰用户真实笔记或正式目录。

## 1. 先确认你的客户端能力

| 客户端类型 | 当前支持状态 | 使用方式与边界 |
|---|---|---|
| **Skill + CLI** | **已支持** | 联接 `LindyAssistant/` 真源目录，按 Skill 规范调用 `run_lindy.py` |
| **仅 CLI**（有终端、无原生 Skill） | **已支持** | 直接从任意目录运行 `python "<PROJECT_ROOT>/LindyAssistant/run_lindy.py"` |
| **无 CLI 但支持 MCP** | **尚未原生支持** | 当前**未**提供 Lindy Assistant MCP Server；请明确说明限制（注：Skill 编排用户自己的外部 MCP 与“外部 Agent 经 MCP 调用林迪助手”是两件不同的事，详见 [EXTENDING-TOOLS.md](EXTENDING-TOOLS.md)） |
| **仅文件读取或聊天** | 仅可阅读文档 | 无法调用 CLI 或数据库；改为输出手动命令并请用户贴回输出 |

> [!IMPORTANT]
> **隐私与安全边界**：林迪助手提供的是**应用层**授权与知识管理机制，**无法替代**操作系统权限或 Agent 沙箱；拥有独立文件权限的 Agent 仍可能绕过本程序直接读取磁盘。本地存储**不等于**云端模型离线推理。开放真实资料前须由用户确认隐私政策，优先用合成数据完成验证。
> 遇到图片时，不具备视觉能力的客户端必须诚实说明未读，不得编造内容。

## 2. 找到正确的运行入口

### 方式 A：支持原生 Skill 的客户端（如 Codex / Antigravity）

1. 检查客户端 Skill 联接（Junction）是否指向唯一物理真源 `<PROJECT_ROOT>\LindyAssistant`（**不要**复制多份副本，避免版本漂移）：
   ```powershell
   python "<PROJECT_ROOT>\scripts\setup_check.py"
   ```
2. 确认输出中对应客户端 `points_to_repo: true`，然后统一调用：
   ```powershell
   python "<SKILL_DIR>\run_lindy.py" <cmd> ... --json
   ```

### 方式 B：不支持 Skill 的第三方 Agent（直调仓库）

1. 确定 `<PROJECT_ROOT>`（即包含 `LindyAssistant/run_lindy.py` 与 `lindy_assistant/` 的仓库根目录）。
2. 从**任意工作目录**直接通过 Python 启动器调用，无需设置 `PYTHONPATH`（路径含中文或空格时务必加引号）：

| 终端环境 | 示例命令 |
|---|---|
| **Windows PowerShell** | `python "<PROJECT_ROOT>\LindyAssistant\run_lindy.py" status --data-root "$env:APPDATA\LindyAssistant-Trial" --json` |
| **Windows CMD** | `python "<PROJECT_ROOT>\LindyAssistant\run_lindy.py" status --data-root "%APPDATA%\LindyAssistant-Trial" --json` |
| **POSIX Shell (Linux/macOS)** | `python3 "<PROJECT_ROOT>/LindyAssistant/run_lindy.py" status --data-root "$HOME/.local/share/lindy-assistant-trial" --json` |

> **环境变量提醒**：PowerShell 中 `%APPDATA%` 不会自动展开，请使用 `$env:APPDATA`；CMD 使用 `%APPDATA%`；POSIX 使用 `$HOME` 或显式路径。

## 3. 物理写入语义：哪些命令真的“零写入”

不要把所有查询命令都笼统当作“物理零写入”。以当前源码行为为准：

| 级别 | 命令 | 实际本地副作用 |
|---|---|---|
| **真正只读（不建目录、不建库；注：`recall` 在可写且索引脏/缺失时可能维护派生 `knowledge_fts`）** | `scripts/setup_check.py`、`status`、`doctor`、`graph-list`、`tool-status`、`rules-show`、`task-list`、`task-show`（未建库时不打开 SQLite）、`recall`（未建库时不打开 SQLite；不改知识事实，严格物理零写入须用 `mode=ro`）、`cue-list`（未建库时不打开 SQLite）、`tool-locate`、`qkv-search`、`tine-doctor`、`backup-verify` | 不调用 `ensure_dirs`，在未初始化目录返回 `initialized: false` 与 `env_state`（区分 `missing_dir`/`empty_dir`/`config_only_no_db`/`db_corrupt`/`unverified_restore`/`initialized`） |
| **按需缓存** | `read-batch`、`read`、`image-hash` | 索引未命中时可能写入 `<cache_root>` 缓存；不创建正式知识或修改原始笔记 |
| **可能创建或迁移 SQLite** | `discover`、`scan` | 显式扫描或发现时调用 `open_store(state.db)`；遇到旧版 schema 会先生成 `.bak-v<N>` 再升级；不会修改原始笔记 |
| **明确写入** | `graph-add`/`default`/`remove`/`relocate`、`tool-set`、`rules-set`、`scan`、`ingest`、`correct`、`task-save`、`backup-export`、`backup-restore` | 写入 `data_root` 对应 JSON / SQLite / 派生 Markdown / 备份包（`graph-add` 会同时生成 `instance.json`） |

> **硬规则**：未经用户明确授权，**不要**自动执行 `graph-add`、切换正式库、`rules-set` 放宽规则、`ingest`/`correct`、`task-save` 或 `--force` 强制绑定。

## 4. 首次接手已有实例的最短安全流程

在用户提供目标 `<DATA_ROOT>`（或 `--trial`）与可选 `<TASK_ID>` 后，按顺序核验：

1. **确认环境、版本与实例身份**
   - `python "<LAUNCHER>" status --data-root "<DATA_ROOT>" --json`
   - 核对：`version`（预期 `0.3.34`）、`schema_version`（`11`）、`initialized`、`env_state`、`env_mode`、`data_root`、`instance_id`（确认未串库）。
2. **确认图谱与身份验证状态**
   - `python "<LAUNCHER>" graph-list --data-root "<DATA_ROOT>" --json`
   - 核对：`graph_id`、`available` 与 **`binding_verified`**（若为 `false`，停下提示需先通过 `graph-relocate` 核验身份，**不要**绕过）。
3. **确认持久权限边界**
   - `python "<LAUNCHER>" rules-show --data-root "<DATA_ROOT>" --json`
   - 只允许读取 `core_pages` / `progressive_pages` 正文（`reference` 仅临时参考；`catalog_only` 与 `exclude` 严禁读正文）。
4. **按需执行轻量增量检查（非零写入）**：
   - `status`/`graph-list`/`rules-show`/`task-show`/`recall` 仅读取上次 `scan` 的状态，不会发现磁盘最新改动。
   - 若已初始化且 `binding_verified: true`、`available: true`，**且用户未要求“严格只读 / 不扫描”**，新会话首次调用且即将用知识研究时，默认先执行一次普通 `scan`（会更新本地索引、状态与图片 `verified_at`）。同一会话短时间连续交互不重复扫描。
   - 无实质变化无需冗长汇报；出现变化或异常（`graph_path_unavailable`/`graph_binding_unverified`/`mass_missing_detected`/`read_failed`/图片异常/同名冲突/扫描失败或部分完成）必须主动提醒。
5. **接续任务检查点**
   - `python "<LAUNCHER>" task-list --data-root "<DATA_ROOT>" --json`
   - `python "<LAUNCHER>" task-show --task-id "<TASK_ID>" --data-root "<DATA_ROOT>" --json`
   - 查看已完成项、待办、关联 `knowledge_id`、待解问题与 `stale_sources`。
6. **分别读取正式知识与候选知识**
   - 默认正式知识：`recall --compact --data-root "<DATA_ROOT>" --json`
   - 宽泛探索先看 L0 极简目录：`recall --catalog --data-root "<DATA_ROOT>" --json`（仅作存在性提示，非事实依据），需要低成本筛选再用 `recall --cards --include-candidates --data-root "<DATA_ROOT>" --json`，选定 ID 后用 **`recall --compact --include-candidates --id <ID...> --data-root "<DATA_ROOT>" --json`** 展开（**保持与 L1 相同的 `--include-candidates` 范围**，以免遗漏候选；仅用户要求只查正式知识时去掉；简单问题可直接一次召回）。
   - 含候选知识分区：`recall --include-candidates --compact --max-chars 8000 --data-root "<DATA_ROOT>" --json`
   - **涉及例外、冲突、执行与历史经验时**：按需联合查询 `--layer judgment` 与 `--layer case`（也可按专题拆分并使用 `--exclude-ids` 去重），避免 8000 字符默认预算把案例截断。
   - **区分历史未读声明与当前全库状态**：勿因默认正式召回为空就认定无研究成果，也勿把早期条目里的“当时未读”当成当前全局状态。
   - 检查 `budget.omission_reason`（若为 `budget` / `limit` / `budget_too_small`，按需分批或调高上限，切勿隐瞒遗漏）。

## 5. 多 Agent 共享与安全协作规则

- **确认实际目录与实例**：所有客户端调用前核对 `data_root`、`cache_root`、`instance_id`、`graph_id`、`version` 与 `binding_verified`（**不能只靠 `instance_id` 相同判断**，因为复制出的实验副本可能沿用相同 `instance_id`）；多图谱并行时**显式传 `--graph <NAME_OR_ID>`**。
- **标记贡献者**：写入知识、纠正或检查点时传 `--agent <CLIENT_NAME>`（或设 `LINDY_AGENT`）。该字段**仅用于追溯来源，不是权限凭据，也不代表天然可信度**。
- **防重复与防污染**：多轮检索传 `--exclude-ids <已读ID或前缀>`；AI 推断和 `candidate` **不得**被当作用户原始经验，两个 Agent 意见一致也不等于独立事实证据。
- **并发与乐观锁**：
  - 遇 `status: "busy"` 时短暂等待后重试。
  - 更新既有检查点：`task-save` 必传最新 `--expected-rev <N>`。
  - 修订既有知识或人工纠正：必先 `recall --include-candidates --id <SHORT_OR_FULL_ID>` 读取完整 36 位 `knowledge_id` 与最新 `revision`，再传 `--revise-id <FULL_ID> --expected-rev <N>`（**短 ID 仅用于查询，修改一律用完整 ID**）。
  - **未传参数保留**：修订时未传 `--evidence-*` / `--conditions` / `--exceptions` / `--unverified-notes` 默认保留既有值并重验权限（主来源变更时须显式确认证据）；传 `--evidence-json "[]"` 才清空补充证据。
- **权限撤销与来源过期**：`rules-set` 撤权后立即隔离受限项并脱敏派生 Markdown；遇到 `source_changed_on_disk_rescan_required` 时须重新 `scan` 并重新 `read` 后再写入；已 `isolated` 项不可通过修订或 `--supersedes-id` 复活。
- **区分四种写入语义**：新建知识（`ingest` 无 `--revise-id`） / 修订已有知识（`ingest --revise-id <FULL_ID> --expected-rev <N>`） / 新知识替代旧知识（`--supersedes-id`） / 人工纠正（`correct`，仅用户明确纠正时触发）。

## 6. 可直接复制的通用提示词模板

> 使用时将 `<...>` 替换为实际占位值；不要在公开场所填入真实私人路径或敏感内容。

### 模板 1：新 Agent 第一次接入项目

```text
请作为新接入的 AI Agent，先阅读仓库中的 docs/AGENT-ONBOARDING.md 与 AGENTS.md。
使用启动器：python "<PROJECT_ROOT>/LindyAssistant/run_lindy.py" <cmd> --data-root "<DATA_ROOT>" --json
先执行 status、graph-list、rules-show、task-list（不要写入数据、不要注册图谱、不要放宽规则），汇报当前版本、实例ID、图谱状态、权限范围及现有任务。
```

### 模板 2：只读接手现有任务

```text
请使用林迪助手只读接手任务 "<TASK_ID>"（数据目录："<DATA_ROOT>"）。
先运行 task-show 与 recall --include-candidates --compact，汇报已完成内容、待办事项、正式与候选知识边界以及遗漏/过期提示。本轮禁止写入知识、修改检查点或读取未授权页面/图片。
```

### 模板 3：根据已有知识回答用户问题

```text
请使用林迪助手在 "<DATA_ROOT>" 中围绕问题 "<QUESTION>" 检索（优先 recall --compact --include-candidates，必要时用 --exclude-ids 去重及 recall --include-candidates --id 回查完整证据）。
回答时严格区分：人工纠正 / 正式知识 / 候选知识 / AI 推断，并说明来源、适用条件、例外与未验证限制；无证据时直说无证据。
```

### 模板 4：经授权学习和沉淀新知识

```text
经用户授权，请在 "<DATA_ROOT>" 的允许页面范围内读取 "<PAGE_LIST>"，先阅读 LindyAssistant/LEARNING_GUIDE.md。
使用 --agent "<CLIENT_NAME>" 将可独立复用的体系地图（map）、判断方法（judgment）与案例（case）按需写入候选知识（--kind candidate），保留条件、例外、真实块定位与未验证范围；涉及图片时区分直接观察、图内标注、用户说明与推断（无视觉能力请诚实说明）。完成后更新检查点 "<TASK_ID>"（携带最新 --expected-rev）。
```

### 模板 5：多 Agent 独立审核与接力

```text
请作为独立审核 Agent，在不看此前聊天记录的情况下，使用 "<DATA_ROOT>" 检查任务 "<TASK_ID>" 及关联候选知识。
先只凭召回结果输出独立理解，再按授权用 read-batch --no-expand 核对原文，评估准确度、遗漏、条件例外完整性与粒度。如获准修订已有知识，必须先用 recall --include-candidates --id 获取完整 UUID 与最新 revision，再传 --revise-id 与 --expected-rev。
```

### 模板 6：新电脑迁移后核验

```text
我已在 "<NEW_DATA_ROOT>" 恢复林迪助手备份。请按 docs/MULTI-AGENT-AND-MIGRATION.md 执行核验：
1. 运行 status、graph-list、rules-show，确认 instance_id 与 binding_verified。
2. 若图谱待验证，提示我核实 "<GRAPH_DIR>" 身份后运行 graph-relocate（如报签名不重合但内容指纹一致，暂停等待我确认，切勿盲用 --force）。
3. 核验 task-list、recall --include-candidates --compact 与 doctor --deep，汇报仍需重配的外部工具或 query_aliases。
```
