# AGENTS.md｜AI Agent 快速接手与角色分流指南

> **产品定位**：林迪助手是**以 AI Skill 为核心使用入口、以轻量级本地 Python 程序为配套运行基础**的个人长期知识与经验助手（CLI 可独立调用；不内置大语言模型；仅复制 `SKILL.md` 无法独立运行）。  
> 保持本文件简短。请先判断自己的角色，**按需读取**对应文档，不要一次加载仓库内全部文件。

## 第一步：确认你的角色

| 你的角色 | 应该先读什么 | **不需要**默认读取 |
|---|---|---|
| **使用林迪助手的 Agent**（查询、学习、接续任务、研究笔记） | 1. [docs/AGENT-SETUP.md](docs/AGENT-SETUP.md)（首次部署时）<br>2. [docs/AGENT-ONBOARDING.md](docs/AGENT-ONBOARDING.md)<br>3. [LindyAssistant/SKILL.md](LindyAssistant/SKILL.md)<br>4. 按需：[LindyAssistant/LEARNING_GUIDE.md](LindyAssistant/LEARNING_GUIDE.md) · [docs/CLI-REFERENCE.md](docs/CLI-REFERENCE.md) · [docs/EXTERNAL-TOOLS.md](docs/EXTERNAL-TOOLS.md) · [docs/EXTENDING-TOOLS.md](docs/EXTENDING-TOOLS.md) | `PROGRESS.md`、`DECISIONS.md`、源码与测试 |
| **维护/开发/审核本程序的 Agent** | 1. [PROGRESS.md](PROGRESS.md)<br>2. [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)<br>3. [DECISIONS.md](DECISIONS.md)<br>4. [docs/CLI-REFERENCE.md](docs/CLI-REFERENCE.md)<br>5. 涉及公开或脱敏时读 [docs/OPEN-SOURCE-READINESS.md](docs/OPEN-SOURCE-READINESS.md) | 私人笔记与仓库外个人数据目录 |

## 统一程序入口

- **零 `PYTHONPATH` 调用**（任意工作目录可用）：`python "<SKILL_DIR>/run_lindy.py" <cmd> ...`
- **未安装 Skill 时直调仓库**：`python "<PROJECT_ROOT>/LindyAssistant/run_lindy.py" <cmd> ...`
- **注意环境隔离**：试用传 `--trial`；自定义实验库显式传 `--data-root <DIR>`；**切勿**未获确认就操作正式库。

## 不可违反的硬约束

1. **零私人数据入仓**：代码、文档、测试和提交记录禁止出现真实笔记、个人案例、真实用户名、真实路径、图谱名称、实例/知识 ID、凭据、正式数据库或敏感日志。统一用 `<PROJECT_ROOT>`、`<GRAPH_DIR>`、`<APPDATA>`、`<LOCALAPPDATA>`、`<SKILL_DIR>` 等占位符。
2. **排除规则绝对优先**：`exclude` 不读、不存、不发模型、不回显；`catalog_only` 严禁正文入模型；不得通过引用、嵌入、诊断计数或派生文件绕过。
3. **不修改原始资料与外部工具**：原始笔记与附件严格只读；默认不修改 Tine、Caelune、QuickKV 或用户自有的其他可选研究 CLI/MCP 的源码、数据库、配置或运行状态。
4. **物理写入与授权诚实**：`status`/`doctor`/`graph-list`/`rules-show`/`task-list`/`task-show`/`recall` 现已只读且不会在未初始化目录创建文件夹或 SQLite 数据库（详见 [docs/AGENT-ONBOARDING.md](docs/AGENT-ONBOARDING.md)）；未获授权不得注册新图谱、切换正式库、放宽权限、写入知识或盲用 `--force`。
5. **证据诚实分级**：明确区分“已实测”“合成测试”“源码/文档确认”“尚未实测”“推断假设”；区分正式知识、候选知识与人工纠正；不具备视觉能力时不得假装已理解图片。
6. **修订与防覆盖**：修订已有知识或人工纠正前必须先 `recall --id` 获取完整 36 位 `knowledge_id` 与最新 `revision`，强制传 `--revise-id <FULL_ID> --expected-rev <N>`；短 ID 仅用于查询。
7. **文档同步规范**：后续变更功能、CLI 参数、配置格式或行为边界时，同步更新受影响的文档（至少核对 `PROGRESS.md`、`docs/CHANGELOG.md`、`docs/CLI-REFERENCE.md` 及对应专题文档）。

## 常用验证命令（脱敏合成测试）

- 环境与联接检查：`python scripts/setup_check.py`
- 核心回归抽检：`python tests/test_p0_loop.py` · `python tests/test_p3_3.py` · `python tests/test_p3_3_4.py`
- 全量回归测试：逐个运行 `tests/test_*.py`（当前共 48 套，全部使用独立临时目录）
- 提交前隐私检查：`python scripts/privacy_check.py --staged --check-identity`（启用局部钩子：`git config --local core.hooksPath .githooks`）

## 仓库提交与隐私保护规范

- 禁止将任何用户真实私人笔记、目录路径、真实邮箱、数据库、备份或凭据写入代码、文档与测试；测试统一使用合成样本。
- 修改文档时保持未来可公开标准；提交前必须运行 `scripts/privacy_check.py`，**严禁** AI 擅自绕过（例如 `--no-verify`）或削弱隐私检查。
- 可通过外部文件（`--terms-file` 或环境变量 `LINDY_PRIVACY_TERMS_FILE`）注入个人敏感词列表，严禁硬编码进入公共脚本。
