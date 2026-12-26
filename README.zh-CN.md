<p align="center">
  <a href="README.md">English</a> · <strong>简体中文</strong>
</p>

<p align="center">
  <img src="docs/assets/hero-zh-CN.jpg" alt="林迪助手工作流程图：记录经验、林迪助手本地整理保存、不同 AI 共享同一份记忆、用过去经验解决新问题" width="100%">
</p>

<div align="center">

# 林迪助手（Lindy Assistant）

**换个 AI，你的知识和经验依然延续。**  
*面向 AI Agent 的本地优先个人长期知识与经验助手。*

> **让知识和经验属于你，并能被不同的 AI 持续继承。**

[![版本](https://img.shields.io/badge/version-v0.5.0-2563eb)](https://github.com/EllisMorrow/LindyAssistant/releases)
[![许可证](https://img.shields.io/badge/license-GPL--3.0--only-ea580c)](LICENSE)
[![核心](https://img.shields.io/badge/core-Python%203.10%2B%20stdlib-0f766e)](docs/INSTALLATION.zh-CN.md)
[![本地优先](https://img.shields.io/badge/privacy-local--first-6d28d9)](docs/PRIVACY-AND-SECURITY.zh-CN.md)

[快速开始](#快速开始) · [动态演示](#效果演示) · [工作原理](#工作原理) · [可选语义检索](#可选离线语义检索) · [文档导航](#文档导航) · [English](README.md)

</div>

---

## 为什么需要林迪助手？

今天你花几个小时让 **AI A** 读懂了你的笔记、适用条件和人工纠正。  
明天换用 **AI B**——或者只是新开一个聊天窗口——一切又得从零讲起。

**林迪助手**为不同的 AI Agent 提供一套**共享、本地、受权限控制的长期记忆**：

- **跨 AI 共享同一份资产**：Codex、Gemini / Antigravity、Claude Code 及其他支持 CLI 的 Agent 共用同一个 SQLite 知识库、修订历史、人工纠正与任务检查点。
- **核心零第三方依赖**：纯 **Python 3.10+ 标准库** + 内置 SQLite（WAL）。无云端账号、无遥测、无收费 API、无后台常驻服务。
- **克制且讲证据**：严格区分正式原则、人工纠正、候选知识与 AI 推断，保留适用条件、例外、来源与图片哈希，不把笔记压成模糊摘要。
- **召回优先的混合检索**：开箱即用 SQLite FTS5 + 稀疏线索；可选启用仓库外离线 **`Xenova/bge-m3` INT8 ONNX**（永不自动下载，检索前自动增量同步，默认闲置 30 分钟释放内存）。

> **它不是什么**：林迪助手不内置大语言模型、视觉模型或云端服务。它以 **AI Skill 为核心入口、以本地轻量 Python 程序为配套基础**（仅复制单个 `SKILL.md` 无法独立运行）。

---

## 效果演示

<p align="center">
  <img src="docs/assets/demo-zh-CN.gif" alt="虚构园艺示例演示：AI A 保存盆栽浇水与阴雨例外，新窗口中的 AI B 召回并完成决定性差异核对" width="88%">
</p>

*基于虚构园艺示例（`examples/demo_garden/`）的演示场景，不包含任何真实个人数据。*

---

## 快速开始

### 1. 十秒零配置体验

```bash
git clone https://github.com/EllisMorrow/LindyAssistant.git
cd LindyAssistant
python scripts/demo.py --lang zh-CN
```

在独立临时目录中自动跑通 9 步闭环（体检 → 注册示例库 → 权限规则 → 扫描 → 读授权页 → 拦截排除页 → 保存候选 → 独立进程召回 → 检查点接力），完成后自动清理。

### 2. 一条命令安装 Skill

```powershell
# Windows PowerShell
.\install.ps1

# macOS / Linux（任意支持 Python 3.10+ 的平台）
python3 scripts/install.py --client auto
```

或者直接把仓库地址交给任意能执行本地命令的 AI：

> “请从 `https://github.com/EllisMorrow/LindyAssistant` 安装并验证林迪助手：阅读 `docs/AGENT-SETUP.zh-CN.md` 和 `docs/INSTALLATION.zh-CN.md`，用 `scripts/install.py` 建立联接（勿只复制 `SKILL.md`），再跑通 `python scripts/demo.py --lang zh-CN`，不要碰我的私人文件。”

> **关于 `npx skills add` 的诚实说明**：`vercel-labs/skills` 默认只复制 Skill 子目录，不会携带父目录中的 `lindy_assistant/` Python 核心包。请使用 `scripts/install.py`（或完整克隆仓库）以确保联接正确解析两套文件。

### 3. 直接说自然语言

打开 Codex、Gemini / Antigravity 或 Claude Code，直接说：

- “使用林迪助手，先帮我接入这个笔记目录，只允许读这两篇核心笔记。”
- “查一下以前阴雨天室内盆栽发黄的经验，注意看有没有例外。”
- “记住这个纠正：HTTP 422 参数校验错误不要自动重试。”
- “接续上一个 AI 的研究进度。”
- “这次聊天不要保存。” / “这次独立分析，不参考我的历史知识。”

---

## 核心能力

| 能力 | 说明 |
|---|---|
| **渐进式图谱学习** | 从 1–3 篇核心笔记起步（支持 `pages/` 与 `journals/` 多级子目录），按需扩圈，绝不擅自扩权。 |
| **主动长期记忆** | 将对话中的高价值经验、偏好、失败与纠正存为原生对话记忆（`--dialogue-source`），不做后台聊天监听。 |
| **跨 AI 接力与防遗忘** | 只读 `resume --mode daily` 配合 16 位 `state_token` 与乐观锁检查点，新窗口低成本恢复全局。 |
| **召回优先检索** | **关键条件与纠正不遗漏 > 相关召回 > 精确率与排序 > Token 成本 > 响应速度**；支持中英与跨语言检索。 |
| **证据追溯与版本保护** | 多证据绑定、图片 SHA-256 追踪、`--expected-rev` 乐观锁、非破坏性 `retract` 与 4 类单跳结构关系。 |
| **安全备份与迁移** | WAL 安全 ZIP 导出 + SHA-256 清单，仅允许恢复至空目录，迁移时校验图谱身份。 |

---

## 工作原理

```mermaid
flowchart TD
    U["你 · 自然语言"]
    A["AI 助手<br/>Codex · Gemini · Claude Code"]
    S["林迪助手 Skill<br/>学习、记忆与召回规范"]
    P["本地 Python 核心<br/>权限 · 检索 · 证据 · 检查点"]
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

五类页面权限（`core` / `progressive` / `reference` / `catalog_only` / `exclude`）确保排除页面不读、不存、不发给模型、不回显。

---

## 可选离线语义检索

核心默认**零 ML 依赖**。需要更强的口语、忘词及跨语言召回时，可在仓库外隔离环境按需启用 **`Xenova/bge-m3` INT8 ONNX**（约 586 MB / 558 MiB + 约 150 MiB 隔离依赖）：

- **绝不自动下载**：每个会话最多简短提醒一次（7 天冷却，随时可永久关闭），绝不阻塞原任务。
- **免维护自动增量索引**：派生向量存放在 `<cache_root>/semantic_vectors_<graph_id>.sqlite`，检索前自动增量同步（无变化 <2 ms 短路，零模型加载）。
- **已核验下载源**：官方 `huggingface`，以及文件精确一致的国内镜像 `modelscope`（5/5 完整 64 位 SHA-256 一致）与 `hf-mirror`（大陆实网速度未在本环境测速）。详见 [docs/SEMANTIC-MODELS.zh-CN.md](docs/SEMANTIC-MODELS.zh-CN.md)。
- **克制的资源占用**：无状态 `AF_PIPE`/`AF_UNIX` 编码 Worker（`stdin` 传密钥），无网络端口、无系统服务、默认闲置 **30 分钟**自动释放（支持设为 `0` 即用即放）。
- **诚实边界**：语义模型对反义否定句仍给高相似分（`bge-m3` 实测约 `0.73`），仅作候选召回，最终判断必须核对原文条件、例外与人工纠正。

---

## 隐私、客户端与平台

- **数据归属**：笔记、数据库、检查点、配置、模型权重与向量库全部保存在**仓库外**，正常使用绝不会导致个人资料公开或被纳入 GPL 许可。
- **云端宿主提醒**：本地存储不阻止云端 AI 接收你允许发送的文字或图片，请自行确认所用客户端的隐私条款。
- **客户端与平台**：已在 **Windows 10/11** 实测 **Codex** 与 **Gemini / Antigravity**；安装器兼容 **Claude Code**（`~/.claude/skills`）及 CLI Agent。符合 [Agent Skills](https://agentskills.io/specification) 规范。macOS / Linux 核心代码可移植（本机未做桌面端全流程实测）。

---

## 文档导航

| 读者 | 入口 |
|---|---|
| **快速上手** | [快速开始](docs/QUICK-START.zh-CN.md) · [安装与部署](docs/INSTALLATION.zh-CN.md) · [零基础教程](docs/USER-GUIDE.zh-CN.md) · [常见问题](docs/FAQ.zh-CN.md) · [试用环境](docs/TRIAL-GUIDE.zh-CN.md) |
| **AI Agent** | [自适应部署](docs/AGENT-SETUP.zh-CN.md) · [零背景接入](docs/AGENT-ONBOARDING.zh-CN.md) · [SKILL.md](LindyAssistant/SKILL.md) · [中文学习规范](LindyAssistant/LEARNING_GUIDE.zh-CN.md) |
| **参考手册** | [CLI 手册（43 命令）](docs/CLI-REFERENCE.zh-CN.md) · [架构设计](docs/ARCHITECTURE.zh-CN.md) · [权限说明](docs/PERMISSIONS.zh-CN.md) · [语义模型](docs/SEMANTIC-MODELS.zh-CN.md) · [隐私与安全](docs/PRIVACY-AND-SECURITY.zh-CN.md) |
| **运维与扩展** | [多 Agent 与迁移](docs/MULTI-AGENT-AND-MIGRATION.zh-CN.md) · [外部工具](docs/EXTERNAL-TOOLS.zh-CN.md) · [扩展工具](docs/EXTENDING-TOOLS.zh-CN.md) · [故障排查](docs/TROUBLESHOOTING.zh-CN.md) |
| **项目与国际化** | [路线图](docs/ROADMAP.zh-CN.md) · [变更记录](docs/CHANGELOG.zh-CN.md) · [术语表与双语维护](docs/GLOSSARY-AND-I18N.md) · [贡献指南](CONTRIBUTING.md) · [安全说明](SECURITY.md) · [第三方声明](THIRD_PARTY_NOTICES.md) |

---

## 开源协议

本项目采用 **`GNU General Public License v3.0 only`（`SPDX-License-Identifier: GPL-3.0-only`）**，全文见 [LICENSE](LICENSE)。可选模型、运行依赖及外部工具继续遵循各自原许可证（[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)）。你的个人笔记和知识库始终归你本人所有。

<details>
<summary>历史头图归档</summary>
<p align="center"><img src="docs/assets/banner.jpg" alt="早期林迪助手横幅主视觉" width="85%"></p>
</details>
