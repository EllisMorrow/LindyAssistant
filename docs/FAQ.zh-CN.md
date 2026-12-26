[English](FAQ.md) · [简体中文](FAQ.zh-CN.md)

# 常见问题（FAQ）

**问：需要 API Key、账号或云服务吗？**  
不需要。核心完全本地运行，仅依赖 Python 3.10+ 标准库与内置 SQLite；宿主 AI 使用你已有的 Codex、Gemini、Claude Code 等即可。

**问：必须下载本地语义模型吗？**  
不是必需。基础模式使用 SQLite FTS5 + 稀疏线索，零 ML 依赖；`Xenova/bge-m3` INT8 ONNX（约 586 MB / 558 MiB + 约 150 MiB 隔离依赖）纯属可选，永不自动下载，闲置 30 分钟自动释放。

**问：为什么不能只复制单个 `SKILL.md`（或只用 `npx skills add`）？**  
`SKILL.md` 只是行为规范，真正的存储、权限、检索、修订与备份由 `run_lindy.py` 和 `lindy_assistant/` 提供。请使用 `scripts/install.py` 建立指向完整仓库的联接。

**问：用 GPL-3.0-only 会不会让我的私人笔记也被迫开源？**  
不会。GPL-3.0-only 仅约束分发本程序代码时的开源义务，你的个人笔记、图片、SQLite 知识库、配置与检查点始终私有并保存在仓库外。

**问：必须用 `pages/` 和 `journals/` 目录结构吗？**  
目前是。程序递归扫描 `pages/` 与 `journals/` 内的 `.md`（支持多层子目录、中文和空格文件名），不扫描散装根目录或其他目录名。Tine 不是必需软件。

**问：语义高分是不是说明两句话意思一致？**  
不是。嵌入模型会把相反的否定句也判成高度相似（`bge-m3` 实测约 `0.73`）。语义检索仅用于召回候选，必须核对原文否定词、条件、例外与人工纠正。

**问：能在 ChatGPT Instant 即时模式或普通网页聊天中运行吗？**  
完整运行需要具备本地 Python 执行能力的 AI 环境；能够安装插件或看到 Skill，不等于当前模式一定能执行本地程序（同一桌面客户端内不同模式的工具权限可能不同）。在 `2026-12-26` 的 Windows 桌面测试中（ChatGPT/Codex 统一客户端 `26.1218.6710.0`、个人 Plus），**Codex 模式**与已测的**本地非即时 ChatGPT 模式**可运行原生 Skill，而 **Instant 即时模式**未能通过原生 Skill、Skill 插件或本地 MCP 插件完成调用（并非所有非即时模型或未来版本均已测试）。建议使用已验证能执行本地 Skill 的模式；详见 `DECISIONS.md`（`D-026`）。

**问：支持 macOS 和 Linux 吗？**  
支持 Python 核心与标准系统目录（`v0.7.1+`）：Ubuntu Linux（`3.10` / `3.13`）与 macOS Apple Silicon（`3.12`）均已通过 GitHub Actions `56/56` 自动化回归 CI（原生 XDG / `~/Library/` 路径与符号链接安装脚本）。Windows 10/11 桌面端已完整实测；macOS / Linux 桌面客户端、Intel Mac 与 POSIX 端真实 `bge-m3` 模型仍未实测。
