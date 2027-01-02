<p align="center">
  <strong>English</strong> · <a href="FEATURE-OVERVIEW.zh-CN.md">简体中文</a>
</p>

# Feature Overview

A plain-language map of what Lindy Assistant can do, what works out of the box, and what is optional. No CLI memorization required — just talk to your AI agent naturally.

> Covers all built-in and optional capabilities as of `v0.14.0` (`schema v11`, zero new mandatory dependencies).

| Category | Status | What It Does | Try Saying | Details |
|---|---|---|---|---|
| **Long-Term Knowledge & Memory** | Built-in | Save verified principles, cases, exceptions, and manual corrections locally with source provenance. | *"Remember this correction: never over-expose highlights in harsh midday sun."* | [LEARNING_GUIDE](../LindyAssistant/LEARNING_GUIDE.md) |
| **Progressive Deep Study & Gaps** | Built-in | Follow multi-hop links, track honest stages, and pause/resume across sessions without fake mastery claims. | *"Continue studying this topic and check unread branches."* | [LEARNING_GUIDE](../LindyAssistant/LEARNING_GUIDE.md) |
| **Knowledge Links & Evolution** | Built-in | Link dialogue experience with notes, keep supersession chains, and flag stale rules on source edits. | *"When did I change my mind on this rule?"* | [ARCHITECTURE](ARCHITECTURE.md) |
| **Keyword, Semantic & Hybrid Recall** | Built-in + Optional BGE-M3 | Exact/FTS5 recall works out of the box; optional offline BGE-M3 adds semantic matching with fallback. | *"Recall similar past cases and compare key differences."* | [CLI-REFERENCE](CLI-REFERENCE.md) |
| **Full Page, Block & Virtual Concepts** | Built-in | Outline-first reading, pagination, collapsed hints, direct UUID reads, and unmaterialized concept backlinks. | *"Show the outline first, then read that referenced block."* | [CLI-REFERENCE](CLI-REFERENCE.md) |
| **Multi-Vault Isolation** | Built-in | Switch between independent vaults with aliases, instance ID checks, cache guards, and read-only mode. | *"Switch to my work vault in read-only mode."* | [PERMISSIONS](PERMISSIONS.md) |
| **Optional Local LLM Helper** | Optional (default off) | Default-OFF, loopback-only OpenAI-compatible helper for complex candidate filtering and classification. | *"Use local filtering for this complex research query."* | [CLI-REFERENCE](CLI-REFERENCE.md) |
| **External Tools & Window Vision** | Optional | Optional Tine CLI, Caelune, QuickKV, and background window screenshot capture (visual-first routing). | *"Read what is currently shown in my desktop chart window."* | [EXTERNAL-TOOLS](EXTERNAL-TOOLS.md) |
| **Structured Research & Evidence** | Optional | Opt-in quantitative catalog and sidecar evidence tracking kept cleanly separate from personal notes. | *"Check structured research status for this topic."* | [STRUCTURED-RESEARCH](STRUCTURED-RESEARCH.md) |
| **Local Control Panel & Memory Browser** | Built-in | Zero-server, zero-CDN, bilingual light/dark HTML snapshots for vaults, models, tools, tasks, calls, and read-only knowledge browsing (`memory` / `dashboard --with-memory`). | *"Open my memory browser and control panel."* | [CLI-REFERENCE](CLI-REFERENCE.md) |
| **Privacy, Scope & Safe Backups** | Built-in | Read-only originals, strict `exclude` protection, persistent scopes, WAL-safe ZIP backups, empty-dir restore. | *"Show my permission scope and backup status."* | [PRIVACY-AND-SECURITY](PRIVACY-AND-SECURITY.md) |
| **Cross-Agent Handoff** | Built-in | Carry saved findings, sources, and task checkpoints across Codex, Gemini/Antigravity, Claude Code, etc. | *"Continue where the previous AI agent left off."* | [AGENT-ONBOARDING](AGENT-ONBOARDING.md) |

## Four Independently Composable Retrieval Modes

| Mode | BGE-M3 | Local LLM | Behavior |
|---|---|---|---|
| **Basic** | Off / not installed | Off / not installed | Exact, keyword, FTS5, and relation queries work normally. |
| **Semantic only** | On | Off / not installed | Hybrid keyword + vector recall; unchanged if local LLM is absent. |
| **Local LLM only** | Off / not installed | On | Keyword recall + optional local filtering/classification. |
| **Dual model** | On | On | Keyword + BGE-M3 recall, optional local filtering with safe fallback. |

> Both optional models degrade independently. Failure in one never blocks the other or core knowledge access.
