[English](AGENT-SETUP.md) · [简体中文](AGENT-SETUP.zh-CN.md)

# 通用自适应部署指南（AGENT-SETUP）

> **定位**：供陌生 AI Agent 在新电脑从零部署、验证并安全接入林迪助手（**AI Skill 为核心入口、配套同仓库本地 Python 程序**；仅复制 `SKILL.md` 无法独立运行）。  
> **安全铁律**：不自动下载或安装未知软件、不修改全局 `PATH`、不覆盖已有配置、不扫描整个磁盘、不触碰私人笔记或正式目录。

## 1. 第一步：确认客户端能力与环境

| 客户端类型 | 当前支持状态 | 推荐接入方式 |
|---|---|---|
| **Skill + CLI**（如 Codex、Antigravity、已验证的本地非即时桌面模式） | **已支持** | 创建指向 `<PROJECT_ROOT>\LindyAssistant` 的联接，经 Skill 路由调用 `run_lindy.py` |
| **ChatGPT Instant 即时模式**（桌面端） | **本次测试未通（`2026-12-26`）** | 能安装或 `@` 选中插件不代表具备本地执行权限；建议改用 Codex 或已验证的本地非即时模式（见 `DECISIONS.md` `D-026`） |
| **仅 CLI**（支持终端，无原生 Skill） | **已支持** | 直接调用 `python "<PROJECT_ROOT>/LindyAssistant/run_lindy.py" <cmd> --json` |
| **无 CLI 但支持 MCP** | **尚未原生支持** | 当前林迪助手**未**提供原生通用 MCP Server；请如实告知限制，勿宣称已支持 |
| **仅文件读取或普通网页聊天** | 仅可阅览文档 | 无法执行 CLI 或连接 SQLite；改为向用户输出逐步手动命令并请求贴回结果 |

同时探测以下基础项：

- **联网 / 下载**：无网时改用用户提供的离线 ZIP 或本地目录。
- **目录联接 / 符号链接**：无权限时勿只复制 `SKILL.md`，改用 CLI 直调模式。
- **视觉能力**：不具备时遇图片诚实说明未读。
- **操作系统与终端**：PowerShell `$env:APPDATA` · CMD `%APPDATA%` · POSIX `$HOME`（**Linux/macOS 或无 `APPDATA` 环境调用 CLI 必须显式传 `--data-root <DIR>`**；默认模式与 `--trial` 依赖 `APPDATA`）。
- **笔记目录结构**：确认目标目录包含 `pages/` 或 `journals/`（不扫描任意扁平文件夹，Tine 非必需，详见 [EXTERNAL-TOOLS.md](EXTERNAL-TOOLS.md)）。
- **管理员权限**：严禁擅自提权；优先用户级目录与临时目录验证。

## 2. 第二步：检查是否已存在有效安装（优先复用）

1. 检查 `<PROJECT_ROOT>` 是否同时包含 `LindyAssistant/SKILL.md`、`LindyAssistant/run_lindy.py` 与 `lindy_assistant/__main__.py`。
2. 若已存在，运行**只读**检查脚本（不会自动创建或修改联接）：
   ```powershell
   python "<PROJECT_ROOT>/scripts/setup_check.py"
   ```
3. 若 `points_to_repo: true` 且 `python_supported: true`，**直接复用**并跳至第 6 步验证。
4. 若已有共享数据实例，先核对 `status --json` 的 `instance_id`、`version`、`schema_version`，避免串库。

## 3. 第三步：检测 Python 与 `sqlite3`

- **Windows**：`python` → `py -3` → `python3`；**Linux / macOS**：`python3` → `python`。
- 验证：`<PY_BIN> -c "import sys, sqlite3; print(sys.version_info[:3], sqlite3.sqlite_version)"`
- 缺失或低于 3.10 时引导用户前往 [python.org/downloads](https://www.python.org/downloads/)（未授权不自动安装、不改全局 `PATH`）；缺 `sqlite3` 时提示安装系统对应标准库包。

## 4. 第四步：获取完整项目仓库

- **私有仓库阶段**：须由用户提供有权限的仓库地址或离线 ZIP，勿虚构公开下载地址。
- **有 Git**：在用户指定父目录执行 `git clone "<REPO_URL>" "<PROJECT_ROOT>"`。
- **无 Git**：使用用户提供的离线 ZIP / 本地目录（Git 官方入口：[git-scm.com](https://git-scm.com/)）。
- 解压/定位后复核 `LindyAssistant/`、`lindy_assistant/`、`scripts/`、`examples/` 均齐全。

## 5. 第五步：安装 Skill 入口或采用 CLI 模式

- **支持 Skill 的已知客户端**（Codex / Antigravity 路径与 `mklink /J` 命令统一见 [INSTALLATION.md](INSTALLATION.md)）：创建指向唯一物理真源的联接，禁止复制多份副本。
- **不支持 Skill 或不支持联接**：直接记录 `<PROJECT_ROOT>\LindyAssistant\run_lindy.py` 作为 CLI 入口（见 [AGENT-ONBOARDING.md](AGENT-ONBOARDING.md)）。
- **未知客户端**：勿猜测安装目录，先查官方 Skill 文档；无法确认时直接使用 CLI 模式。
- **外部工具**：均为可选增强，缺失时基础模式仍返回 `ok: true`；官方下载与说明见 [EXTERNAL-TOOLS.md](EXTERNAL-TOOLS.md)。

## 6. 第六步：一条命令完成合成验证

无需手动拼接长参数，从任意目录运行：

```powershell
python "<PROJECT_ROOT>/scripts/demo.py" --json
```

该脚本仅使用标准库与虚构示例 `examples/demo_garden/`，自动创建唯一临时目录，通过真实 CLI 走通环境检查、注册、授权、扫描、授权页读取、排除页拦截、候选写入、独立进程召回及检查点保存/恢复，结束后仅清理本次创建的临时目录。返回 `"ok": true` 即通过（底层完整命令见 [CLI-REFERENCE.md](CLI-REFERENCE.md)）。

## 7. 第七步：汇报、卸载与迁移后重连

完成部署后，简明汇报：OS/终端、Python 与 `sqlite3` 状态、项目目录与接入模式（Skill 或 CLI）、可选工具缺失情况、合成自测结果，并重申**未获授权不触碰任何私人笔记或正式库**。

**卸载 / 移动程序目录后恢复（保留长期知识资产）**：
1. 仅删除失效的客户端 Skill 联接（切勿递归删除仓库或 `<APPDATA>\LindyAssistant` 长期数据目录）。
2. 运行**只读**检查脚本识别失效入口（`setup_check.py` **不会**自动重建联接）：
   ```powershell
   python "<NEW_PROJECT_ROOT>/scripts/setup_check.py"
   ```
3. 根据输出的 `client_links`，按 [INSTALLATION.md](INSTALLATION.md) 中的客户端规范**手动重建**指向 `<NEW_PROJECT_ROOT>\LindyAssistant` 的联接（或切换为 CLI 直调新路径）。
4. **再次运行** `python "<NEW_PROJECT_ROOT>/scripts/setup_check.py"`，确认对应客户端 `points_to_repo: true`。
5. 运行 `status --data-root "<DATA_ROOT>" --json` 核验原有 `instance_id` 与知识资产完整。跨电脑迁移详见 [MULTI-AGENT-AND-MIGRATION.md](MULTI-AGENT-AND-MIGRATION.md)。
