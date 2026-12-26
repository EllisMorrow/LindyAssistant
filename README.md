<p align="center">
  <strong>English</strong> · <a href="README.zh-CN.md">简体中文</a>
</p>

<p align="center">
  <img src="docs/assets/hero-en.jpg" alt="Lindy Assistant workflow: record ideas, organize locally in Lindy Assistant, share across different AI agents, and solve new problems with past experience" width="100%">
</p>

<div align="center">

# Lindy Assistant

**Switch AI agents. Keep your knowledge.**  
*Local-first personal knowledge and long-term memory for AI agents.*

Your knowledge should outlive any single chat window, model, or AI client.

[![Version](https://img.shields.io/badge/version-v0.5.0-2563eb)](https://github.com/EllisMorrow/LindyAssistant/releases)
[![License](https://img.shields.io/badge/license-GPL--3.0--only-ea580c)](LICENSE)
[![Core](https://img.shields.io/badge/core-Python%203.10%2B%20stdlib-0f766e)](docs/INSTALLATION.md)
[![Privacy](https://img.shields.io/badge/privacy-local--first-6d28d9)](docs/PRIVACY-AND-SECURITY.md)

[Quick Start](#quick-start) · [Demo](#see-it-in-action) · [How It Works](#how-it-works) · [Semantic Search](#optional-offline-semantic-search) · [Docs](#documentation) · [中文](README.zh-CN.md)

</div>

---

## Why Lindy Assistant?

You spend hours teaching **AI A** your domain notes, edge cases, and hard-earned corrections.  
Tomorrow you open **AI B** — or a fresh chat window — and everything starts from zero.

**Lindy Assistant** gives different AI agents a **shared, local, permission-controlled memory** that stays on your own machine:

- **One shared store across agents** — Codex, Gemini CLI / Antigravity, Claude Code, and any CLI-capable agent share the same SQLite knowledge store, revisions, manual corrections, and task checkpoints.
- **Zero-dependency core** — Pure **Python 3.10+ standard library** + built-in SQLite (WAL). No cloud account, no telemetry, no API fees, no background daemon.
- **Built-in restraint & evidence discipline** — Separates formal principles, manual corrections, candidate insights, and AI inferences. Keeps conditions, exceptions, sources, and image hashes instead of flattening notes into vague summaries.
- **Recall-first hybrid retrieval** — Fast SQLite FTS5 + sparse cues out of the box, plus an **optional offline `Xenova/bge-m3` INT8 ONNX** semantic layer (never auto-downloaded, auto-syncs incrementally before search, releases memory after 30 min idle).

> **What it is not**: Lindy Assistant does not bundle an LLM, vision model, or hosted cloud service. It is a **canonical AI Skill + lightweight local Python companion** (copying `SKILL.md` alone is not enough — both parts work together).

---

## See It in Action

<p align="center">
  <img src="docs/assets/demo-en.gif" alt="Synthetic scenario demo: Agent A saves a gardening watering rule with an indoor-rainy exception; Agent B in a fresh window recalls it and applies the decisive difference check" width="88%">
</p>

*Synthetic demo scenario using fictional gardening notes (`examples/demo_garden_en/`). No personal data used.*

---

## Quick Start

### 1. Try it in 10 seconds (zero config, zero risk)

```bash
git clone https://github.com/EllisMorrow/LindyAssistant.git
cd LindyAssistant
python3 scripts/demo.py --lang en
```

*(On Windows, use `python scripts/demo.py --lang en`.)*  
Runs a full 9-step workflow inside a disposable temp directory (doctor → register → scope rules → scan → read allowed → block excluded → save candidate → fresh-process recall → checkpoint handoff), then cleans up automatically.

### 2. Install the Skill for your AI agent

```bash
# Windows PowerShell
.\install.ps1

# macOS / Linux (or any platform with Python 3.10+)
python3 scripts/install.py --client auto
```

Or simply hand this repository URL to any local-capable AI agent:

> "Install and verify Lindy Assistant from `https://github.com/EllisMorrow/LindyAssistant`: read `docs/AGENT-SETUP.md` and `docs/INSTALLATION.md`, link the Skill with `scripts/install.py` (do not copy `SKILL.md` alone), and run `scripts/demo.py --lang en`. Do not touch my personal files."

> **Note on `npx skills add`**: The `vercel-labs/skills` CLI copies only the skill folder, which does not include the companion `lindy_assistant/` Python package. Use `scripts/install.py` (or clone the full repo) so the launcher resolves both parts via a single Junction/symlink.

### 3. Use natural language — no commands to memorize

Open Codex, Gemini / Antigravity, or Claude Code and speak naturally (English or Chinese):

- *"Use Lindy Assistant to connect my notes folder and only allow these 2 pages for now."*
- *"Recall what we learned about watering indoor plants in rainy weather — watch out for exceptions."*
- *"Save this correction: never retry HTTP 422 validation errors."*
- *"Pick up where the previous agent left off."*
- *"Do not save anything from this chat."* / *"Analyze this independently without my history."*

---

## Core Capabilities

| Capability | What it does |
|---|---|
| **Progressive Graph Learning** | Starts from 1–3 core pages (`pages/` + `journals/`), discovers links on demand, and never widens permissions silently. |
| **Active Long-Term Memory** | Saves high-value preferences, decisions, failures, and corrections directly from dialogue (`--dialogue-source`) without background chat logging. |
| **Cross-Agent Handoff** | Read-only `resume --mode daily` with 16-char `state_token` + optimistic-locked task checkpoints lets a new window catch up in one call. |
| **Recall-First Retrieval** | Priority order: **never miss critical conditions/corrections > recall > precision/ranking > token cost > latency**. Supports EN, ZH, and mixed cross-lingual queries. |
| **Evidence & Revisions** | Multi-source evidence bindings, SHA-256 image tracking, optimistic locking (`--expected-rev`), non-destructive `retract`, and 4 deterministic 1-hop structural links. |
| **Safe Backup & Migration** | WAL-safe ZIP export with SHA-256 manifest, empty-dir-only restore, and Bottom-k MinHash graph identity verification on relocate. |

---

## How It Works

```mermaid
flowchart TD
    U["You · Natural language"]
    A["AI Agent<br/>Codex · Gemini · Claude Code"]
    S["Lindy Assistant Skill<br/>Workflow, memory & recall rules"]
    P["Local Python Core<br/>Scopes · Search · Evidence · Checkpoints"]
    K[("Local Store<br/>SQLite WAL + derived Markdown")]
    N["Your Notes & Images<br/>(strictly read-only)"]
    V["Optional Offline BGE-M3<br/>(out-of-repo, 30m idle release)"]

    U --> A
    A --> S
    S --> P
    P <--> K
    P -->|authorized only| N
    P -.->|optional RRF hybrid| V
    K -.->|shared across agents| A
    A --> U
```

**Design boundary**: Original notes are strictly read-only. Five page scopes (`core`, `progressive`, `reference`, `catalog_only`, `exclude`) keep excluded files unread, unstored, and never echoed.

---

## Use Cases (Domain-Agnostic)

- **Software Engineering**: Remember outage postmortems, retry/backoff exceptions, and architecture tradeoffs across coding agents.
- **Research & Writing**: Build a living map of papers, quotes, contradictions, and evolving hypotheses across sessions.
- **Everyday Craft & Ops**: Gardening, baking, hardware maintenance, checklists — any domain where *context flips the right answer*.

| Approach | Local & private | Cross-agent handoff | Conditions & exceptions | Zero-dep core |
|---|:---:|:---:|:---:|:---:|
| Ordinary chat memory | Varies | No | Often flattened | — |
| Raw keyword/grep search | Yes | No | Misses paraphrasing | Yes |
| Heavy cloud RAG platform | No | Limited | Usually chunk-only | No |
| **Lindy Assistant** | **Yes** | **Yes** | **First-class fields** | **Yes** |

---

## Optional Offline Semantic Search

The core runs with **zero ML dependencies**. When you want stronger paraphrased, colloquial, or cross-lingual recall, you can optionally install **`Xenova/bge-m3` INT8 ONNX** (~586 MB / 558 MiB + ~150 MiB isolated `.venv` deps) outside the repository:

- **Never auto-downloaded** — asks at most once per session (7-day cooldown; decline permanently anytime) and never blocks your task.
- **Zero-maintenance index** — derived vectors live in `<cache_root>/semantic_vectors_<graph_id>.sqlite` and auto-sync incrementally before semantic search (<2 ms no-op when fresh).
- **Verified download sources** — Official Hugging Face (`huggingface`), plus `modelscope` (5/5 exact bytes + full 64-char SHA-256 verified) and `hf-mirror` (5/5 HTTP 206 + exact byte size verified; mainland China latency not directly tested). See [docs/SEMANTIC-MODELS.md](docs/SEMANTIC-MODELS.md).
- **Polite resource use** — stateless `AF_PIPE`/`AF_UNIX` worker with stdin authkey, zero network ports, no OS service, auto-unloads after **30 min idle** (configurable; `0` = immediate release).
- **Honest caveat** — dense embeddings score negated opposites highly (~0.73 for `bge-m3`). Semantic hits only surface candidates; always verify exact negations, conditions, exceptions, and manual corrections.

---

## Privacy, Clients & Platforms

- **Data ownership**: All notes, databases, checkpoints, configs, and models stay **strictly outside this repo**. Using Lindy Assistant never publishes or GPL-licenses your personal data.
- **Cloud host note**: Local storage does not prevent a cloud AI client from seeing text you choose to send it; check your client's privacy policy.
- **Clients**: Verified with **Codex** and **Gemini / Antigravity** (Windows junctions); installer supports **Claude Code** (`~/.claude/skills`) and generic CLI-only agents. Built against the [Agent Skills](https://agentskills.io/specification) spec (`SKILL.md` frontmatter).
- **Platforms**: **Windows 10/11** thoroughly tested. **macOS** (Intel / Apple Silicon) and **Linux** use portable stdlib paths and symlinks (full desktop client automation unverified on this host).

---

## Documentation

| Audience | Links |
|---|---|
| **Start here** | [Quick Start](docs/QUICK-START.md) · [Installation](docs/INSTALLATION.md) · [User Guide](docs/USER-GUIDE.md) · [FAQ](docs/FAQ.md) · [Trial Guide](docs/TRIAL-GUIDE.md) |
| **AI Agents** | [Agent Setup](docs/AGENT-SETUP.md) · [Agent Onboarding](docs/AGENT-ONBOARDING.md) · [SKILL.md](LindyAssistant/SKILL.md) · [Learning Guide](LindyAssistant/LEARNING_GUIDE.md) |
| **Reference** | [CLI Reference (47 commands)](docs/CLI-REFERENCE.md) · [Architecture](docs/ARCHITECTURE.md) · [Permissions](docs/PERMISSIONS.md) · [Semantic Models](docs/SEMANTIC-MODELS.md) · [Privacy & Security](docs/PRIVACY-AND-SECURITY.md) |
| **Ops & Extending** | [Multi-Agent & Migration](docs/MULTI-AGENT-AND-MIGRATION.md) · [External Tools](docs/EXTERNAL-TOOLS.md) · [Extending Tools](docs/EXTENDING-TOOLS.md) · [Troubleshooting](docs/TROUBLESHOOTING.md) |
| **Project & i18n** | [Roadmap](docs/ROADMAP.md) · [Changelog](docs/CHANGELOG.md) · [Glossary & i18n](docs/GLOSSARY-AND-I18N.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Third-Party Notices](THIRD_PARTY_NOTICES.md) |

---

## License

Lindy Assistant is released under **`GNU General Public License v3.0 only` (`SPDX-License-Identifier: GPL-3.0-only`)** — see [LICENSE](LICENSE). Optional models, ML packages, and external tools remain under their respective upstream licenses ([THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)). Your personal notes and knowledge databases remain solely yours.

<details>
<summary>Archived artwork</summary>
<p align="center"><img src="docs/assets/banner.jpg" alt="Earlier Lindy Assistant banner illustration" width="85%"></p>
</details>
