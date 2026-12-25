[English](MULTI-AGENT-AND-MIGRATION.md) · [简体中文](MULTI-AGENT-AND-MIGRATION.zh-CN.md)

# 多 Agent 协作与知识资产迁移指南

> 目标：**多个大脑，共用一套长期记忆**。所有文档使用占位符，严禁写入真实路径、凭据或私人知识。

## 1. 统一数据资产总表：什么需要迁移，什么可以重建

| 资产 | 存储位置 | 核心长期资产 | 可自动重建 | `backup-export` 默认包含 | 需显式参数 / 单独迁移 | 删除影响 |
|---|---|---|---|---|---|---|
| **程序与 Skill 文件** | `<PROJECT_ROOT>\` | 否（代码可重取） | 可重装 | 否 | 单独克隆/解压 | 客户端找不到入口 |
| **正式知识库（含对话记忆/人工纠正/图片指纹/稀疏检索线索 `knowledge_cues`）** | `<data_root>\state.db` | **是** | **否** | **是** | — | **永久丢失知识与线索资产** |
| **派生检索索引（`knowledge_fts`）** | `<data_root>\state.db` 内派生表 | 否 | **是**（`index-rebuild`） | 随 `state.db` | 无需 AI 重学 | 下次自动重建 |
| **实例标识 / 图谱注册** | `<data_root>\instance.json`、`graphs.json` | **是** | 否 | **是** | — | 需重新绑定图谱 |
| **权限规则 / 任务检查点** | `<data_root>\rules\`、`checkpoints\` | **是** | 否 | **是** | — | 丢失授权与接力进度 |
| **本机工具配置** | `<data_root>\config.json` | 否（本机路径） | 可重配 | 否 | 仅 `query_aliases` 可配 `--include-query-aliases` | 工具路径需重设 |
| **个人工具说明** | `<data_root>\USER_TOOLS.md`（或仓库外唯一权威文件） | 个人工作流偏好 | 否 | 否 | `--include-user-tools`（敏感扫描） | 丢失调度约定 |
| **默认目录定位** | `<APPDATA>\LindyAssistant\bootstrap.json` | 本机指向配置 | 可重写 | 否 | 换机后按新路径重设 | 回退至默认目录 |
| **缓存与日志 / 派生 Markdown** | `<cache_root>\`、`<data_root>\knowledge\` | 否 | **是** | 否 | 无需迁移 | 下次自动重建 |
| **日常与基线备份** | 独立 `<BACKUP_DIR>\` | 恢复保险 | 否 | 否 | 异盘/异地保管 | 失去回滚能力 |
| **原始笔记与图片** | 你的 Logseq/Tine 图谱目录 | **是（独立资产）** | **否** | **否** | **须单独备份迁移** | 无法核验原文/图片 |
| **历史实验数据库** | 独立实验目录 | 对照档案 | 否 | 否 | 单独归档，勿混入正式库 | 失去历史对照 |

> **安全提醒**：备份归档包含个人知识、对话记忆、纠正与规则，必须私密保管，**严禁**提交到任何 Git 仓库。**同一块物理硬盘内的备份不能防止整盘损坏**；正式数据目录与原始笔记目录是两类不同资产，迁移一类不代表另一类已迁移。**不要**用普通网盘实时同步正在使用的 SQLite 数据库。

## 2. 常见协作与迁移场景

### 场景 1–2：加入第二、第三个 Agent / 更换客户端继续使用

1. 若支持原生 Skill，创建指向唯一物理真源 `<PROJECT_ROOT>\LindyAssistant` 的联接（见 [INSTALLATION.md](INSTALLATION.md)）；不支持 Skill 的客户端直接运行 `python "<PROJECT_ROOT>/LindyAssistant/run_lindy.py"`（见 [AGENT-ONBOARDING.md](AGENT-ONBOARDING.md)）。
2. 在每个客户端运行 `status --json` 核对 `instance_id`、`data_root`、`schema_version`、`version`、`env_mode` **完全一致**，避免串库或版本混用。
3. **隐私提示**：数据在本地不代表第三方 AI 推理在本地。向新客户端开放真实资料前，请先确认其模型隐私与数据保留策略，建议先用合成数据完成接入验证。

### 场景 3–4：同一电脑更换项目安装目录

1. 移动仓库目录后，运行只读检查脚本 `python "<NEW_PROJECT_ROOT>\scripts\setup_check.py"` 识别失效联接（脚本不会自动重建联接）。
2. 按 [INSTALLATION.md](INSTALLATION.md) 删除旧联接并手动重建指向 `<NEW_PROJECT_ROOT>\LindyAssistant` 的联接，再重跑 `setup_check.py` 确认；长期知识库（`<data_root>`）不受影响。

### 场景 5：迁移原始笔记目录

```powershell
python "<SKILL_DIR>/run_lindy.py" graph-relocate --name "<GRAPH_NAME>" --path "<NEW_GRAPH_DIR>" --trial --json
```

- 保留原 `graph_id`、知识与人工纠正，不会因旧路径消失而误删历史知识。
- 若返回 `identity_mismatch`（如超大图谱下出现结构签名重合度偏低但内容/块指纹一致）或 `confirmation_required`（原目录仍存在），**不要默认加 `--force`**；请先人工确认确为同一图谱后再决定是否显式强制绑定。

### 场景 6–7：迁移个人长期知识数据库到新电脑（用户名/盘符/路径变化）

```powershell
# 旧电脑：导出 WAL 一致性迁移包（默认不导出 config.json 与 USER_TOOLS.md）
# 可按需显式加入：--include-query-aliases --include-user-tools（会先执行敏感信息模式检查）
python "<SKILL_DIR>/run_lindy.py" backup-export --out "<BACKUP_DIR>\lindy-backup.zip" --json

