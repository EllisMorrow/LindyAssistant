<p align="center">
  <a href="README.md">English</a> · <strong>简体中文</strong>
</p>

<p align="center">
  <img src="docs/assets/expert-zh-CN.jpg" alt="林迪助手：让 AI 学会你的专业经验，通过学习笔记、对比案例和跨 AI 接续一起判断新问题" width="100%">
</p>

<div align="center">

# 林迪助手（Lindy Assistant）

**你花了多年积累专业经验。现在，让 AI 向你学习。**  
给出一个问题和几篇起始笔记。林迪助手帮你沿着别名、标签和引用分批整理获准使用的资料，让 AI 比较案例、核对原文，并把有出处的发现留给下一次研究。

> 试着问：*“我在哪些情况下推翻了以前的判断？请把当时写下的理由和事后补充的解释分开。”*

[![版本](https://img.shields.io/badge/version-v0.14.0-2563eb)](https://github.com/EllisMorrow/LindyAssistant/releases/tag/v0.14.0)
[![CI](https://github.com/EllisMorrow/LindyAssistant/actions/workflows/ci.yml/badge.svg)](https://github.com/EllisMorrow/LindyAssistant/actions/workflows/ci.yml)
[![许可证](https://img.shields.io/badge/license-GPL--3.0--only-ea580c)](LICENSE)
[![核心](https://img.shields.io/badge/core-Python%203.10%2B%20stdlib-0f766e)](docs/INSTALLATION.zh-CN.md)

[官方网页](https://ellismorrow.github.io/LindyAssistant/zh-CN/) · [功能全景](docs/FEATURE-OVERVIEW.zh-CN.md) · [快速开始](#快速开始) · [效果演示](#效果演示) · [研究提示词](docs/PROMPTS.zh-CN.md) · [Level 1–6 路线](#长期能力路线level-16) · [文档导航](#文档导航) · [English](README.md)

*需要 Python 3.10+。示例可独立运行。研究自己的笔记时，搭配能执行本地命令的 AI 客户端使用。知识保存在本地，云端模型可能处理你提供的摘录。接续的是保存的成果和进度，不包含完整聊天。*

</div>

---

## 快速开始

### 1. 免费试用示例（临时目录，不碰私人笔记）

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

> “请从 `https://github.com/EllisMorrow/LindyAssistant` 安装并验证林迪助手：阅读 `docs/AGENT-SETUP.zh-CN.md` 和 `docs/INSTALLATION.zh-CN.md`，完整克隆仓库（勿只复制 `SKILL.md`），用 `scripts/install.py` 建立联接，再在临时目录跑通 `python scripts/demo.py --lang zh-CN`。未经我明确许可，不要扫描我的私人笔记、不要下载任何语义模型，也不要扩大权限。”

> **关于 `npx skills add`**：通用 Skill 安装器通常只复制 `LindyAssistant/` 而遗漏 `lindy_assistant/` Python 核心包。请完整克隆或解压仓库并运行 `scripts/install.py`。

### 3. 直接说自然语言

- “使用林迪助手接入这个笔记目录，先只允许读这两篇起始笔记。”
- “用我过去的经验分析这次问题。先列相同点，再找一个足以改变结论的差异并给出原文位置。”
- “记住这个纠正：大光比正午拍摄不要过度提亮高光。”
- “接续上一个 AI 的研究进度。”
- “这次聊天不要保存。” / “这次独立分析，不参考我的历史知识。”

更多可直接复制的研究提示词：[docs/PROMPTS.zh-CN.md](docs/PROMPTS.zh-CN.md)。

---

<a id="当上万篇笔记遇上有限上下文"></a>

## 当上万篇笔记遇上有限上下文

<p align="center">
  <img src="docs/assets/research.webp" alt="从翻找成堆的笔记到和 AI 一起查看三张相关卡片" width="88%">
</p>
<p align="center"><em>AI 生成的概念插画，非产品截图。原始笔记始终只读留在你的设备上。</em></p>

假设你多年积累了**数千甚至上万篇个人笔记**，想让 AI 真正深入研究某个专业问题。相关线索往往分散在**数百篇笔记、引用块、别名、标签、图片和长期研究记录**里。

- **没有林迪助手时**：AI 单次上下文很快装满。你得自己到处翻找、筛选、分批粘贴资料；一旦上下文耗尽、新开窗口或换个 AI，又得从头解释背景。
- **使用林迪助手后**：你只需给出**研究目标**、**少量核心起始笔记**和**允许阅读的范围**。本地程序负责确定性的发现、别名解析、去重与增量检查；宿主 AI 则在授权范围内渐进式探索、选择性精读、提炼证据、保留条件与例外，并在下个窗口或另一个 AI 里继续推进。

---

## 目标驱动的渐进式学习

| 本地 Python 程序（确定性工作） | 宿主 AI 助手（理解与推理） |
|---|---|
| 资料发现、全库关系索引、别名与标签解析 | 理解语境、归纳规律与权衡取舍 |
| 批量材料准备、共享块与多别名去重 | 对比适用条件、例外与反例 |
| 纯哈希增量检查、阅读覆盖跟踪与边界分页 | 提出新问题、产生研究洞察 |
| 长期保存、证据追溯、检索引擎与任务检查点 | 把过去沉淀的经验审慎用于新问题 |

直接复用你已有的 AI 客户端（Codex、Gemini / Antigravity、Claude Code 等支持本地 CLI 的 Agent）与轻量本地 Python 程序即可起步。

---

<a id="效果演示"></a>

## 效果演示

**“同样是叶子打蔫，上次浇水就好了。这次也一样吗？”**

<p align="center">
  <img src="docs/assets/evidence.webp" alt="机器人和用户对照两盆叶子萎蔫但土壤湿度不同的植物" width="82%">
</p>
<p align="center"><em>AI 生成的概念插画，非产品截图。可在<a href="https://ellismorrow.github.io/LindyAssistant/zh-CN/#demo">官方网站</a>体验完整交互流程。</em></p>

<details>
<summary><strong>展开查看三格园艺漫画图解</strong></summary>
<p align="center">
  <img src="docs/assets/case-zh-CN.jpg" alt="案例漫画：同样是叶子打蔫，上次土壤干裂、这次土还湿，林迪助手提醒先核对条件再用过去的经验" width="90%">
</p>
</details>

*虚构园艺案例（`examples/demo_garden/`）。运行上方 `python scripts/demo.py --lang zh-CN` 可亲手演示权限控制、保存经验与独立进程召回。*

---

## 持续成长与跨 AI 继承

一项长期研究可以跨越**数百篇笔记、多次聊天、不同窗口与不同 AI Agent**：

1. **今天的研究变成未来的能力**：提炼出的判断、条件、反例与人工纠正会结构化保留并可随时查证、修订或撤回。
2. **换窗口或换 AI 不用重来**：一条 `resume --mode daily --with-handoff` 即可只读恢复环境状态、知识概览、活跃检查点与相关召回（*保留的是已沉淀成果，聊天全文不会自动搬运*）。
3. **知识归你所有，不锁定平台**：纯 Python 标准库 + 本地 SQLite（WAL）+ 派生 Markdown，随时备份迁移。

---

## 通用 Agent 记忆工具的常见重点 vs. 林迪助手的设计重点

不同工具在功能上有重叠，各自服务于不同场景；下表仅比较**设计重点**，不做绝对化评价或贬低：

| 维度 | 通用 Agent 记忆工具（常见重点） | 林迪助手（设计重点） |
|---|---|---|
| **核心目标** | 跨会话记住对话事实与偏好 | 通过多年笔记培养高度垂直的个人专家助手 |
| **知识起点** | 日常对话与 Agent 运行日志 | 用户自有只读 Markdown 笔记库 + 对话经验沉淀 |
| **学习对象** | 事实片段、偏好、任务信息 | 判断方法、适用条件、例外、反例与人工纠正 |
| **学习方式** | 会话自动捕获或聊天提炼 | 目标驱动、授权范围内的渐进式学习 |
| **原始资料结构** | 扁平记忆条目 / 单库 | 多格式笔记库（`Logseq`/`Tine`/`Obsidian`/`Markdown`）与统一文件准入 |
| **条件与证据** | 常以精简摘要为主 | 一等字段保留条件/例外、多证据块 ID 与图片 SHA-256 |
| **知识继承与复用** | 召回既往事实 | 任务检查点、纯哈希覆盖缓存与紧凑 `evidence_pack` |
| **长期发展方向** | 更稳的通用 Agent 记忆 | 专业研究、矛盾发现与人工主导的长期校准（Level 4–6） |

---

## 核心能力（`v0.14.0`）与适用场景

**v0.14.0 核心更新 —— 本地只读记忆库浏览器、控制面板易用性优化与统计修复 *（已纳入 v0.13.1 修复）***：
- **单文件本地只读记忆库浏览器（`memory` / `dashboard --with-memory`）**：零服务端、零外网、零大模型调用的离线 HTML 视图，四层浏览（KPI 总览与分布条、主题导航含未分类、每页 30 条筛选列表、详情页含条件/例外/出处/线索/已授权关联/演进链与可复制审核请求）。采用三阶段有界游标分页（`--before-cursor`）与全库授权 SQL 搜索（`--query`），知识超过 5,000～10,000+ 条仍可完整访问且避免全量正文加载。
- **可验证归属的快照安全管理**：每个生成 HTML 内嵌绑定 `(kind, full_instance_id)` 的单向 SHA-256 `lindy-owner` 标记；`--clean-snapshots [--dry-run]` **仅清理**当前实例精确归属校验通过的快照（绝不误删 `memory_backup.html` 等个人文件、旧版快照或其他实例快照），并拒绝覆盖归属不明的文件。
- **知识统计与任务展示修复（`v0.13.1` 修复）**：`status`、`status --summary`、`dashboard` 与 `memory` 共用同一只读权威口径，正确统计 `status == 'candidate'` 候选知识及候选专属主题，人工纠偏互斥不重复计数，对齐实时权限/出处/`image_evidence` 校验，消除合法任务误显示 `[受权限保护]` 并展示 `pause_reason` 与友好任务分桶。
- **控制面板易用性优化**：6 栏 KPI、中文优先模型/工具卡片与折叠技术详情、本地可读时间、仅在私有 HTML 中显示完整真实路径与复制按钮（聊天摘要继续脱敏）以及可选 `本地Tokens` 列。*老用户无需迁移数据库、无需重扫或重新学习（保持 `schema v11`）。*

**上期核心更新（`v0.13.0` —— 多知识库隔离、完整读取、可选本地模型协作与本地控制面板）**：
- **多知识库切换与隔离防护**：轻量 `vaults.json` 别名（`--vault`）、实例 ID 校验（`--expect-instance`）、`--no-create`、`--session-readonly`、进程级 `LINDY_DATA_ROOT`、显式 `vault-init`（拒绝非空目录与原始笔记目录）以及软链/联接规范化 `cache_root` 冲突拦截。
- **完整读取与虚拟概念页**：基于 `refs.target_norm` 游标分页查询无独立文件概念的已授权反链（零 Tine 依赖）、`read --block-id <UUID>` 定向读取授权块子树、大纲折叠与未展开引用计数、重复告警自动折叠（`--all-warnings` 查看全量）。
- **可选回环本地模型与 Tine 适配**：默认关闭、仅限本机回环（含 DNS 解析校验）的 OpenAI 兼容辅助（`off` / `on_demand` / `smart`、有界分批、冷却熔断、端到端 `recall --cards --local-filter` 保护 `manual_correction`）以及 `tine.cli/1` 契约解析与分层探测。
- **本地控制面板、统一状态与功能全景**：`status --summary`、默认关闭的可选 `runtime-calls`、零服务端/零外网单文件 HTML `dashboard`（SHA-256 CSP、中英双语深浅色）及 [功能全景](docs/FEATURE-OVERVIEW.zh-CN.md)。

**上期核心更新（`v0.12.0` —— 深度学习、诚实缺口检查与依赖精准保护）**：

- **围绕主题深入探索（`study-frontier`）**：沿双链、大纲、块引用/嵌入、反链、标签及按需未链接提及渐进展开，可穿透短目录/总纲页触达深层原则与案例；无 `structure` 索引时自动降级为同目录兄弟页与链接（当前仍要求含 `pages/` 与 `journals/` 目录结构，不支持完全扁平纯 `.md` 文件夹），并纳入 `__dialogue__` 对话经验。
- **主动发现学习遗漏（`study-frontier --check`）**：明确报告未探索分支、资源/深度/分支/输出截断原因（`stop_reasons` 与可续学 `boundary_pages`）、过期来源及结构化案例状态（`case_evidence_status`：`linked` / `partial` / `keyword_hint_only` / `unknown` / `not_required`），绝不把阅读计数或触达上限等同于“彻底掌握”（固定 `understanding: "unverified_by_program"`）。
- **跨窗口持续学习**：检查点可选保存 `study_stage`、`frontier_remaining` 与 `pause_reason`，在共享同一本地数据目录的受支持 Agent 之间从边界续学；新增完成页自动从保留待办中移除，任务标记 `completed` 自动清空旧暂停原因（*不包含跨设备/云端自动同步*）。
- **更精准的内容依赖与隐私保护（统一纳入 `v0.11.1` 修复）**：前向依赖仅检查实际被引用块的子树，避免无关兄弟块连带拦截（同时继续拦截被引用块子树及整页嵌入内的受限内容）；`exclude`/`catalog_only`/`missing` 依赖名统一脱敏为 `[restricted]`；`task-save` 即时输出同步脱敏不回显受限页名；修复多处未转义 SQLite 只读 URI（兼容空格/中文/`#`/`%` 路径）。
- **大型知识库查询优化与低 Token 开销**：命中 partial index（`idx_rel_refs_dst`）、复用预编译 `O(1)` 规则集合并保持紧凑有界输出，无新增常驻进程、额外模型或第三方核心依赖（保持 `schema v11`）。你可以直接说：*“围绕这个主题，深入学习我的知识体系”*、*“检查一下之前的学习还有哪些重要遗漏”*、*“继续上次没有完成的研究”* 或 *“结合以前的经验帮我分析这个新问题”*。

*诚实边界*：不保证 AI 永远不遗漏或 100% 掌握全部知识；效果随宿主模型与笔记组织方式变化；不宣称固定比例套餐 Token 节省；10,500 页 / 35,000 引用基准（约 `78 ms`、峰值 `0.85 MB`）系单机匿名合成数据实测，不作为普遍性能承诺。文档：[学习指南](LindyAssistant/LEARNING_GUIDE.zh-CN.md) · [命令参考](docs/CLI-REFERENCE.zh-CN.md) · [权限说明](docs/PERMISSIONS.zh-CN.md) · [架构说明](docs/ARCHITECTURE.zh-CN.md)。

**上一版重点（v0.11.0 —— 个人知识关联与运用能力增强）**：

- **极简领域知识地图与方法提示**：按需取得某领域的主干、有效纠偏、未核实缺口，以及基于用户明确依据提炼的 `when`/`limit` 适用提示（排除 AI 候选推断）。
- **原始笔记背景与跨来源关联**：按需继承大纲父级/标题路径与实时鉴权 1 跳邻居，并通过带方向语义的显式概念关联（如前提、限制、反例、修正）打通对话经验与笔记知识。
- **可选优先级与候选标记发现**：提供只读的候选标记/标签发现，并支持用户确认后的块级、标签与条目级有界优先级配置（保留相关性与人工纠偏置顶，不硬编码私人符号，避免 AI 自强化循环）。
- **关联总预算与持久化安全**：跨条目共享邻居自动去重并受单请求总字符上限约束；概念关联纳入备份与恢复，遇损坏或图谱不匹配拒绝静默覆盖。
- **跨领域与轻量化**：适用于软件工程、学习、研究与日常经验管理，保持 `schema v11` 与零新增强制依赖。文档：[学习指南](LindyAssistant/LEARNING_GUIDE.zh-CN.md) · [命令参考](docs/CLI-REFERENCE.zh-CN.md) · [架构说明](docs/ARCHITECTURE.zh-CN.md)。

**上一版重点（v0.10.0 —— 可选外置视觉捕获与 OpenBar 只读行情精简）**：

- **可选 Windows 后台窗口捕获（`tools/window_capture/cli.py`）**：零 pip 依赖（Win32 `PrintWindow` + 系统内置 `gdiplus.dll`），支持一次捕获 OpenBar 等多周期窗口的单张合图（`standard` 1920 PNG、`hd` 2560 PNG、`raw` 与原始像素 `region` 裁剪）；默认精简返回（约 303 字符，`--verbose` 约 931 字符），支持本机隐私遮挡（`--mask` / `--privacy-config`）与 fail-closed 的 `--privacy-profile chart-only`。不修改 OpenBar、不依赖行情 API、禁回退全桌面截屏。
- **视觉优先路由**：`SKILL.md` 极简路由让日常看盘直达“一次截图→读图”，避免无关知识库 `scan`、召回或 API 调用。
- **可选无状态行情精简工具（`tools/openbar_bars.py`）**：纯标准库、仅允许本机回环并绕过系统代理，按需提供无损十进制 CSV（在同源 140 根 30m 离线样本中，返回文本从 `20,072` 降至 `7,996` 字符；按近似 BPE 估算约降 51%，**不代表** Gemini/Codex 固定套餐节省比例）、客观 K 线数学统计（不含交易信号或近似 EMA）及回放防泄露守卫。
- **诚实边界**：核心保持跨平台纯标准库（schema `v11`，零新增强制依赖）。视觉理解取决于宿主 AI；遮挡规则不自动识别所有敏感界面；不包含自动交易/下单；未宣称所有窗口/DPI/布局均已实测。文档：[窗口截图](docs/WINDOW-CAPTURE.zh-CN.md) · [行情精简](docs/OPENBAR-BARS.zh-CN.md)。

**上一版重点（v0.9.0 —— 长期知识演变、学习边界与经验导航）**：

- **按需主题语义导航（`recall --nav` / `--overview --topic`）**：返回本主题已授权经验系列（含分支计数的演变链族、`map` 锚点、同源分组）、单跳关联主题及三层主题级边界（`evidence` 客观证据、`gaps` 待补缺口、`understanding: unverified_by_program` 理解未由程序核实）。简单单点问题保持轻量，不被无关主题打扰。
- **有界多步演变追溯（`recall --id <ID...> --trace-chain [--max-hops]`）**：沿 `supersedes_id` 双向追溯已授权的前后经验与分支，防环且遇受限节点静默停止；区分 `queried` 与 `chain_tail`（*链尾不等于必然最正确*）。
- **只读历史观点回查（`recall --include-superseded`）**：在独立 `superseded` 分区查看已授权的历史淘汰记录，不自动复活，也不混入现行知识。
- **QuickKV 数据目录强隔离**：`qkv-search`（支持 `--quickkv-data-root`、`--mode`）、`tool-status --deep` 与 `structured/quickkv_client.py` 强制校验显式数据目录及响应 `profile.root`，防止静默回退到活动桌面实例。

> **通俗示例（跨会话理解经验演变）**  
> 早期记录：*叶片发蔫后浇水曾经有效*。后续补充：*浇水前需先检查盆土湿度*。后来纠正：*盆土仍湿润时应排查根系与排水*。  
> 新会话询问：“上次浇水有用，今天又蔫了，还应该继续浇水吗？”  
> 林迪助手会优先找出人工纠正、按需回溯完整演变链和已淘汰旧误区、标明尚未核实的资料（如未读图片或只读了首段的长文），并在缺少当前条件时先提醒核对，而不是盲目套用旧结论。

```mermaid
flowchart LR
    Q["新问题 / 新会话"] --> L0["单点 --cards 或按需 --nav"]
    L0 -->|"看演变与分支"| C["--trace-chain（实时鉴权、有界）"]
    L0 -->|"查淘汰历史"| H["--include-superseded（独立只读区）"]
    L0 -->|"看认知边界"| B["evidence · gaps · 程序未验证理解"]
    C --> A["结合条件、例外与原文作答"]
    H --> A
    B --> A
```

*诚实边界*：目录示例不代表完整知识，来源页数与图片哈希不证明模型已读懂，无直接链接的潜在跨笔记关联在未安装语义模型时可能漏检；实际效果取决于宿主模型与笔记组织方式。

*无需数据库迁移（保持 schema `v11`），无新增核心依赖。* 普通用户仅需 Python 3.10+ 与内置 SQLite；**可选结构化研究扩展**（默认关闭）支持与 QuickKV v2.1.3 及林迪引擎 v0.3.11 联动处理多变量记录与原生模板。[CLI 命令参考](docs/CLI-REFERENCE.zh-CN.md) · [结构化研究指南](docs/STRUCTURED-RESEARCH.zh-CN.md)

适用于所有“**换个条件，答案就会变**”的长期实践：专业研究、软件故障复盘、长期项目管理、个人学习、摄影、烘焙与园艺等。

- **统一智能排除与多格式知识库**：支持 **Logseq（文件版）**、**Tine**、**Obsidian（v1.9+ YAML）**、通用 **Markdown** 与 **混合库**（*拒绝纯数据库版 Logseq `db.sqlite`*）。自动跳过软件/备份/回收内部目录且不误删正常归档笔记，并通过只读 `scan --preview --details` 提示疑似备份或嵌套库目录。
- **低开销批量准备与证据汇总**：`read-batch` 自动去重共享块、使用纯哈希覆盖缓存，并附带紧凑 `evidence_pack` 区分人工纠正、已有条目与待复核项，在敏感修改及周边文案变更时提醒复核。
- **主动记忆、召回优先与安全**：L0–L3 分层召回、对话记忆（`--dialogue-source`）、可选离线 `bge-m3` INT8 ONNX 混合检索（*下载前先征得同意，闲置 30 分钟自动释放*）、版本锁修订（`--expected-rev`）、非破坏性 `retract`、图片 SHA-256 追踪及 WAL 安全备份恢复。

<details>
<summary><strong>技术补充：跳过清单、Token 估算、建档边界与外部资料</strong></summary>

- 完整跳过目录列表（`logseq/bak`、`logseq/.tine-trash`、`.obsidian`、`.git`、`.sync`、库根以下点目录/点文件等）、`admission.py` 与全部 CLI 参数见 [docs/CLI-REFERENCE.zh-CN.md](docs/CLI-REFERENCE.zh-CN.md) 与 [docs/PERMISSIONS.zh-CN.md](docs/PERMISSIONS.zh-CN.md)。
- [CHANGELOG.zh-CN.md](docs/CHANGELOG.zh-CN.md) 中的对照表采用透明字符启发式估算，**不能**直接等同于模型服务商的实际账单 Token 节省比例。
- 全库关系建档仅解析结构关系（链接、别名、标签、块范围），**不等于**全文学习或 AI 已经理解，也绝不读取或向量化未授权正文。
- 外部 PDF、论文与网页可借助你接入的可选外部工具（如 MCP/CLI）检索读取，但林迪助手本身**未内置**通用 PDF/网页引擎，且知识存储仍需绑定有效图谱来源页。

</details>

---

## 长期能力路线（Level 1–6）

> **概念区分**：**Level 1–6** 是产品长期能力分级路线，不同于日常召回时的 **L0/L1/L2/L3** 检索与知识层级。**Level 5–6 属于长期核心目标**，并非已完成的全自动功能。

| 级别 | 能力名称 | 一句话理解 | 当前实际状态 |
|---|---|---|---|
| **Level 1** | **保存** | 长期保存知识、经验、纠正与来源证据 | 已有基础（持续验证） |
| **Level 2** | **找回** | 库不断变大时仍能低成本找到相关知识 | 已有基础（持续验证） |
| **Level 3** | **串联** | 跨聊天窗口、跨 AI 继承进度与结构关联 | 已有基础（持续验证） |
| **Level 4** | **应用** | 结合条件、例外、反例与原文辅助解决新问题 | 依赖宿主 AI |
| **Level 5** | **发现盲点** | 在合适时机主动想起相关经验、矛盾与盲区 | 未来愿景（仅提示词规范） |
| **Level 6** | **反馈修正** | 靠真实结果、反馈与纠正持续校准认知 | 未来愿景（人工主导） |

**Level 5–6 的未来长期研究方向**（*规划方向，尚未实现*）：
- 用户目标驱动的知识关联与长期研究问题清单
- 主动发现新旧知识之间的矛盾
- 从过去案例中找出容易忽视的反例
- 基于反馈发现值得进一步验证的规律
- 发现认知盲区和潜在研究机会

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
- **Skill 与本地 Python 程序配合运行**，仅复制单个 `SKILL.md` 无法独立运行，且宿主 AI 模式需具备本地执行能力（如 Codex 或已验证的本地非即时模式；2026-12-26 Windows Plus 实测中，ChatGPT Instant 未能调用本地 Skill/CLI/MCP，详见 [FAQ](docs/FAQ.zh-CN.md) 与 `DECISIONS.md` `D-026`）。
- **全库关系建档 ≠ 全文学习；本地资料解析 ≠ AI 已经理解；渐进式学习 ≠ 后台自主运行。**
- **跨窗口接续 ≠ 无限上下文或零遗忘。**
- **不**内置大语言模型，**不**训练宿主大模型权重，**不**能完整克隆用户人格，也**不**保证所有场景都能准确召回或正确应用。
- **本地知识存储 ≠ 云端 AI 完全离线**：SQLite、向量与索引留在你本机，但发给云端 AI 客户端的分析内容仍受该客户端隐私政策约束。
- **外部工具能力 ≠ 项目原生能力**：可选外部 MCP/CLI 工具（见 [docs/EXTERNAL-TOOLS.zh-CN.md](docs/EXTERNAL-TOOLS.zh-CN.md)）不属于本项目内置功能；PDF、网页等外部资料的存储仍须绑定有效图谱来源页。
- 五类权限（`core` / `progressive` / `reference` / `catalog_only` / `exclude`）确保排除页面不读、不存、不计数、不回显。

---

## 操作系统支持矩阵

| 平台 | Python CI（`60` 回归） | 桌面端 Skill 联接 | 可选真实 `bge-m3` 模型 |
|---|---|---|---|
| **Windows 10/11（x64）** | CI 自动验证（`3.10` / `3.13`） | 完整实测（Codex / Antigravity） | 已在维护者本机实测 |
| **Linux（Ubuntu x64）** | CI 自动验证（`3.10` / `3.13`，XDG 路径） | 符号链接脚本已 CI 测试；桌面客户端未实测 | 常规 CI 不下载模型（提供手动验证工作流） |
| **macOS（Apple Silicon `arm64`）** | CI 自动验证（`3.12`，`Library/` 原生路径） | 符号链接脚本已 CI 测试；桌面客户端未实测 | 常规 CI 不下载模型（提供手动验证工作流） |
| **macOS（Intel `x86_64`）** | 理论兼容（尚未实测） | 尚未实测 | 尚未实测 |

> 默认数据目录自动遵循系统规范（Windows 保持 `%APPDATA%` / `%LOCALAPPDATA%`；macOS 使用 `~/Library/Application Support` 与 `~/Library/Caches`；Linux 使用 XDG 目录），且自动兼容保留已有旧 `APPDATA` 数据目录。详见 [docs/INSTALLATION.zh-CN.md](docs/INSTALLATION.zh-CN.md)。

---

## 文档导航

| 快速上手 | 指南与参考 |
|---|---|
| [快速开始](docs/QUICK-START.zh-CN.md) · [用户指南](docs/USER-GUIDE.zh-CN.md) · [研究提示词](docs/PROMPTS.zh-CN.md) | [CLI 参考](docs/CLI-REFERENCE.zh-CN.md) · [架构设计](docs/ARCHITECTURE.zh-CN.md) · [权限控制](docs/PERMISSIONS.zh-CN.md) |
| [试用指南](docs/TRIAL-GUIDE.zh-CN.md) · [安装说明](docs/INSTALLATION.zh-CN.md) · [AI 部署](docs/AGENT-SETUP.zh-CN.md) | [接入指南](docs/AGENT-ONBOARDING.zh-CN.md) · [语义模型](docs/SEMANTIC-MODELS.zh-CN.md) · [隐私安全](docs/PRIVACY-AND-SECURITY.zh-CN.md) |
| [多 Agent 迁移](docs/MULTI-AGENT-AND-MIGRATION.zh-CN.md) · [常见问题](docs/FAQ.zh-CN.md) · [故障排查](docs/TROUBLESHOOTING.zh-CN.md) | [外部工具](docs/EXTERNAL-TOOLS.zh-CN.md) · [窗口截图](docs/WINDOW-CAPTURE.zh-CN.md) · [行情精简](docs/OPENBAR-BARS.zh-CN.md) · [结构化研究](docs/STRUCTURED-RESEARCH.zh-CN.md) · [路线图](docs/ROADMAP.zh-CN.md) · [变更记录](docs/CHANGELOG.zh-CN.md) · [参与贡献](CONTRIBUTING.md) · [安全说明](SECURITY.md) |

**许可证**：[GNU GPL v3.0 only（`GPL-3.0-only`）](LICENSE)。第三方说明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

[本版更新日志](CHANGELOG.zh-CN.md)
