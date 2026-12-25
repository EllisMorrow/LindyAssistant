# PROGRESS.md｜项目当前基线

> 基线版本：**`v0.3.35`**（SQLite schema **`v11`**，`FTS_INDEX_VERSION="4"`）— 第一代基线之上完成第二阶段低成本认知继承强化。

## 当前状态

- **核心架构**：AI Skill 入口 + 轻量本地 Python 3.10+ 标准库程序 + SQLite（WAL）+ 派生 Markdown（零第三方运行依赖）。
- **已就绪能力**：五类权限与授权上限、即时撤权隔离、多证据与图片 SHA-256 追踪、对话记忆与显式审批升格门禁、乐观锁修订与非破坏性撤回、FTS5 稳定行映射（`fts_rowid_map`）+ 稀疏检索线索、分层主动召回（L0–L3）、检查点自由文本隐私保护、跨文件快照一致备份与迁移恢复、以及提交前轻量隐私检查（`scripts/privacy_check.py` + `.githooks/pre-commit`）。
- **回归测试**：**47 套**脱敏合成测试（`tests/test_*.py`），全部使用独立临时目录。
- **许可证状态**：当前保持私有仓库，**尚未选定开源许可证**。

## 后续方向

- 进入长期真实使用驱动阶段，围绕 Level 1–6 能力框架（见 [README.md](README.md) 与 [docs/ROADMAP.md](docs/ROADMAP.md)）按真实痛点克制演进，不提前堆叠重型基础设施。