# 新电脑：先离线校验归档完整性与 schema 兼容性
python "<NEW_LAUNCHER>" backup-verify --archive "<BACKUP_DIR>\lindy-backup.zip" --json

# 新电脑：恢复到全新空目录（永久拒绝覆盖非空目录；旧 --force 参数已弃用并忽略）
python "<NEW_LAUNCHER>" backup-restore --archive "<BACKUP_DIR>\lindy-backup.zip" --target-data-root "<NEW_EMPTY_DATA_ROOT>" --json

# 新电脑：逐个核验并重新绑定原始笔记库（恢复后所有图谱默认为 binding_verified: false）
python "<NEW_LAUNCHER>" graph-relocate --name "<GRAPH_NAME>" --path "<NEW_GRAPH_DIR>" --data-root "<NEW_DATA_ROOT>" --json

# 新电脑：联合核验正文与已绑定图片完整性（确认未丢图/换图）
python "<NEW_LAUNCHER>" scan --recheck-images --data-root "<NEW_DATA_ROOT>" --json

# 新电脑：联合确认 data_root、instance_id、graph_id、binding_verified 均符合预期
python "<NEW_LAUNCHER>" status --data-root "<NEW_DATA_ROOT>" --json
python "<NEW_LAUNCHER>" graph-list --data-root "<NEW_DATA_ROOT>" --json

# 新电脑：按需用 tool-set 重配外部工具，并运行 doctor --deep 验证
# 若导出了 USER_TOOLS.md，恢复后暂存于 USER_TOOLS.imported.md（不会自动生效或授权），请人工核验路径后再决定是否改名启用
# 提示：建议固定维护唯一权威的 USER_TOOLS.md（如仓库外独立私人目录或正式 <data_root>/USER_TOOLS.md），另一处仅作导出/备份副本，避免长期漂移。
```

### 场景 8–10：旧版本升级、恢复失败与多客户端版本不一致

- **旧版本升级**：建议先 `backup-export` 再更新仓库。`open_store` 在 schema 升级前自动生成 `.bak-v<N>` 备份，并拒绝打开更高版本数据库。
- **恢复失败处理**：因仅恢复到空目录，失败不会破坏原有数据；排查归档损坏（`backup-verify`）或目标非空问题后，换用新空目录重试。
- **多客户端版本不一致**：保持单一物理仓库真源，禁止在多个客户端各自拷贝不同版本的 `LindyAssistant/`；若发现 `version` 不一致，先统一升级再执行写入。

## 3. 跨 Agent 任务接力与并发保护

```powershell
# 1. 查看已有检查点及来源新鲜度（自动隐藏已 exclude 页名）
python "<SKILL_DIR>/run_lindy.py" task-list --trial --json
python "<SKILL_DIR>/run_lindy.py" task-show --task-id "<TASK_ID>" --trial --json

# 2. 更新检查点（必传 --expected-rev，防静默覆盖彼此进度）
python "<SKILL_DIR>/run_lindy.py" task-save --task-id "<TASK_ID>" --goal "<GOAL>" --topic "<TOPIC>" `
  --completed "<P1>" --pending "<P2>" --next-step "<NEXT>" --expected-rev 1 --agent "<CLIENT>" --trial --json
```

- **贡献者标识**：`--agent`（或 `LINDY_AGENT`）**仅用于追溯来源，不构成权限凭据或天然可信度**。
- **知识修订保护**：修订已有知识或人工纠正前必须先 `recall --id` 获取完整 36 位 `knowledge_id` 与最新 `revision`，强制传 `--revise-id <FULL_ID> --expected-rev <N>`；未传证据/条件/例外默认保留既有值并重验权限。
- **并发、备份与撤权（`v0.3.33`）**：
  - SQLite WAL + `busy_timeout=5000` + 原子替换 + 合作文件锁；遇 `status: "busy"` 短暂等待后重试。
  - `backup-export` 对持久化 JSON 与数据库执行跨文件快照一致性校验（并发修改时最多重试 3 次，持续变动时报错退出而非产出撕裂包），`manifest.json` 额外记录 `db_schema_version` 与 `rules_digests`（兼容旧备份）。
  - `backup-restore` 拒绝打开高于当前程序支持的 schema 版本，并在持久化规则损坏或意外缺失（`rules_persisted:<gid>`）时阻止未脱敏渲染派生 Markdown。
  - `rules-set` 撤权即时隔离并脱敏派生 Markdown；持久化规则始终为授权上限（`merge_rules` 不允许旧临时规则重新放行已移除/降级页）。`task-list` 以 `mode=ro` 读取数据库，且 `task-list` 与 `task-show` 在任一引用页面或知识 ID 失权时均会隐藏检查点自由文本（不改写磁盘 JSON）。已 `isolated` 条目不会因放宽规则、修订或 `--supersedes-id` 自动复活。

## 4. 当前不支持

- 多台电脑同时离线修改后的自动双向合并。
- 云端同步服务器或常驻后台服务。
- 自动语义去重与多 Agent 无限循环互审。
