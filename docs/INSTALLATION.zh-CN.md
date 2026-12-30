[English](INSTALLATION.md) · [简体中文](INSTALLATION.zh-CN.md)

# 安装、部署、升级与卸载指南

基础安装只需要 Python 和完整仓库。结构化研究需要单独启用和授权。完整联动请使用 QuickKV v2.1.3 与林迪引擎 v0.3.10。 [结构化研究指南](STRUCTURED-RESEARCH.zh-CN.md)

> **产品定位**：林迪助手以 **AI Skill** 为核心使用入口，配套同仓库的轻量级本地 **Python 程序**（仅复制 `SKILL.md` 无法独立运行；不内置大语言模型）。  
> **AI 自适应从零部署入口**：[AGENT-SETUP.md](AGENT-SETUP.md) · **外部工具与官方下载**：[EXTERNAL-TOOLS.md](EXTERNAL-TOOLS.md) · **第三方 MCP/CLI 扩展**：[EXTENDING-TOOLS.md](EXTENDING-TOOLS.md)  
> 面向全新电脑上的用户与 AI Agent，所有路径均使用占位符。**基础模式零第三方 Python 依赖**（仅使用标准库）；如需进一步增强跨表述口语召回，可在用户明确批准后在独立隔离 `.venv` 中启用可选离线语义增强（见第 8 节）。  
> **获取说明**：本项目以 `GPL-3.0-only` 协议开源发布（仓库：`https://github.com/EllisMorrow/LindyAssistant`），可直接克隆或下载压缩包安装；模型权重与个人数据均不包含在仓库内。

## 1. 环境要求

- **平台支持状态**：
  - **Windows 10/11（x64）**：完整实测（Codex / Antigravity 联接、`AF_PIPE` IPC、真实 `bge-m3`）+ CI 自动验证（Python `3.10` / `3.13`，`56/56` 回归）。
  - **Linux（Ubuntu x64）**：CI 自动验证（Python `3.10` / `3.13`，`56/56` 回归，XDG 目录与符号链接安装脚本）；桌面客户端与真实模型未实测。
  - **macOS（Apple Silicon `arm64`）**：CI 自动验证（Python `3.12`，`56/56` 回归，`~/Library/` 目录与符号链接安装脚本）；桌面客户端与真实模型未实测。
  - **macOS（Intel `x86_64`）**：理论兼容，尚未实测。
  - **原生默认目录（`v0.7.1+`）**：macOS / Linux 无需再强制设置 `APPDATA` 或手动传 `--data-root`（自动遵循系统规范，并兼容保留已有旧 `APPDATA` 数据目录防误建空库）。
- **笔记目录结构边界**：仅递归扫描 `<GRAPH_DIR>/pages/` 与 `<GRAPH_DIR>/journals/` 内的 `.md` 文件（不扫描散装根目录或其他目录名）。`v0.5.0` 可选关系索引（`index-build`）原生支持 Logseq 文件版、Tine、Obsidian（v1.9+ YAML）、通用 Markdown 与混合知识库；**纯数据库版 Logseq（`db.sqlite`）会被显式拒绝（`logseq_db_unsupported`）**。Tine 非必需，详见 [EXTERNAL-TOOLS.md](EXTERNAL-TOOLS.md)。
- **可选外部工具**：`Tine Beta`、`Caelune-MCP`、`QuickKV` 等（缺失时自动降级，官方入口与作者私人扩展说明统一见 [EXTERNAL-TOOLS.md](EXTERNAL-TOOLS.md)）

## 2. 全新电脑首次部署

```powershell
# 1. 进入仓库根目录（支持中文与空格路径，调用时请加引号）
cd "<PROJECT_ROOT>"

# 2. 运行独立环境与联接检查脚本（物理只读，不修改系统或联接）
python scripts/setup_check.py

# 3. 一条命令体验完整合成流程（零配置、独立临时目录、零外部依赖）
python scripts/demo.py

# 4. 运行核心脱敏自测（可选，确认环境完整）
python tests/test_p0_loop.py
python tests/test_p3_3_4.py
```

## 3. 配置多客户端共享 Skill（单一物理真源）

禁止复制多份 `LindyAssistant` 目录。对于支持 Skill 的客户端，统一使用目录联接（Junction）指向 `<PROJECT_ROOT>\LindyAssistant`：

```powershell
# Codex 桌面端
cmd /c mklink /J "%USERPROFILE%\.codex\skills\LindyAssistant" "<PROJECT_ROOT>\LindyAssistant"

# Antigravity 桌面端（已实测有效的主路径；setup_check.py 亦兼容检测 .gemini\antigravity\skills）
cmd /c mklink /J "%USERPROFILE%\.gemini\config\skills\LindyAssistant" "<PROJECT_ROOT>\LindyAssistant"
```

- **加入第二个、第三个客户端**：若新客户端支持 Skill，新增一个指向**同一物理真源**的联接；若不支持 Skill，直接按 [AGENT-ONBOARDING.md](AGENT-ONBOARDING.md) 通过 `python "<PROJECT_ROOT>\LindyAssistant\run_lindy.py" ...` 调用。
- 创建后重新运行 `python scripts/setup_check.py`，确认 `points_to_repo: true`，重启客户端或开启新会话即可发现 Skill。

> **环境变量写法提醒**：PowerShell 使用 `$env:APPDATA`，CMD 使用 `%APPDATA%`，POSIX Shell 使用 `$HOME`。

## 4. 数据与配置文件位置（仓库外）

