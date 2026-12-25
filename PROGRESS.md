# PROGRESS.md｜项目当前基线

> 基线版本：**`v0.3.36`**（SQLite schema **`v11`**，`FTS_INDEX_VERSION="4"`）— 新增只读动态概览 `resume`、单跳结构关系提示与可选离线语义增强（默认纯标准库运行，未自动修改正式库）。

## 当前状态

- **核心架构**：AI Skill 入口 + 轻量本地 Python 3.10+ 标准库程序 + SQLite（WAL）+ 派生 Markdown（核心零第三方运行依赖）；可选隔离 `.venv` 运行本地离线语义模型（默认 `Xenova/bge-m3` INT8 ONNX，按需 `AF_PIPE` 驻留、30 分钟闲置自动释放、无网络端口与系统服务）。
- **已就绪能力**：五类权限与授权上限、即时撤权隔离、多证据与图片 SHA-256 追踪、对话记忆与显式审批升格门禁、乐观锁修订与非破坏性撤回、FTS5 稳定行映射（`fts_rowid_map`）+ Stage-C 逻辑否定词保留 + 稀疏检索线索 + `stale_cues` 修订提示、分层主动召回（L0–L3）+ 只读动态 `resume`/`state_token` + L1 `f.corr`/`f.sup_by`/`f.ss` 与 L2 `rel` 单跳结构关系提示、可选离线混合语义 RRF 检索（43 个 CLI 子命令）、检查点自由文本隐私保护、跨文件快照一致备份与迁移恢复、以及提交前轻量隐私检查（`scripts/privacy_check.py` + `.githooks/pre-commit`）。
- **回归测试**：**48 套**脱敏合成测试（`tests/test_*.py`），全部使用独立临时目录。
- **许可证状态**：当前保持私有仓库，**尚未选定开源许可证**。

## 后续方向

- 进入长期真实使用驱动阶段，围绕 Level 1–6 能力框架（见 [README.md](README.md) 与 [docs/ROADMAP.md](docs/ROADMAP.md)）按真实痛点克制演进，不提前堆叠重型基础设施。
