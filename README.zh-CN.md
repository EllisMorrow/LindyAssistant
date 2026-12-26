<p align="center">
  <a href="README.md">English</a> · <strong>简体中文</strong>
</p>

<p align="center">
  <img src="docs/assets/expert-zh-CN.jpg" alt="林迪助手：让 AI 学会你的专业经验，通过学习笔记、对比案例和跨 AI 接续一起判断新问题" width="100%">
</p>

<div align="center">

# 林迪助手（Lindy Assistant）

**让 AI 学习你的知识和经验，逐渐成为你的个人专家助手。**  
*本地优先、可核验、不锁定平台的长期知识与经验助手。*

[![版本](https://img.shields.io/badge/version-v0.6.1-2563eb)](https://github.com/EllisMorrow/LindyAssistant/releases)
[![许可证](https://img.shields.io/badge/license-GPL--3.0--only-ea580c)](LICENSE)
[![核心](https://img.shields.io/badge/core-Python%203.10%2B%20stdlib-0f766e)](docs/INSTALLATION.zh-CN.md)
[![本地优先](https://img.shields.io/badge/privacy-local--first-6d28d9)](docs/PRIVACY-AND-SECURITY.zh-CN.md)

[官方网页](https://ellismorrow.github.io/LindyAssistant/zh-CN/) · [核心痛点](#当上万篇笔记遇上有限上下文) · [案例漫画](#效果演示) · [快速开始](#快速开始) · [Level 1–6 路线](#长期能力路线level-16) · [工作原理与边界](#工作原理与能力边界) · [文档导航](#文档导航) · [English](README.md)

</div>

---

## 当上万篇笔记遇上有限上下文

假设你多年积累了**数千甚至上万篇个人笔记**，想让 AI 真正深入研究某个专业问题。相关线索往往分散在**数百篇笔记、引用块、别名、标签、图片和长期研究记录**里。

- **没有林迪助手时**：AI 单次上下文很快装满。你得自己到处翻找、筛选、分批粘贴资料；一旦上下文耗尽、新开窗口或换个 AI，又得从头解释背景。
- **使用林迪助手后**：你只需给出**研究目标**、**少量核心起始笔记**和**允许阅读的范围**。本地程序负责确定性的发现、别名解析、去重与增量检查；宿主 AI 则在授权范围内渐进式探索、选择性精读、提炼证据、保留条件与例外，并在下个窗口或另一个 AI 里继续推进。

> **示意性场景**（非真实个人数据）：从 2–3 篇核心笔记出发，围绕一个研究问题跨数百篇相关资料、多次聊天与不同 AI 持续推进——无需把整库塞进上下文，也无需自己开发一整套知识管理软件。

---

## 目标驱动的渐进式学习

| 本地 Python 程序（确定性工作） | 宿主 AI 助手（理解与推理） |
|---|---|
| 资料发现、全库关系索引、别名与标签解析 | 理解语境、归纳规律与权衡取舍 |
| 批量材料准备、共享块与多别名去重 | 对比适用条件、例外与反例 |
| 纯哈希增量检查、阅读覆盖跟踪与边界分页 | 提出新问题、产生研究洞察 |
| 长期保存、证据追溯、检索引擎与任务检查点 | 把过去沉淀的经验审慎用于新问题 |

<!-- 预留插画位：海量笔记与有限上下文（待用户后续提供图片） -->

直接复用你已有的 AI 客户端（Codex、Gemini / Antigravity、Claude Code 等支持本地 CLI 的 Agent）与轻量本地 Python 程序即可起步。

---

## 效果演示

**“同样是叶子打蔫，上次浇水就好了。这次也一样吗？”**

<p align="center">
  <img src="docs/assets/case-zh-CN.jpg" alt="案例漫画：同样是叶子打蔫，上次土壤干裂、这次土还湿，林迪助手提醒先核对条件再用过去的经验" width="90%">
</p>

*虚构园艺案例（`examples/demo_garden/`）。下方十秒体验会完整演示权限控制、保存经验与独立进程召回。*

---

## 快速开始

### 1. 十秒零配置体验

```bash
git clone https://github.com/EllisMorrow/LindyAssistant.git
cd LindyAssistant
python scripts/demo.py --lang zh-CN
```

*(macOS / Linux 使用 `python3 scripts/demo.py --lang zh-CN`。)* 在自动清理的临时目录中跑通 9 步闭环，不触碰任何私人文件。

### 2. 一条命令安装 Skill

```powershell
# Windows PowerShell
.\install.ps1

# macOS / Linux（Python 3.10+）
python3 scripts/install.py --client auto
```

也可以把仓库地址交给任意能执行本地命令的 AI：

> “请从 `https://github.com/EllisMorrow/LindyAssistant` 安装并验证林迪助手：阅读 `docs/AGENT-SETUP.zh-CN.md` 和 `docs/INSTALLATION.zh-CN.md`，用 `scripts/install.py` 建立联接（勿只复制 `SKILL.md`），再跑通 `python scripts/demo.py --lang zh-CN`，不要碰我的私人文件。”

> **关于 `npx skills add`**：通用 Skill 安装器通常只复制 `LindyAssistant/` 而遗漏 `lindy_assistant/` Python 核心包。请完整克隆或解压仓库并运行 `scripts/install.py`。

### 3. 直接说自然语言

- “使用林迪助手接入这个笔记目录，先只允许读这两篇起始笔记。”
- “围绕这个研究问题渐进式学习，保留适用条件、例外和未决问题。”
- “记住这个纠正：大光比正午拍摄不要过度提亮高光。”
- “接续上一个 AI 的研究进度。”
- “这次聊天不要保存。” / “这次独立分析，不参考我的历史知识。”

---

## 持续成长与跨 AI 继承

一项长期研究可以跨越**数百篇笔记、多次聊天、不同窗口与不同 AI Agent**：

1. **今天的研究变成未来的能力**：提炼出的判断、条件、反例与人工纠正会结构化保留并可随时查证、修订或撤回。
2. **换窗口或换 AI 不用重来**：一条 `resume --mode daily --with-handoff` 即可只读恢复环境状态、知识概览、活跃检查点与相关召回（*保留的是已沉淀成果，聊天全文不会自动搬运*）。
3. **知识归你所有，不锁定平台**：纯 Python 标准库 + 本地 SQLite（WAL）+ 派生 Markdown，随时备份迁移。

<!-- 预留插画位：渐进学习、跨窗口接续与本地知识保留（待用户后续提供图片） -->

---

## 与普通 AI 记忆工具的区别

| 方式 | 保留条件与例外 | 来源追溯与修订 | 本地可迁移 | 跨 AI 接续 | 核心零依赖 |
|---|:---:|:---:|:---:|:---:|:---:|
| 普通聊天记忆 | 很难（常压成摘要） | 有限 | 视平台而定 | 否 | — |
| 关键词 / grep 搜索 | 否 | 仅文件行号 | 是 | 否 | 是 |
| 重型云端 RAG 平台 | 通常仅切片召回 | 部分支持 | 否 | 有限 | 否 |
| **林迪助手** | **一等字段保留条件、例外与纠正** | **多证据绑定、块 ID 与图片哈希** | **是（SQLite + MD）** | **是（共享本地库）** | **是（标准库）** |

---

## 核心能力（`v0.6.1`）与适用场景

适用于所有“**换个条件，答案就会变**”的长期实践：专业研究、软件故障复盘、长期项目管理、个人学习、摄影、烘焙与园艺等。

- **多格式知识库与关系索引**：纯标准库原生解析 **Logseq（文件版）**、**Tine**、**Obsidian（v1.9+ YAML）**、通用 **Markdown** 与 **混合库**（*显式拒绝纯数据库版 Logseq `db.sqlite`，自动跳过 `logseq/bak`、`logseq/recycle`、`logseq/version-files` 旧备份快照*）。`index-auth` 解耦本地建档与 AI 正文阅读权限，`exclude` 绝对优先。
- **低开销研究准备与增量覆盖**：`read-batch`（`overview` / `focused` / `deep` / `incremental`、`--expand`、`--resolve-aliases`、`--goal`、`--force-full`、`--coverage-status`、`--max-chars`/`--cursor`、`--compact`）去重共享块、在敏感修改（否定/数字/日期/条件）时提醒复核、在图片哈希不变但周边文案变化时提示复核图文关系，并通过**纯哈希**可重建覆盖缓存跳过未改页面（零原文存储、撤权即清理）。
- **主动记忆、召回优先与安全**：L0–L3 分层召回、对话记忆（`--dialogue-source`）、可选离线 `bge-m3` INT8 ONNX 混合检索（*下载前先征得同意，闲置 30 分钟自动释放*）、`--expected-rev` 乐观锁修订、非破坏性 `retract`、图片 SHA-256 追踪及 WAL 安全备份恢复。

<details>
<summary><strong>技术补充：关于 Token 估算、建档边界与外部资料</strong></summary>

- [CHANGELOG.zh-CN.md](docs/CHANGELOG.zh-CN.md) 中的对照表采用透明字符启发式估算，**不能**直接等同于模型服务商的实际账单 Token 节省比例。
- 全库关系建档仅解析结构关系（链接、别名、标签、块范围），**不等于**全文学习或 AI 已经理解，也绝不读取或向量化未授权正文。
- 外部 PDF、论文与网页可借助你接入的可选外部工具（如 MCP/CLI）检索读取，但林迪助手本身**未内置**通用 PDF/网页引擎，且知识存储仍需绑定有效图谱来源页。

</details>

---

## 长期能力路线（Level 1–6）

> **概念区分**：**Level 1–6** 是产品长期能力分级路线，不同于日常召回时的 **L0/L1/L2/L3** 检索与知识层级。**Level 5–6 属于长期核心目标**，并非已完成的全自动功能。

| 级别 | 能力名称 | 一句话理解 | 当前实际状态 |
|---|---|---|---|
| **Level 1** | **知识保存** | 长期保存知识、经验、纠正与来源证据 | ✅ 基础已实现（真实效果持续验证） |
| **Level 2** | **知识检索** | 库不断变大时仍能低成本找到相关知识 | ✅ 基础已实现（真实效果持续验证） |
| **Level 3** | **知识继承与关联** | 跨聊天窗口、跨 AI 继承进度与结构关联 | ✅ 基础已实现（真实效果持续验证） |
| **Level 4** | **个人知识研究与应用** | 结合条件、例外、反例与原文辅助解决新问题 | 🟡 基础就绪（应用质量依赖宿主 AI） |
| **Level 5** | **主动认知辅助** | 在合适时机主动想起相关经验、矛盾与盲区 | 🎯 长期核心目标（愿景 / Skill 规范） |
| **Level 6** | **持续反馈与认知进化** | 靠真实结果、反馈与纠正持续校准认知 | 🎯 长期核心目标（人工主导，非全自动） |

**Level 5–6 的未来长期研究方向**（*当前仅作为产品路线，本轮未开发新功能*）：
- 用户目标驱动的知识关联与长期研究问题清单
- 主动发现新旧知识之间的矛盾
- 从过去案例中找出容易忽视的反例
- 基于反馈发现值得进一步验证的规律
- 发现认知盲区和潜在研究机会

<!-- 预留插画位：Level 1–6 能力成长路线（待用户后续提供图片） -->

完整里程碑与明确不开发范围见 [docs/ROADMAP.zh-CN.md](docs/ROADMAP.zh-CN.md)。

---

## 工作原理与能力边界

```mermaid
flowchart TD
    U["你 · 研究目标与授权范围"]
    A["宿主 AI 助手<br/>Codex · Gemini · Claude Code"]
    S["林迪助手 Skill<br/>学习、召回与接力规范"]
    P["本地 Python 核心（标准库）<br/>权限 · 关系索引 · 准备 · 证据"]
    K[("本地知识库<br/>SQLite WAL + 派生 Markdown")]
    N["原始笔记与图片<br/>（严格只读）"]
    V["可选离线 BGE-M3<br/>（仓库外 · 30 分钟闲置释放）"]

    U --> A
    A --> S
    S --> P
    P <--> K
    P -->|仅限授权范围| N
    P -.->|可选 RRF 混合| V
    K -.->|跨 AI 共享继承| A
    A --> U
```

**诚实声明能力边界**：
- **Skill 与本地 Python 程序配合运行**，仅复制单个 `SKILL.md` 无法独立运行。
- **全库关系建档 ≠ 全文学习；本地资料解析 ≠ AI 已经理解；渐进式学习 ≠ 后台自主运行。**
- **跨窗口接续 ≠ 无限上下文或零遗忘。**
- **不**内置大语言模型，**不**训练宿主大模型权重，**不**能完整克隆用户人格，也**不**保证所有场景都能准确召回或正确应用。
- **本地知识存储 ≠ 云端 AI 完全离线**：SQLite、向量与索引留在你本机，但发给云端 AI 客户端的分析内容仍受该客户端隐私政策约束。
- **外部工具能力 ≠ 项目原生能力**：Tine / QuickKV / Caelune / MCP 等属于可选外部工具；PDF、网页等外部资料的存储仍须绑定有效图谱来源页。
- 五类权限（`core` / `progressive` / `reference` / `catalog_only` / `exclude`）确保排除页面不读、不存、不计数、不回显。

---

## 文档导航

| 快速上手 | 指南与参考 |
|---|---|
| [快速开始](docs/QUICK-START.zh-CN.md) · [用户指南](docs/USER-GUIDE.zh-CN.md) · [试用指南](docs/TRIAL-GUIDE.zh-CN.md) | [CLI 参考](docs/CLI-REFERENCE.zh-CN.md) · [架构设计](docs/ARCHITECTURE.zh-CN.md) · [权限控制](docs/PERMISSIONS.zh-CN.md) |
| [安装说明](docs/INSTALLATION.zh-CN.md) · [AI 部署](docs/AGENT-SETUP.zh-CN.md) · [接入指南](docs/AGENT-ONBOARDING.zh-CN.md) | [语义模型](docs/SEMANTIC-MODELS.zh-CN.md) · [隐私安全](docs/PRIVACY-AND-SECURITY.zh-CN.md) · [多 Agent 迁移](docs/MULTI-AGENT-AND-MIGRATION.zh-CN.md) |
| [常见问题](docs/FAQ.zh-CN.md) · [故障排查](docs/TROUBLESHOOTING.zh-CN.md) · [外部工具](docs/EXTERNAL-TOOLS.zh-CN.md) | [路线图](docs/ROADMAP.zh-CN.md) · [变更记录](docs/CHANGELOG.zh-CN.md) · [参与贡献](CONTRIBUTING.md) · [安全说明](SECURITY.md) |

**许可证**：[GNU GPL v3.0 only（`GPL-3.0-only`）](LICENSE)。第三方说明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