| 环境 | Windows 默认 | macOS 默认 | Linux 默认 |
|---|---|---|---|
| 试用（`--trial`） | `%APPDATA%\LindyAssistant-Trial` / `%LOCALAPPDATA%\LindyAssistant-Trial` | `~/Library/Application Support/LindyAssistant-Trial` / `~/Library/Caches/LindyAssistant-Trial` | `$XDG_DATA_HOME/LindyAssistant-Trial` / `$XDG_CACHE_HOME/LindyAssistant-Trial` |
| 自定义（`--data-root <DIR>`） | `<DIR>` / `<DIR>\cache` | `<DIR>` / `<DIR>/cache` | `<DIR>` / `<DIR>/cache` |
| 正式（默认） | `%APPDATA%\LindyAssistant` / `%LOCALAPPDATA%\LindyAssistant` | `~/Library/Application Support/LindyAssistant` / `~/Library/Caches/LindyAssistant` | `$XDG_DATA_HOME/LindyAssistant` / `$XDG_CACHE_HOME/LindyAssistant` |

可复制 `config.example.json` 至 `<data_root>\config.json` 并填入实际路径（含外部工具路径与可选 `query_aliases`）。**切勿**将真实路径或配置提交到代码仓库。

## 5. 旧版本升级与多客户端版本一致性

1. 升级前建议先执行一次 `backup-export` 备份长期资产。
2. 更新 `<PROJECT_ROOT>` 代码仓库（由于所有支持 Skill 的客户端共享同一物理真源，通常无需重装联接）。
3. 核对每个客户端的 `status --json` 返回相同的 `version` 与 `schema_version`；如数据库发生 schema 升级，`open_store` 会自动生成 WAL 安全的 `state.db.bak-v<N>` 备份，且拒绝用旧程序打开更高版本数据库。

## 6. 仓库或 Skill 移动后的恢复

仓库移动导致客户端联接失效时，Skill 可能无法被 Agent 发现。直接运行仓库内独立脚本：

```powershell
python "<NEW_PROJECT_ROOT>\scripts\setup_check.py"
```

按第 3 节删除旧联接并重建指向新路径的 Junction；如仅移动了笔记库或长期知识目录，参见 [MULTI-AGENT-AND-MIGRATION.md](MULTI-AGENT-AND-MIGRATION.md)。

## 7. 卸载与清理

1. 移除客户端联接（**仅删除联接本身，切勿递归删除源仓库**）：
   ```powershell
   rmdir "%USERPROFILE%\.codex\skills\LindyAssistant"
   rmdir "%USERPROFILE%\.gemini\config\skills\LindyAssistant"
   ```
2. 按需清理 `<APPDATA>\LindyAssistant-Trial` 与 `<LOCALAPPDATA>\LindyAssistant-Trial`。正式库 `<APPDATA>\LindyAssistant` 仅在你确认不需要历史知识与人工纠正时手动备份后删除。

## 8. 可选离线语义增强（默认不安装、不自动下载、权重永不入仓）

- **定位**：纯可选增强。不安装时所有核心能力均通过 Python 标准库与 SQLite FTS5 正常运行。
- **推荐模型**：`Xenova/bge-m3` INT8 ONNX（约 586 MB / 558.4 MiB，1024 维，固定 64 位 SHA-256 校验清单；仓库外隔离 `.venv` 需 `onnxruntime` CPU、`tokenizers`、`numpy`，合计约 150 MiB）。
- **已实际验证的下载源（宁缺毋滥，不凑数量）**：

| 分类 | `--source` 参数 | 平台 / 地址 | 验证结果与限制 |
|---|---|---|---|
| **官方发布源（1 个）** | `huggingface` | `https://huggingface.co/Xenova/bge-m3/resolve/4de13258303883538bd53b696b452bf8099f0858` | 5/5 文件 HTTP 206 Range + 字节精确一致（唯一独立官方宿主；`hf.co` 为重定向别名，不单列） |
| **国内镜像（2 个）** | `modelscope` | `https://modelscope.cn/models/Xenova/bge-m3/resolve/master` | 5/5 文件字节与**完整 64 位 SHA-256 精确一致**（经 ModelScope API 及 `cdn-lfs-cn-1` 探测；本环境无大陆实网测速） |
| **国内镜像（2 个）** | `hf-mirror` | `https://hf-mirror.com/Xenova/bge-m3/resolve/4de13258303883538bd53b696b452bf8099f0858` | 5/5 文件 HTTP 206 Range + 字节精确一致（本机出口下重定向至 `us.aws.cdn.hf.co`；大陆真实速度/稳定性未实测） |

  - **已核查并排除的候选**：ModelScope `onnx-community/bge-m3-ONNX`（字节与 SHA-256 不一致，禁止混用）；Modelers 魔乐社区（404/SPA HTML）；Gitee AI（404）；GitCode HF（SSL EOF）；OpenI（401）。
- **启用方式**：先在仓库外独立 `.venv` 安装依赖并在 `config.json` 配置 `semantic_runtime_python` 与 `model_root`，获得用户明确同意后执行 `semantic-install --model bge-m3 --source <ID> --approve-download`（支持失败重试、HTTP 206 `.part` 断点续传与 SHA-256 校验后原子落盘；也支持离线 `semantic-import`）。
- **免维护同步与资源边界**：检索前自动增量同步派生向量索引（无新增/修订时零模型加载；撤回/删除纯 SQLite 立即清理；大批量按 16 条/批推进且保留 FTS5）；按需通过 `AF_PIPE`/`AF_UNIX` 启动无状态编码 Worker，无网络端口、无系统服务、不自启、不缓存正文/规则；默认闲置 30 分钟自动释放，支持 `semantic-idle --minutes 0`（即用即放）及 `semantic-unload`。
