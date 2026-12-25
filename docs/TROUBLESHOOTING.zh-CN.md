[English](TROUBLESHOOTING.md) · [简体中文](TROUBLESHOOTING.zh-CN.md)

# 故障排查与恢复指南

> 完整参数与错误码清单见 [CLI-REFERENCE.md](CLI-REFERENCE.md)。

## 1. 笔记库移动、待验证或签名不匹配

- **`graph_path_unavailable` / `available: false`**：路径失效，**不会**删除历史知识。使用 `graph-relocate --name <NAME> --path <NEW_DIR>` 恢复关联。
- **`graph_binding_unverified`**：执行 `backup-restore` 后所有图谱默认待验证（即使原路径仍存在也须验证一次）。运行 `graph-relocate` 核验后自动解锁。
- **`identity_mismatch`**：如确认结构签名或内容指纹不匹配，**不要**盲目加 `--force`。`v0.3.12` 起结构签名已改为位移不变的 Bottom-k MinHash（并兼容旧版 `v1` 签名自动升级），真实超大图谱在新增/删除少量页或调整子目录后可正常核验；若仍报错，请先核实目标目录是否确为同一笔记库。
- **`confirmation_required`**：原目录仍然存在（可能是独立副本）或缺少足够内容指纹。确认目标无误后再显式处理。

## 2. 知识写入、修订与召回常见错误

| 错误码 / 状态 | 原因 | 处理方式 |
|---|---|---|
| `source_changed_on_disk_rescan_required` | 磁盘原文在 `scan` 后已修改 | 重新 `scan` → 重新 `read` 获取新指纹后再写入 |
| `source_missing_or_moved_rescan_required` | 文件被删或移动 | 核查路径或 `graph-relocate`，再 `scan` |
| `source_ambiguous_rescan_required` | 子目录存在同名冲突页 | 重命名使其唯一后再 `scan` |
| `source_block_missing_on_disk_rescan_required` | 原注册 `id::` 块已从磁盘移除 | 重新 `scan` 并核实证据块 |
| `expected_rev_required_for_revision` | 修订已有知识/纠正未传 `--expected-rev` | 先 `recall --id` 读最新 `revision`，携带后再修订 |
| `revision_conflict` | 其他 Agent 已先更新该记录 | 重新 `recall --id` 读最新内容，合并后重试 |
| `revise_requires_full_id` / `ambiguous_revise_id_use_full_id` | 向 `--revise-id` 传了短 ID | 短 ID 仅用于召回；用 `recall --id` 取得完整 36 位 UUID |
| `revise_target_isolated` | 目标已处于 `isolated` 状态 | 已隔离知识禁止修订复活，保持隔离 |
| `primary_changed_explicit_evidence_required` | 修订改了主来源但未显式传 `--evidence-*` | 显式确认新的补充证据集合（或传 `--evidence-json "[]"`） |
| `duplicate_evidence_source_role_conflict` | 同 `(page, block_id)` 声明了多个角色 | 当前契约下（自 schema `v8` 引入）每块单角色，改为不同块或保留单一角色 |
| `budget_too_small` | `max_chars` 小于空 JSON 包装长度 | 至少设为返回的 `min_budget_for_empty` 或 `min_budget_for_next_item` |
| `status: "busy"` | 其他进程持有短暂文件锁 | 短暂等待后重试 |
| `rules_unreadable` / `rules_missing_unexpectedly` | 持久化规则 JSON 损坏/结构非法，或配置后文件意外丢失 | 运行 `rules-show`/`doctor` 诊断，通过 `rules-set` 或备份恢复（禁止用宽松临时 `--rules` 绕过） |
| `cue_meta_unavailable_restore_from_backup` | 已完成 `v11` 初始化的库中 `knowledge_cue_meta` 意外缺失/损坏 | 系统已拒写线索防止版本回退；用 `doctor` 核实并从完整备份恢复 |

## 2.5 改了原始笔记或图片，但 `recall` 仍返回旧知识

- **原因**：`status`、`task-show` 与 `recall` **只读取上次扫描保存在 SQLite 的状态**，不会主动扫描磁盘。
- **处理**：
  - 普通新增/修改/删除：运行 `scan`（新会话首次调用助手时，Skill 默认会自动执行一次；严格只读模式下不会执行）。
  - 怀疑**同大小 + 同修改时间**的隐蔽替换：正文用 `scan --force-recheck`，已追踪图片用 `scan --recheck-images`（可同时传入）。
  - 提示：目前无后台文件监听服务，也无全局 `last_scan_at` 字段。

## 3. 同步未完成、文件暂时缺失或同名冲突

- **`page_missing:<PAGE>` / `mass_missing_detected:<M>/<N>:possible_sync_or_mount_issue`（持续检测，自 `v0.3.14` 完善）**：磁盘上未排除的授权正文页暂时缺失（如云同步半途、挂载中断或临时改名）。此时 `scan` 不会永久销毁 `catalog_state` 或 `isolated` 人工纠正：受影响非纠正知识暂停为 `stale`（召回拦截）。**只要当前持续缺失的非排除正文页 ≥ 50% 且总数 ≥ 5（不含 `catalog_only` 与显式 `exclude`），后续每次扫描都会持续保持返回 `status: "partial"`（`rc=3`）与 `mass_missing_detected`**，不会因重复扫描而误恢复为健康；直至文件恢复、缺失率降至 50% 以下才解除。原样恢复且指纹一致的条目会自动回到原状态（`active` 或 `candidate`，绝不误升格，也不会复活任何因 `exclude` 规则进入 `isolated` 的条目）；若恢复后内容已改则保持 `stale`。
- **同名冲突（`ambiguous`）**：`read` 在 `auto` 与 `tine` 模式下均拒绝静默读取；`scan` 输出 `ambiguous_page:<NAME>:<COUNT>`（`exclude` 页名绝不回显）。**处理**：重命名冲突文件使逻辑页名唯一，然后重新 `scan`。

## 4. 仓库或 Skill 移动后找不到助手

运行独立脚本定位修复：

```powershell
python "<NEW_PROJECT_ROOT>\scripts\setup_check.py"
```

根据输出中的 `client_links` 删除失效联接并按 [INSTALLATION.md](INSTALLATION.md) 重建 Junction。

## 5. 外部工具移动或超时

- 用 `tool-locate --tool <TOOL>` 查候选，确认后 `tool-set --tool <TOOL> --path <NEW_PATH>`。
- **Tine `doctor` 超时（`tine_cli_timeout_possible_serve_handle_inheritance`）**：桌面端句柄继承可能导致 5s 超时，但 `page show` 仍可能可用；`read --reader auto` 会在必要时降级至本地 Markdown。
- **QuickKV 离线**：`qkv-search` 安全返回 `quickkv_unavailable`，不影响核心功能。

## 6. 数据库版本与备份失败

- **未知更高版本 schema**：`open_store` 主动拒绝打开，避免降级破坏数据。
- **迁移前自动备份**：每次 schema 升级都会生成 `state.db.bak-v<N>`。
- **`backup-restore` 拒绝非空目录**：出于安全考虑，当前实现永久禁止覆盖非空目录（旧 `--force` 参数已弃用、隐藏帮助并被忽略）；先用 `backup-verify` 检查归档，再指定新空目录。
