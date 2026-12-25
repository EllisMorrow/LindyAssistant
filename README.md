<p align="center">
  <img src="docs/assets/banner.jpg" alt="三个不同机器人围绕一本打开的书，金色与绿色的知识树从书中生长，机器人分别进行知识沉淀与接收" width="100%">
</p>

<div align="center">

# 林迪助手（Lindy Assistant）

**以 AI Skill 为核心入口的个人长期知识与经验助手**

从几篇核心笔记开始，让不同 AI 在一次次研究中逐渐理解你的知识、经验与判断方式，  
并将这些成果长期保留在你自己手中。

> **让知识和经验属于你，并能被不同的 AI 持续继承。**

![版本](https://img.shields.io/badge/version-v0.3.37-blue)
![许可证](https://img.shields.io/badge/license-GPL--3.0--only-orange)
![依赖](https://img.shields.io/badge/core-Python%203.10%2B%20stdlib-3776AB)
![本地优先](https://img.shields.io/badge/privacy-local--first-6f42c1)

[渐进式学习](#渐进式学习从几篇核心笔记开始逐步理解你的知识体系) · [让 AI 帮我安装](#让-ai-帮你从零安装) · [一条命令体验](#一条命令体验零配置示例) · [零基础教程](docs/USER-GUIDE.md) · [AI 接入](docs/AGENT-ONBOARDING.md) · [文档导航](#文档导航)

</div>

---

> [!NOTE]
> 本项目以 **`GPL-3.0-only`** 协议开源发布（当前版本 **`v0.3.37`** / schema **`v11`**）。**模型权重、运行环境与个人知识库均不随仓库发布**，核心基础模式仅需 Python 3.10+ 标准库即可运行。

## 这是什么？

林迪助手不是一个独立的聊天软件，也不包装成普通命令行工具，更**不内置**大语言模型或视觉模型。

它是一套**以 AI Skill 为核心使用入口、以轻量级本地 Python 程序为配套运行基础**的个人长期知识与经验系统（也支持 CLI 独立调用）：

- **AI Skill**：指导 AI 如何渐进学习、什么时候先查旧经验、如何保留条件与例外、怎么跨窗口接力。
- **你的 AI 助手**（Codex、Gemini、Antigravity 或其他支持终端的 Agent）：负责阅读、理解、看图、推理与执行。
- **本地轻量 Python 程序**：负责可靠存储、权限控制、检索、来源追溯、指纹变更检测、防覆盖修订与任务进度（默认**基础纯标准库模式**，零第三方依赖；只复制单个 `SKILL.md` 无法独立运行）。
- **可选离线语义增强模式（默认不安装、不自动下载，模型权重永不入仓）**：仅在用户明确批准后，在仓库外隔离 `.venv` 安装本地 ONNX 模型（默认推荐 `Xenova/bge-m3` INT8 ONNX，约 586 MB / 558 MiB，隔离依赖约 150 MiB；已核验官方源 Hugging Face 与国内镜像 ModelScope、HF-Mirror），通过无网络端口的按需驻留进程（默认闲置 30 分钟自动释放）补充跨表述语义召回；**检索前自动增量同步向量索引，无需用户手动维护**。
- **已有外部工具（可选）**：按需配合 Tine、Caelune、QuickKV 或你自己的 MCP / CLI；**没装也能正常使用核心能力**。

## 它对你有什么用？

> **一个常见场景**：今天你让 AI A 研究了几十篇工作复盘或学习笔记，整理出关键判断、适用例外，还纠正了它的两处误解。明天换用 AI B——甚至换了一台电脑——以前这些成果全锁在聊天记录里，只能从头再讲一遍。用上林迪助手后，AI B 只要接入你电脑上的同一个知识目录，就能直接继承已有判断、案例、人工纠正和未完成任务，继续往下推进。

它不绑定任何单一领域。无论你在做**阅读研究、项目管理、工程复盘，还是园艺、烘焙、器材维护**，只要你想把自己的经验长期留下来、让不同 AI 越用越懂你，它都能派上用场。

### 最简单的日常入口：“使用林迪助手”

完成安装、接入和授权后，不需要记任何命令，直接对 AI 说 **“使用林迪助手”**（也支持简称、口语或语序变化，实际自动触发依赖宿主 AI 对 Skill 的支持），之后正常聊天即可：

- **“继续学习上次的内容”** · **“查看助手已经学习过什么”** · **“帮我备份长期知识库”**
- **“记住这条经验”** · **“纠正刚才那条知识”** · **“撤回刚才那条记忆”**
- **“这次聊天不要保存”** · **“这次独立分析，不参考我的历史知识”** · **“只参考正式确认的知识”**

（完整 10 项速查见 [零基础教程](docs/USER-GUIDE.md#日常极简速查表)。）

## 工作原理

```mermaid
flowchart TD
    U["你 · 用自然语言提出任务"]
    A["AI 助手<br/>Codex · Gemini · 其他 Agent"]
    S["林迪助手 Skill<br/>指导学习、主动记忆与工具调用"]
    P["本地轻量程序<br/>权限 · 检索 · 证据 · 对话记忆"]
    K[("长期知识与经验库<br/>知识 · 案例 · 对话经验 · 纠正 · 进度")]
    N["你的原始笔记与图片<br/>（严格只读）"]
    T["已有研究工具<br/>可选 MCP · CLI"]

    U -->|交流与提问| A
    A -->|使用| S
    S -->|调用| P
    S -->|按需编排| T
    P <-->|保存与召回| K
    P -->|按授权读取| N
    T -->|按授权查询| N
    A -.->|高价值对话经验 / 纠正| P
    K -.->|跨窗口跨 AI 继承| A
    A -->|分析与研究成果| U
```

**一句话看懂**：你的原始笔记与图片保持只读；你和 AI 讨论时产生的高价值判断、偏好与纠正也可以直接作为**原生对话来源**保存在长期知识库里（不伪绑定笔记、不抓全量聊天），跨窗口跨 AI 共享复用。

## 核心能力

1. **渐进式图谱学习**：沿着 `[[页面标题]]` 链接从少量核心资料起步，按目标与预算逐步深入，避免无限递归与重复学习。
2. **主动长期记忆**：已接入林迪助手的 AI 可在研究与交流中主动沉淀高价值经验、偏好与决策为原生对话记忆（可查看、纠正、撤回；不做后台聊天监听）。
3. **跨 AI 长期知识继承**：不同客户端共享同一套知识、案例、对话记忆、人工纠正与任务进度。
4. **按需研究与增量更新**：先查已有成果再补读缺口；原文件或已绑定图片变化时，优先局部复核而非从头重学。
5. **图文联合理解与案例继承**：结合具备视觉能力的宿主 AI，保留直接观察、图内标注、文字说明与判断差异，并追踪已学习图片 SHA-256 指纹。
6. **证据追溯、人工纠正与工具协同**：保留条件、例外、多来源依据与版本历史；人工纠正优先受保护；仅依赖 Python 3.10+ 标准库与本地 SQLite，可备份迁移并协同已有外部 MCP / CLI。
7. **不用记准专业词也能找回经验**：基础模式支持 SQLite FTS5 + **稀疏检索线索**（`alias` / `phenomenon_cue` / `confusable`）与多查询融合；如用户明确同意启用**可选离线语义增强模式**（`bge-m3` INT8 ONNX），还可与经典检索做 RRF 混合召回以进一步跨越口语与术语鸿沟（注：语义高分 ≠ 逻辑一致，否定句仍须结合条件与例外核对）。

## 渐进式学习｜从几篇核心笔记开始，逐步理解你的知识体系

```mermaid
flowchart LR
    subgraph S1["① 起步与扩圈"]
        direction TB
        A["少量核心笔记"] --> B["建立初步知识地图"]
        B --> C["发现关联资料与缺口"]
        C --> D["按问题与授权选下一批"]
    end

    subgraph S2["② 精读与沉淀"]
        direction TB
        E["深入阅读文字、图片与案例"] --> F["提炼判断、条件与例外"]
        F --> G["保存候选知识与进度"]
    end

    subgraph S3["③ 反馈与演化"]
        direction TB
        H["新问题 · 实践反馈 · 人工纠正"] --> I["局部复核与增量更新"]
    end

    D --> E
    G --> H
    I -->|继续下一轮学习| C
```

**文字回退说明**：少量核心笔记 → 建立初步知识地图 → 发现关联资料与知识缺口 → 根据问题与授权选择下一批资料 → 深入阅读文字、图片及案例 → 提炼可复用判断与例外 → 保存知识与研究进度 → 接收新问题、实践反馈与人工纠正 → 局部复核更新 → 回到关联发现，继续下一轮学习。

不必一次读完所有笔记。先从少量核心资料开始，让 AI 建立初步理解；随着实际问题出现，逐步发现关联资料、补充案例、核验证据，并将新的经验与纠正保留下来。每一次研究都可以从此前的成果继续，让已经付出的学习成本产生长期价值。

### 四种配合使用的学习方式（工作流，而非四套后台引擎）

- **渐进式学习**：从少量 `core` 核心笔记出发，经你批准后按 `progressive` 逐步扩圈。
- **增量更新**：优先扫描与复核新增、改动或需要重新核验的笔记与已绑定图片。
- **按需学习**：遇到真实问题时，先查已有知识缺口，再针对性补读相关资料。
- **反馈式学习**：结合你的人工纠正、实践反馈、反例与新证据，持续校准已有判断。

> 上述过程由 **宿主 AI + Skill 规范 + 本地程序 + 长期知识库** 共同完成。它**不是**自动训练或修改模型参数，**不会**在你关闭 AI 后于后台自主学习，**不会**未经授权自动扩大阅读范围，也**不保证**所有 AI 得到完全相同的理解或永远无需回查原文。

### 一个说明性示例（虚构园艺场景）

> *注：以下仅为说明渐进学习如何运转的虚构示例，不代表真实实验记录。*
- **第 1 轮**：只授权《盆栽浇水指南》《光照管理》2 篇核心笔记，建立养护框架与初步判断。
- **第 2 轮**：出现“植物黄叶”问题，结合关联线索获批补读相关黄叶案例。
- **第 3 轮**：结合新的浇水、光照实践记录与配图，排查积水与缺光的边界条件。
- **第 4 轮**：你纠正了 AI 对“夏季正午浇水”的误解，系统单独保护这条人工纠正；日后换另一个 AI 窗口，仍能从既有成果与纠正继续研究。

### 一个极简能力示意（与普通关键词搜索的区别）

> *注：以下为**虚构能力示意**，用于说明工作方式，不代表真实用户效果实测。*
- **过去曾记下**：常规经验“夏季露养植物叶片发黄先补水”，以及一条后补的人工纠正“室内阴雨积水时相反，严禁再浇水”。
- **后来你自然发问**：“这盆绿植叶子黄了，最近一直下雨土还是湿的，我是不是该浇水？”
- **普通关键词搜索**：只匹配到“叶片发黄 → 补水”，可能给出错误建议。
- **林迪助手工作流**：主动关联相关经验 → 同时拉出历史反例/人工纠正 → **核对决定性差异**（室内 + 阴雨 + 土湿 vs 露养干燥）→ 明确提醒“不能照搬旧结论，应先排查积水缺氧”。

## 安装前需要准备什么？

### 我的笔记能直接接入吗？（兼容边界）

- **Tine 不是必需的**：没装 Tine 时，程序直接读取本地 Markdown；装了 Tine 可额外复用其大纲、块引用与 OG/TQL 查询增强（[详情](docs/EXTERNAL-TOOLS.md)）。
- **目前仅扫描 `pages/` 与 `journals/` 两个子目录**（支持多层嵌套子目录、中文与空格文件名；不跟随符号链接/联接，同名冲突会显式拒读）：

```text
<GRAPH_DIR>/
├── pages/       # 必需（或 journals/ 至少存在其一）：存放 .md 笔记，支持子目录
├── journals/    # 可选：存放日志 .md
└── assets/      # 可选：图片等附件
```

- **不支持**：直接散放在任意根目录或其他名称文件夹里的 `.md`（如无 `pages/`/`journals/` 结构的扁平笔记库），以及脱离图谱的独立外部 PDF/网页作为持久来源。

| 项目 | 是否必需 | 说明 |
|---|---|---|
| **Python 3.10+**（含内置 `sqlite3`） | **必需** | 本地程序运行基础，无需安装第三方 Python 包 |
| **有本机执行能力的 AI 助手** | 自动操作时必需 | 用于读文档、跑命令、安装与日常对话（无终端客户端可看手动命令） |
| **Git** | 可选 | 用仓库克隆/更新时需要；用完整 ZIP 压缩包解压即可运行 |
| **Tine / Caelune / QuickKV** | 可选增强 | 缺了完全不影响核心使用，程序会自动降级 |
| **可选专业研究 CLI 扩展** | **可选（兼容位）** | 内部保留 `lindy_engine` 兼容配置位以衔接用户自有结构化研究工具，**未配置时零影响** |
| **你自己的 MCP / CLI** | 可选 | 通过宿主 AI 按 [EXTENDING-TOOLS.md](docs/EXTENDING-TOOLS.md) 编排 |

> 注意：当前版本**未内置**通用 MCP Server（支持 Skill + CLI 与独立 CLI 两种方式）。

## 让 AI 帮你从零安装

把**项目压缩包路径**或**你有权限访问的仓库地址**交给任意能执行本地命令的 AI，直接复制发送下面这句话：

```text
请帮我从零安装并验证林迪助手（<仓库地址或项目压缩包路径>）：先阅读项目中的 docs/AGENT-SETUP.md 和 docs/INSTALLATION.md，检查我的电脑是否具备 Python、Git 与客户端 Skill 支持，选择合适方式完成部署，并用项目自带的 examples/demo_garden 虚构示例在独立唯一临时目录里跑通验证。不要触碰我的私人笔记或正式目录。
```

## 一条命令体验（零配置示例）

不用准备笔记、不用写规则、不用装 Git 或外部工具，在仓库根目录直接运行（任意目录也可传入完整路径）：

```powershell
python scripts/demo.py
```

脚本会使用自带的虚构园艺示例（`examples/demo_garden/`），在独立唯一临时目录里自动跑通：环境检查 → 注册示例库 → 权限配置 → 扫描 → 授权页读取 → 排除页拦截 → 保存候选知识 → 独立进程召回 → 检查点保存与恢复，完成后自动清理该临时目录，**不会触碰你的正式库、试用库或任何私人资料**（AI Agent 可加 `--json`）。

## 第一次接入自己的资料（完整路径）

`认识产品 → 准备环境 → 安装 → 一条命令体验 → 授权少量笔记 → 首次学习 → 查看已保存知识 → 新窗口继承 → 日常使用 → 备份`。  
安装并跑通示例后，按顺序对 AI 说这几句话就能走完闭环（12 步详细教程见 [docs/USER-GUIDE.md](docs/USER-GUIDE.md)）：

1. **接入与授权**：“林迪助手，帮我接入这个笔记目录 `<目录路径>`，先只允许读我指定的这几篇核心笔记，先别扫描其他内容。”
2. **学习与保存**：“请读这几篇笔记，把里面可复用的判断、条件、例外和案例先存成候选知识，并告诉我下一批最值得学什么。”
3. **确认真的存住了**：“把刚才保存的候选知识列给我看，告诉我每条的标题、来源页、知识 ID 和状态。”
4. **换个 AI 验证继承**：打开另一个 AI 客户端（或新窗口），说：“林迪助手，不要看以前聊天，先查一下我库里已有的任务进度和候选知识（含案例），再总结你了解到了什么。”
5. **日常使用**：以后直接说“继续学习”“先查一下以前的经验”“记住我的这个纠正”“最近笔记改了什么”。

## 数据保存在哪里？怎么备份迁移？

- **原始笔记与图片**：留在你原来的地方，程序**严格只读**，不会改动。
- **长期知识与规则**：保存在仓库外的独立目录（Windows 默认 `%APPDATA%\LindyAssistant`；试用模式 `%APPDATA%\LindyAssistant-Trial`），不会提交进 Git。
- **缓存与日志**：保存在可重建的独立缓存目录（Windows 默认 `%LOCALAPPDATA%\LindyAssistant`）。
- **备份与换电脑**：直接让 AI “导出备份并校验完整性”（**原始笔记与图片需另行独立备份**）。新电脑恢复时**只恢复到全新空目录**（使用 `backup-restore --target-data-root <新空目录>`），再核验并重新绑定笔记目录即可。详细步骤见 [docs/MULTI-AGENT-AND-MIGRATION.md](docs/MULTI-AGENT-AND-MIGRATION.md)。

<details>
<summary>展开：查看手动 CLI 快速示例（不支持 Skill 的客户端适用）</summary>

### Windows PowerShell（从仓库根目录运行）

```powershell
$demo = Join-Path $env:TEMP ("lindy-demo-" + [guid]::NewGuid().ToString("N").Substring(0,8))
try {
    python LindyAssistant/run_lindy.py graph-add --path "examples/demo_garden/graph" --name "园艺示例" --default --data-root $demo --json
    python LindyAssistant/run_lindy.py rules-set --rules "examples/demo_garden/rules.json" --data-root $demo --json
    python LindyAssistant/run_lindy.py scan --data-root $demo --json
    $fp = (python LindyAssistant/run_lindy.py read --page "盆栽浇水指南" --no-expand --data-root $demo --json | ConvertFrom-Json).primary_fingerprint
    python LindyAssistant/run_lindy.py ingest --topic "园艺-独立判断" --title "黄叶先查排水" --content "黄叶不代表缺肥，须先排查盆底积水。" --kind candidate --source-page "盆栽浇水指南" --source-block-id "11111111-1111-4111-8111-111111111111" --source-fp $fp --primary-only --independent-primary-evidence --unverified-notes "layer:judgment" --agent demo --data-root $demo --json
    python LindyAssistant/run_lindy.py recall --candidates-only --compact --data-root $demo --json
} finally {
    if ($demo -and (Test-Path $demo)) { Remove-Item -Recurse -Force $demo }
}
```

### Linux / macOS（POSIX Shell）

```bash
DEMO=$(mktemp -d /tmp/lindy-demo-XXXXXX)
trap 'rm -rf "$DEMO"' EXIT
python3 LindyAssistant/run_lindy.py graph-add --path examples/demo_garden/graph --name "园艺示例" --default --data-root "$DEMO" --json
python3 LindyAssistant/run_lindy.py rules-set --rules examples/demo_garden/rules.json --data-root "$DEMO" --json
python3 LindyAssistant/run_lindy.py scan --data-root "$DEMO" --json
FP=$(python3 LindyAssistant/run_lindy.py read --page "盆栽浇水指南" --no-expand --data-root "$DEMO" --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["primary_fingerprint"])')
python3 LindyAssistant/run_lindy.py ingest --topic "园艺-独立判断" --title "黄叶先查排水" --content "黄叶不代表缺肥，须先排查盆底积水。" --kind candidate --source-page "盆栽浇水指南" --source-block-id "11111111-1111-4111-8111-111111111111" --source-fp "$FP" --primary-only --independent-primary-evidence --unverified-notes "layer:judgment" --agent demo --data-root "$DEMO" --json
python3 LindyAssistant/run_lindy.py recall --candidates-only --compact --data-root "$DEMO" --json
```

完整 43 个子命令见 [docs/CLI-REFERENCE.md](docs/CLI-REFERENCE.md)。

</details>

## 隐私边界与当前限制

- **应用层边界，不是系统沙箱**：权限规则只约束**通过本程序执行**的操作；拥有独立文件读取权限的第三方 Agent 仍可能直接访问磁盘文件。外部工具亦不会自动继承林迪助手规则，调用前须先限定范围。
- **本地存储 ≠ 离线模型推理**：把知识保存在本地电脑上，不等于云端 AI 不会接收你允许发送给它的文字或图片。接入任何新客户端前，请先确认其隐私政策。
- **只读查询不误建库，日常检查自动按需执行**：`status`、`doctor`、`graph-list`、`tool-status`、`rules-show`、`task-list`、`task-show`、`recall` 不在未初始化目录创建文件夹或空库；新会话首次调用且获允许时，AI 会按 Skill 规范默认先执行一次普通增量 `scan`（并非全天候后台监控，也不让 AI 从头重学全部笔记）。
- **能力限制**：暂未内置通用 MCP Server；暂不支持多台电脑离线修改自动双向合并与云端同步；图片指纹仅证明文件一致性，不代表 AI 已读懂或理解正确；默认正式召回为空不代表没有候选知识。

## 文档导航

| 读者 | 推荐入口 |
|---|---|
| **零基础用户** | [零基础与渐进学习教程](docs/USER-GUIDE.md) · [安装与部署](docs/INSTALLATION.md) · [独立试用环境](docs/TRIAL-GUIDE.md) · [外部工具与官方下载](docs/EXTERNAL-TOOLS.md) · [故障排查](docs/TROUBLESHOOTING.md) |
| **AI Agent** | [从零自适应部署](docs/AGENT-SETUP.md) · [第三方零背景接入](docs/AGENT-ONBOARDING.md) · [AI 角色分流](AGENTS.md) · [Skill 规范](LindyAssistant/SKILL.md) · [渐进学习与提炼规范](LindyAssistant/LEARNING_GUIDE.md) |
| **扩展与协作** | [第三方 MCP/CLI 扩展](docs/EXTENDING-TOOLS.md) · [个人工具清单模板](examples/USER_TOOLS.example.md) · [多 Agent 与迁移](docs/MULTI-AGENT-AND-MIGRATION.md) · [贡献指南](CONTRIBUTING.md) · [安全说明](SECURITY.md) |
| **开发者与维护者** | [CLI 完整参考](docs/CLI-REFERENCE.md) · [架构与技术边界](docs/ARCHITECTURE.md) · [知识生命周期与权限](docs/KNOWLEDGE.md) · [开源准备清单](docs/OPEN-SOURCE-READINESS.md) |
| **项目状态** | [当前进度](PROGRESS.md) · [架构决策](DECISIONS.md) · [变更记录](docs/CHANGELOG.md) · [路线图](docs/ROADMAP.md) · [项目总纲](PROJECT_CHARTER.md) |

## 长期能力分级（Level 1–6）

> **注意区分**：下表的 **Level 1–6** 是本项目长期产品能力演进框架，**不是**日常检索时用的 **L0/L1/L2/L3 分层召回**（目录 / 索引卡 / 完整条目 / 原文与图片）。**Level 5 与 Level 6 是重要长期目标；Level 6 不等于全自动代理、替代用户决策或自主训练模型。**

| 级别 | 能力定义 | 当前状态（`v0.3.37`） |
|---|---|---|
| **Level 1｜知识保存** | 长期保存知识、经验、偏好、纠正及其来源 | **已实现并有自动化回归**（含 AI 推断默认候选与审批门禁） |
| **Level 2｜知识检索** | 在持续增长的知识库中准确、高效、低成本地查找相关知识 | **已实现**（FTS5 + 稀疏线索 + 分层召回 + 可选离线 `bge-m3` 混合 RRF 与免维护增量同步） |
| **Level 3｜知识继承与关联** | 不同 AI、窗口和研究任务继承已有知识、研究进度并建立有价值的关联 | **已实现**（`resume`/`state_token`、共享检查点、4 类单跳结构关系；跨条目决定性反例关系尚未内置） |
| **Level 4｜个人知识研究与应用** | 根据用户知识体系、历史经验、适用条件、反例与原始证据辅助解决新问题 | **基础已就绪，推理依赖宿主 AI**（Skill 已内置决定性差异核对） |
| **Level 5｜主动认知辅助** | 无需用户特别提醒，主动联想相关经验、发现遗漏与盲区，及时提醒且避免干扰 | **长期核心目标**（Skill 规范已定义，效果依赖宿主 AI） |
| **Level 6｜持续反馈与认知进化** | 通过真实实践、新证据、用户反馈与纠正持续校准认知、减少复发、发现待验证规律 | **长期核心目标**（非全自动代理/不改模型参数，进入真实使用观察阶段） |

## 许可证、归属与数据说明

- **当前版本**：`v0.3.37`（数据库 schema `v11`、`FTS_INDEX_VERSION="4"`；核心零第三方依赖；可选离线语义增强默认不安装、不自动下载，30 分钟闲置自动释放，模型权重永不入仓）。
- **检索设计取舍**：**召回优先于精确率，关键纠正与例外优先于普通背景知识**；语义高分 ≠ 逻辑一致（反义否定句同样高相似），最终判断须核对原文条件、例外与人工纠正。
- **开源许可证**：本项目采用 **`GNU General Public License v3.0 only`（`SPDX-License-Identifier: GPL-3.0-only`，并非 `or-later`）**，完整全文见 [LICENSE](LICENSE)。允许商业使用、修改与分发，但分发修改或衍生版本时须遵循 GPL-3.0 开源义务（提供相应源代码、保留版权与许可声明并保持相同许可证）。第三方可选模型、依赖及外部工具继续遵循各自原许可证，见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
- **用户数据归属**：正常使用林迪助手**不会**使你的个人笔记、知识数据库、研究记录、配置或派生向量被公开或纳入 GPL 许可，这些资产始终由你自己本地掌控。
