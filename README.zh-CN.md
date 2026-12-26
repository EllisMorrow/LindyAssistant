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

[![版本](https://img.shields.io/badge/version-v0.6.0-2563eb)](https://github.com/EllisMorrow/LindyAssistant/releases)
[![许可证](https://img.shields.io/badge/license-GPL--3.0--only-ea580c)](LICENSE)
[![核心](https://img.shields.io/badge/core-Python%203.10%2B%20stdlib-0f766e)](docs/INSTALLATION.zh-CN.md)
[![本地优先](https://img.shields.io/badge/privacy-local--first-6d28d9)](docs/PRIVACY-AND-SECURITY.zh-CN.md)

[案例漫画](#效果演示) · [快速开始](#快速开始) · [适用场景](#适用场景) · [工作原理](#工作原理) · [可选语义检索](#可选离线语义检索) · [文档导航](#文档导航) · [English](README.md)

</div>

---

你写过几百篇笔记、复盘和实践经验。今天遇到一个似曾相识的问题，最值得问的是：  
**“上次为什么这样做？这次有什么不同？我后来改过主意吗？”**

**林迪助手**让 AI 从你获准阅读的 Markdown 笔记、案例和纠正中持续学习，逐渐成长为**高度垂直的个人专家助手**——陪你一起研究、比较、核对并判断新问题。它能够找回相关原文、对比适用条件、标出例外与前后矛盾。**你做最后的决定。**

> **它是什么，又不是什么**：林迪助手以 **AI Skill 为核心入口、配套本地轻量 Python 程序**（仅复制单个 `SKILL.md` 无法独立运行）。它帮助你把个人经验沉淀为可追溯、可纠错的本地知识资产——**不**内置大语言模型，**不**训练大模型权重，**不**能完整克隆人格，也**不**保证零遗忘或专家级正确率。

---

## 效果演示

**“同样是叶子打蔫，上次浇水就好了。这次也一样吗？”**

<p align="center">
  <img src="docs/assets/case-zh-CN.jpg" alt="案例漫画：同样是叶子打蔫，上次土壤干裂、这次土还湿，林迪助手提醒先核对条件再用过去的经验" width="90%">
</p>

*虚构园艺案例（`examples/demo_garden/`）。下方可运行示例会完整演示权限控制、保存经验与跨进程召回。*

---

## 把多年积累真正用到今天

1. **教 AI 看懂你的判断方法。** 从 1–3 篇最能代表你思路的核心笔记起步，逐步扩圈。让 AI 区分原始观察、临时推测、你确认的原则与人工纠正，并保留各自的适用条件和例外。
2. **对比历史案例，主动找反例。** 不止给你一段模糊摘要。你可以直接问：“上次重试解决了问题，后来为什么又禁止某类请求重试？把两次记录和还缺的证据列出来。”
3. **沉淀可持续进化的知识资产。** 随着日常研究与交流，经验、修订、多源证据和纠错持续累积，所有记录都可查证、可乐观锁修订、可非破坏性撤回。
4. **换个 AI 或新开窗口，接着干活。** Codex、Gemini / Antigravity、Claude Code 等支持 CLI 的客户端共用同一份本地知识库，继承已保存的发现、纠正与任务进度（*保留的是已沉淀成果，聊天全文不会自动搬运*）。
5. **本地优先、数据自主、不绑定平台。** 核心基于纯 **Python 3.10+ 标准库** + SQLite（WAL）。无云端账号、无遥测、无平台锁定，随时备份迁移。

---

## 与普通 AI 记忆工具的区别

| 方式 | 保留判断条件与例外 | 来源追溯与修订 | 本地可迁移 | 跨 AI 接续 | 核心零依赖 |
|---|:---:|:---:|:---:|:---:|:---:|
| 普通聊天记忆 | 很难（常压成摘要） | 有限 | 视平台而定 | 否 | — |
| 关键词 / grep 搜索 | 否 | 仅文件行号 | 是 | 否 | 是 |
| 重型云端 RAG 平台 | 通常仅切片召回 | 部分支持 | 否 | 有限 | 否 |
| **林迪助手** | **一等字段保留条件、例外与纠正** | **多证据绑定、块 ID 与图片哈希** | **是（SQLite + MD）** | **是（共享本地库）** | **是（标准库）** |

---

## 快速开始

### 1. 十秒零配置体验

```bash
git clone https://github.com/EllisMorrow/LindyAssistant.git
cd LindyAssistant
python scripts/demo.py --lang zh-CN
```

*(macOS / Linux 可使用 `python3 scripts/demo.py --lang zh-CN`。)*  
在自动清理的临时目录中跑通 9 步闭环（体检 → 注册示例库 → 权限规则 → 扫描 → 读授权页 → 拦截排除页 → 保存候选 → 独立进程召回 → 检查点接力），零风险、零配置。

### 2. 一条命令安装 Skill

```powershell
# Windows PowerShell
.\install.ps1

# macOS / Linux（Python 3.10+）
python3 scripts/install.py --client auto
```

也可以直接把仓库地址交给任意能执行本地命令的 AI：

> “请从 `https://github.com/EllisMorrow/LindyAssistant` 安装并验证林迪助手：阅读 `docs/AGENT-SETUP.zh-CN.md` 和 `docs/INSTALLATION.zh-CN.md`，用 `scripts/install.py` 建立联接（勿只复制 `SKILL.md`），再跑通 `python scripts/demo.py --lang zh-CN`，不要碰我的私人文件。”

> **关于 `npx skills add` 的说明**：通用 Skill 安装器通常只复制 `LindyAssistant/` 子目录，不会携带父目录的 `lindy_assistant/` Python 核心包。请完整克隆或解压仓库并使用 `scripts/install.py`，确保联接同时解析两套文件。

### 3. 直接说自然语言

- “使用林迪助手，接入这个笔记目录，先只允许读这两篇核心笔记。”
- “对比以前 HTTP 422 和 503 重试的经验，列出两条记录和例外。”
- “记住这个纠正：大光比正午拍摄不要过度提亮高光。”
- “接续上一个 AI 的研究进度。”
- “这次聊天不要保存。” / “这次独立分析，不参考我的历史知识。”

---

## 适用场景

林迪助手是**通用领域**的——凡是“**换个条件，答案就会变**”的长期实践都适用：

- **专业研究与深度分析** — 长期追踪观点演变、相互冲突的文献、引证来源与历次修正。
- **软件开发与故障复盘** — 跨编程 Agent 复用线上故障教训、重试例外与架构取舍。
- **个人学习与知识沉淀** — 把零散阅读笔记组织成结构化认知，区分已验证结论与待核猜测。
- **长期项目管理** — 在多个工具与窗口之间持续继承决策依据、约束条件与未决待办。
- **摄影、园艺、烘焙等实践技艺** — 记住布光条件、发酵环境、设备清单与常见翻车原因。

---

## 当前已实现能力（`v0.6.0`）

*以下核心机制已实现并通过隔离合成测试；长期真实对话与跨客户端盲测（Level 4–6）仍在持续验证中——详见[路线图](docs/ROADMAP.zh-CN.md)。*

| 能力 | 现状说明 |
|---|---|
| **低 Token 研究准备与单次接手** | 增强 `read-batch`（`--mode overview\|focused\|deep\|incremental`、`--expand`、`--resolve-aliases`、`--max-chars`/`--cursor`、`--compact`）：跨批去重共享块 UUID 与多别名重复请求、复用实时 `image_status`、汇总已有知识，并通过**纯哈希**可重建覆盖缓存跳过未改页面（缓存绝不存放正文原文；局部修改仅返回变更块与标题上下文，大改自动回退全文）。单次 `resume --mode daily --with-handoff` 合并环境状态、认知概览、活跃检查点与可选召回；精简常驻 `SKILL.md` 减少约 31% 固定上下文开销。 |
| **多格式知识库与独立关系索引** | 纯标准库原生解析 **Logseq（文件版）**、**Tine**、**Obsidian（v1.9+ YAML）**、通用 **Markdown** 与 **混合库**（*显式拒绝纯数据库版 Logseq `db.sqlite`，自动跳过 `logseq/bak`、`logseq/recycle`、`logseq/version-files` 内部备份快照以消除虚假别名与块碰撞*）。`index-auth` 解耦非排除页建档与 AI 正文阅读权限（新增授权默认**关闭**，`exclude` 绝对优先，显式 `catalog_only` 不被覆盖）。`read` 主动附带 `relation_hints` 提醒空页/短桩与别名归属；`os.scandir` 增量检查在 1.3 万页规模无变化耗时约 `0.3–0.36s`（零 LLM/语义模型）。 |
| **渐进式图谱学习** | 从 1–3 篇核心笔记起步（支持 `pages/` 与 `journals/` 多级子目录），按需扩圈，绝不擅自扩大正文权限。 |
| **主动长期记忆** | 从对话中提炼高价值经验、偏好、失败与纠正并保存为对话记忆（`--dialogue-source`），不做后台监听。 |
| **召回优先检索与接力** | L0–L3 分层召回（**优先避免遗漏关键条件与纠正 > 相关召回 > 精确率 > Token 成本 > 速度**）；只读 `resume --mode daily` 配合 16 位 `state_token` 与乐观锁检查点。 |
| **证据追溯与版本保护** | 多证据绑定、图片 SHA-256 追踪、`--expected-rev` 乐观锁、非破坏性 `retract` 与 4 类单跳结构关系。 |
| **安全备份与迁移** | WAL 安全 ZIP 导出 + SHA-256 清单，仅允许恢复至空目录，迁移时通过 Bottom-k MinHash 校验图谱身份。 |

---

## 工作原理

```mermaid
flowchart TD
    U["你 · 自然语言"]
    A["AI 助手<br/>Codex · Gemini · Claude Code"]
    S["林迪助手 Skill<br/>学习、召回与接力规范"]
    P["本地 Python 核心<br/>权限 · 关系索引 · 检索 · 证据"]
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

原始笔记**严格只读**。五类权限（`core` / `progressive` / `reference` / `catalog_only` / `exclude`）确保排除页面不读、不存、不计数、不回显。

---

## 可选离线语义检索

核心默认**零 ML 依赖**。需要更强的口语、忘词及跨语言召回时，可在仓库外隔离环境按需启用 **`Xenova/bge-m3` INT8 ONNX**（约 586 MB / 558 MiB + 约 150 MiB 隔离依赖）：

- **绝不自动下载**：每个会话最多简短提醒一次（7 天冷却，随时可永久关闭），绝不阻塞任务。
- **免维护自动增量索引**：派生向量存于 `<cache_root>/semantic_vectors_<graph_id>.sqlite`，检索前自动增量同步（无变化 <2 ms 短路，零模型加载）。
- **已核验下载源**：官方 `huggingface`，以及文件精确一致的国内镜像 `modelscope`（5/5 完整 64 位 SHA-256 一致）与 `hf-mirror`（5/5 HTTP 206 + 精确字节一致；大陆实网速度未在本环境测速）。详见 [docs/SEMANTIC-MODELS.zh-CN.md](docs/SEMANTIC-MODELS.zh-CN.md)。
- **克制的资源占用**：无状态 `AF_PIPE`/`AF_UNIX` 编码 Worker（`stdin` 传密钥），无网络端口、无系统服务、默认闲置 **30 分钟**自动释放（支持设为 `0` 即用即放）。
- **诚实边界**：语义模型对反义否定句仍给高相似分（`bge-m3` 实测约 `0.73`），仅作候选召回，最终判断必须核对原文条件、例外与人工纠正。

---

## 隐私、客户端与平台

- **本地存储 ≠ 离线 AI 推理**：笔记、数据库、检查点、配置、关系索引与可选模型权重全部保存在**仓库外**且完全归你所有；但若你使用**云端 AI 客户端**，你允许它读取的片段仍会发往对应模型服务商，受其隐私政策约束。
- **客户端与平台**：已在 **Windows 10/11** 实测 **Codex** 与 **Gemini / Antigravity**（目录联接）；安装器兼容 **Claude Code**（`~/.claude/skills`）及 CLI Agent。符合 [Agent Skills](https://agentskills.io/specification) 规范。macOS / Linux 使用可移植标准库路径与符号链接（本机未做桌面客户端全流程自动化实测）。

---

## 文档导航

| 读者 | 入口 |
|---|---|
| **快速上手** | [快速开始](docs/QUICK-START.zh-CN.md) · [安装与部署](docs/INSTALLATION.zh-CN.md) · [零基础教程](docs/USER-GUIDE.zh-CN.md) · [常见问题](docs/FAQ.zh-CN.md) · [试用环境](docs/TRIAL-GUIDE.zh-CN.md) |
| **AI Agent** | [自适应部署](docs/AGENT-SETUP.zh-CN.md) · [零背景接入](docs/AGENT-ONBOARDING.zh-CN.md) · [SKILL.md](LindyAssistant/SKILL.md) · [中文学习规范](LindyAssistant/LEARNING_GUIDE.zh-CN.md) |
| **参考手册** | [CLI 手册（48 命令）](docs/CLI-REFERENCE.zh-CN.md) · [架构设计](docs/ARCHITECTURE.zh-CN.md) · [权限说明](docs/PERMISSIONS.zh-CN.md) · [语义模型](docs/SEMANTIC-MODELS.zh-CN.md) · [隐私与安全](docs/PRIVACY-AND-SECURITY.zh-CN.md) |
| **运维与扩展** | [多 Agent 与迁移](docs/MULTI-AGENT-AND-MIGRATION.zh-CN.md) · [外部工具](docs/EXTERNAL-TOOLS.zh-CN.md) · [扩展工具](docs/EXTENDING-TOOLS.zh-CN.md) · [故障排查](docs/TROUBLESHOOTING.zh-CN.md) |
| **项目与国际化** | [路线图](docs/ROADMAP.zh-CN.md) · [变更记录](docs/CHANGELOG.zh-CN.md) · [术语表与双语维护](docs/GLOSSARY-AND-I18N.md) · [贡献指南](CONTRIBUTING.md) · [安全说明](SECURITY.md) · [第三方声明](THIRD_PARTY_NOTICES.md) |

---

## 开源协议

本项目采用 **`GNU General Public License v3.0 only`（`SPDX-License-Identifier: GPL-3.0-only`）**，全文见 [LICENSE](LICENSE)。可选模型、运行依赖及外部工具继续遵循各自原许可证（[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)）。你的个人笔记和知识库始终归你本人所有。

<details>
<summary>历史头图归档</summary>
<p align="center"><img src="docs/assets/banner.jpg" alt="早期林迪助手横幅主视觉" width="85%"></p>
</details>
