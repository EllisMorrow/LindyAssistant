<p align="center">
  <a href="FEATURE-OVERVIEW.md">English</a> · <strong>简体中文</strong>
</p>

# 功能全景

用通俗语言一图了解林迪助手能做什么、哪些开箱即用、哪些属于可选增强。无需背诵 CLI 参数——直接用自然语言跟 AI 对话即可。

> 覆盖截至 `v0.14.0` 的全部内置与可选能力（保持 `schema v11` 与零新增强制依赖）。

| 功能分类 | 状态 | 一句话用途 | 自然语言示例 | 详情 |
|---|---|---|---|---|
| **长期知识与经验记忆** | 内置 | 本地保存原则、案例、例外与人工纠偏，保留完整原文出处。 | “记住这个纠正：大光比正午拍摄不要过度提亮高光。” | [LEARNING_GUIDE](../LindyAssistant/LEARNING_GUIDE.zh-CN.md) |
| **递进式深度学习与缺口检查** | 内置 | 沿多跳引用分批深读，如实记录阶段与断点，完成前检查遗漏。 | “继续深入学习这个主题，检查还有哪些分支没读完。” | [LEARNING_GUIDE](../LindyAssistant/LEARNING_GUIDE.zh-CN.md) |
| **知识关联与经验演进** | 内置 | 关联口述经验与笔记，保留替代链，来源变化时提醒待复核。 | “这条经验我是什么时候推翻的？对比旧观点和纠偏。” | [ARCHITECTURE](ARCHITECTURE.zh-CN.md) |
| **关键词、语义与混合检索** | 内置 + 可选语义 | 关键词/FTS5 开箱即用；可选离线 BGE-M3 增强跨表达召回，故障自动降级。 | “查一下类似案例，找出可能改变结论的关键差异。” | [CLI-REFERENCE](CLI-REFERENCE.zh-CN.md) |
| **完整页面、块引用与虚拟概念页** | 内置 | 大纲优先、分段精读、折叠与引用提示、按 UUID 读正文及无文件概念反链。 | “先看这页大纲，再直接读取指定引用块的原文。” | [CLI-REFERENCE](CLI-REFERENCE.zh-CN.md) |
| **多知识库隔离与切换** | 内置 | 通过别名、实例 ID 校验、缓存冲突拦截和只读会话安全隔离多个库。 | “以只读模式切换到工作知识库并核对实例 ID。” | [PERMISSIONS](PERMISSIONS.zh-CN.md) |
| **可选回环本地模型辅助** | 可选（默认关闭） | 默认关闭、仅限本机回环的 OpenAI 兼容辅助，用于复杂筛选与分类。 | “这次复杂检索启用本地模型筛选，不可用则自动退回。” | [CLI-REFERENCE](CLI-REFERENCE.zh-CN.md) |
| **外置工具与后台视觉读取** | 可选扩展 | 按需接入 Tine CLI、Caelune、QuickKV 及后台窗口视觉截图工具。 | “看一下我行情软件当前标签页的盘面。” | [EXTERNAL-TOOLS](EXTERNAL-TOOLS.zh-CN.md) |
| **结构化研究与证据追溯** | 可选扩展 | 可选接入量化数据与证据追踪，与个人主观经验库保持清晰边界。 | “先检查这个主题的结构化研究状态再汇总证据。” | [STRUCTURED-RESEARCH](STRUCTURED-RESEARCH.zh-CN.md) |
| **本地控制面板与只读记忆库浏览器** | 内置 | 零服务端、零外网、深浅色与中英切换的单文件快照：总览库/模型/工具/任务/调用，并支持分页浏览已授权知识（`memory` / `dashboard --with-memory`）。 | “打开我的记忆库和控制面板。” | [CLI-REFERENCE](CLI-REFERENCE.zh-CN.md) |
| **隐私分级、权限与安全备份** | 内置 | 原始笔记只读、`exclude` 绝对保护、WAL 安全备份、仅空目录恢复校验。 | “查看当前权限边界和最近一次备份状态。” | [PRIVACY-AND-SECURITY](PRIVACY-AND-SECURITY.zh-CN.md) |
| **跨 Agent 接续与可迁移性** | 内置 | 在 Codex、Gemini/Antigravity、Claude Code 等客户端间接续已保存成果与断点。 | “接续上一个 AI 的研究进度。” | [AGENT-ONBOARDING](AGENT-ONBOARDING.zh-CN.md) |

## 四种可独立启用的检索组合

| 模式 | BGE-M3 | 本地语言模型 | 实际行为 |
|---|---|---|---|
| **基础模式** | 关闭/未装 | 关闭/未装 | 精确、关键词、FTS5 与关系查询全部正常可用。 |
| **仅语义增强** | 开启 | 关闭/未装 | 混合关键词 + 向量召回，无本地 LLM 完全不受影响。 |
| **仅本地 LLM** | 关闭/未装 | 开启 | 关键词召回 + 可选本地筛选/分类辅助。 |
| **双模型增强** | 开启 | 开启 | 关键词 + BGE-M3 召回 + 可选本地筛选，任一故障自动降级。 |

> 两个可选模型彼此独立，任一故障均不会阻塞另一个模型或核心知识读取。
