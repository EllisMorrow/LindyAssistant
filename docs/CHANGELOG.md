# 变更记录（CHANGELOG）

> 本仓库为林迪助手第一代完整基线的干净起点；以下保留面向用户与维护者的核心版本摘要与数据库 schema 兼容性说明。

## v0.3.35 — 第二阶段：低成本认知继承与检索/检查点规范强化（schema 保持 `v11` / `FTS_INDEX_VERSION="4"`）

### 变更摘要

- **`recall --cards` 暴露版本号 `r`**：L1 索引卡新增 `r` 字段（约 6 字节/卡），跨 Agent 仅凭 L1 即可低成本识别同数量原地修订与例外补充。
- **Stage-C 长句回退过滤无实义虚词二元组**：在 `search_index.py` 新增小型领域无关的 `_STAGE_C_STOP_BIGRAMS`（仅作用于 `n >= 7` 长句宽松回退，不影响精确检索与短词），消除无关长问句与口语型 `phenomenon_cue` 间的虚词二元组误碰撞。
- **Skill 与学习指南固化**：
  - `LindyAssistant/SKILL.md`：明确日常正式模式默认不传 `--data-root`/`--trial`、`--topic` 为精确匹配、事件触发式长上下文恢复、检查点字段契约、以及实质修订后按需刷新 `stale` 线索。
  - `LindyAssistant/LEARNING_GUIDE.md`：新增第 10 节（触发式认知导航 `map` 写法与撤权连坐权衡、`phenomenon_cue` 短语纪律与 `stale` 刷新、专家判断深化清单、检查点字段契约与 `primary_fingerprint` 提醒）。
  - `docs/CLI-REFERENCE.md`：对齐 `--cards` 的 `r` 字段、`--topic` 精确匹配说明与 `task-save` 字段契约。
- **新增回归测试**：`tests/test_phase2_cognitive_inheritance.py`（共 `47` 套回归测试，schema 不变无需数据库迁移）。

## v0.3.34 — 第一代正式基线（schema `v11` / `FTS_INDEX_VERSION="4"`）

### 核心能力与兼容要点

- **权限与隐私隔离**：五类页面权限（`exclude` 绝对优先）、持久化规则作为授权上限（稀疏 `reference_pages` 收窄严格生效）、检查点 `mode=ro` 鉴权与受限自由文本隐藏（`conn=None` fail-closed）、规则损坏/意外缺失 fail-closed（`rules_unreadable` / `rules_missing_unexpectedly`）、运行期 `is_inside_repo()` 硬拒绝向源码仓库写入用户数据或缓存。
- **知识治理与可信度**：对话与非对话 `ai_inference` 默认均落为 `candidate`；未显式授权禁止静默升格为正式类型/分区；历史未认可 `ai_inference+active` 记录在读取时零修改保守归入候选分区并附诊断；撤回与隔离条目禁止修订复活。
- **检索与主动召回**：FTS5（`FTS_INDEX_VERSION="4"`，经纯派生 `fts_rowid_map` 解耦隐式 `rowid`，抗 `VACUUM` 重排并支持 O(log N) 单行删除）+ Unicode/CJK 安全英文缩写边界（修复 `.NET` 等前导点符号分词）+ 稀疏检索线索（`alias` / `phenomenon_cue` / `confusable`）+ L0 `--catalog` / L1 `--cards` / L2 `--compact` 分层召回（对称支持 `--formal-only` / `--include-candidates` / `--candidates-only`）。
- **数据迁移与备份一致性**：`backup-export` 跨文件快照一致性重试与 `manifest.json` 规则摘要；`backup-restore` 拒绝高于程序支持的 schema 版本、仅允许恢复至全新空目录、遇意外缺失规则拒渲派生 Markdown。
- **提交隐私保护**：新增标准库脚本 `scripts/privacy_check.py` 与可版本化 `.githooks/pre-commit`（支持外部私人敏感词文件，检查暂存区与 Git 身份）。
- **文档与 Skill**：精简 `LindyAssistant/SKILL.md` 并内置“决定性差异核对”；统一 Level 1–6 官方定义（区分 L0–L3 召回层）；明确 Tine 非必需及 `pages/` + `journals/` 目录边界；更新 32 个 CLI 子命令文档。

### 数据库 Schema 兼容性概要（自动升级前生成 `.bak-v<N>` WAL 备份）

| Schema | 引入关键能力 | 兼容说明 |
|---|---|---|
| `v8` | 多证据来源表与修订乐观锁基础 | 旧版程序拒开更高版本库 |
| `v9` | 已学习图片 SHA-256 证据追踪（`image_evidence`） | `v9 → v11` 经隔离副本验证完整无损 |
| `v10` | 稀疏检索线索表（`knowledge_cues`） | 独立表，不改写事实正文与事实 `revision` |
| `v11` | 单调线索版本表（`knowledge_cue_meta`） | 清空线索不回退 `cue_rev`；缺失时拒写保护 |
