<p align="center">
  <strong>English</strong> · <a href="README.zh-CN.md">简体中文</a>
</p>

<p align="center">
  <img src="docs/assets/expert-en.jpg" alt="Lindy Assistant: Give AI your experience and get a second opinion by learning from notes, comparing cases, and switching agents" width="100%">
</p>

<div align="center">

# Lindy Assistant

**Give AI your experience. Grow a personal specialist grounded in your notes.**  
*Your knowledge stays local, reviewable, and portable across AI agents.*

[![Version](https://img.shields.io/badge/version-v0.6.0-2563eb)](https://github.com/EllisMorrow/LindyAssistant/releases)
[![License](https://img.shields.io/badge/license-GPL--3.0--only-ea580c)](LICENSE)
[![Core](https://img.shields.io/badge/core-Python%203.10%2B%20stdlib-0f766e)](docs/INSTALLATION.md)
[![Privacy](https://img.shields.io/badge/privacy-local--first-6d28d9)](docs/PRIVACY-AND-SECURITY.md)

[See It in Action](#see-it-in-action) · [Quick Start](#quick-start) · [Use Cases](#use-cases) · [How It Works](#how-it-works) · [Semantic Search](#optional-offline-semantic-search) · [Docs](#documentation) · [中文](README.zh-CN.md)

</div>

---

You’ve written hundreds of notes, postmortems, and hard-earned lessons. When a familiar problem comes up, the question that matters most is:  
**“What made my approach work last time — what changed — and did I later revise my advice?”**

**Lindy Assistant** helps your AI agent learn from the Markdown notes, cases, and corrections you choose — gradually becoming a **domain-focused personal specialist** that researches, compares, and reasons alongside you. When a new problem arrives, it traces ideas back to their sources, compares conditions, and surfaces exceptions or contradictions that challenge your first instinct. **You make the call.**

> **What it is — and isn’t**: Lindy Assistant is an **AI Skill paired with a lightweight local Python runtime** (copying `SKILL.md` alone does not run). It builds a structured, reviewable knowledge base from your own notes and experience — it does **not** bundle an LLM, train foundation models, clone your personality, guarantee zero forgetting, or guarantee expert-level accuracy.

---

## See It in Action

**“Watering fixed the wilted leaves last time. Should I do it again?”**

<p align="center">
  <img src="docs/assets/case-en.jpg" alt="Case comic: same wilted-leaves symptom, last time dry soil vs this time wet soil — Lindy reminds you to check what changed before reusing past experience" width="90%">
</p>

*Illustrative fictional scenario (`examples/demo_garden_en/`). The runnable demo below walks through permissions, saving a finding, and recalling it in a brand-new process.*

---

## Put Years of Notes to Work

1. **Teach it what you look for.** Start with 1–3 core notes that reflect your thinking, then expand batch by batch. Ask your agent to separate observations, hypotheses, formal principles, and manual corrections — with explicit conditions and exceptions.
2. **Compare cases & surface counterexamples.** Don’t just fetch a summary. Ask: *“Retries fixed this once — why did we later rule them out for some requests? Show me both records and what’s still missing.”*
3. **Accumulate a durable knowledge base.** Over time, your notes, dialogue lessons, revisions, and source evidence form a living personal asset — always auditable, non-destructively retractable, and protected by optimistic locking.
4. **Switch agents without starting over.** Codex, Gemini / Antigravity, Claude Code, and any CLI-capable agent connect to the same local store to inherit saved findings, corrections, and task checkpoints *(saved artifacts carry over; raw chat logs do not auto-transfer)*.
5. **Stay local, portable & platform-independent.** Pure **Python 3.10+ stdlib** + SQLite (WAL). Zero cloud account, zero telemetry, zero vendor lock-in. Back up and move it between machines anytime.

---

## How It Differs from Ordinary AI Memory

| Approach | Learns your judgment & exceptions | Traces source & revisions | Local & portable | Cross-agent handoff | Zero-dep core |
|---|:---:|:---:|:---:|:---:|:---:|
| Ordinary chat memory | Rarely (flattened summaries) | Limited | Varies | No | — |
| Raw keyword / grep search | No | File lines only | Yes | No | Yes |
| Heavy cloud RAG platform | Usually chunk-only | Partial | No | Limited | No |
| **Lindy Assistant** | **First-class conditions, exceptions & corrections** | **Multi-source, block IDs & image SHA-256** | **Yes (SQLite + MD)** | **Yes (shared store)** | **Yes (stdlib)** |

---

## Quick Start

### 1. Try it in 10 seconds (zero config, disposable sandbox)

```bash
git clone https://github.com/EllisMorrow/LindyAssistant.git
cd LindyAssistant
python3 scripts/demo.py --lang en
```

*(On Windows, use `python scripts/demo.py --lang en`.)*  
Runs a full 9-step pipeline inside an auto-cleaned temp folder (`doctor` → register → scope rules → scan → read allowed → block excluded → save candidate → fresh-process recall → checkpoint handoff).

### 2. Install the Skill for your AI agent

```bash
# Windows PowerShell
.\install.ps1

# macOS / Linux (Python 3.10+)
python3 scripts/install.py --client auto
```

Or hand this repo URL to any local-capable AI agent:

> "Install and verify Lindy Assistant from `https://github.com/EllisMorrow/LindyAssistant`: read `docs/AGENT-SETUP.md` and `docs/INSTALLATION.md`, link the Skill with `scripts/install.py` (do not copy `SKILL.md` alone), and run `scripts/demo.py --lang en`. Do not touch my personal files."

> **Note on `npx skills add`**: Generic skill installers copy only the `LindyAssistant/` folder without the companion `lindy_assistant/` Python package. Clone/extract the full repo and run `scripts/install.py` so the launcher resolves both parts through a single junction/symlink.

### 3. Talk naturally — no commands to memorize

- *"Use Lindy Assistant to connect my notes folder and allow only these 2 pages for now."*
- *"Compare what we learned about retrying HTTP 422 vs 503 — show both records and exceptions."*
- *"Remember this correction: never over-expose highlights when shooting harsh midday scenes."*
- *"Continue where the previous AI agent left off."*
- *"Do not save anything from this chat."* / *"Analyze this independently without my history."*

---

## Use Cases

Lindy Assistant is **domain-agnostic** — useful anywhere *context flips the right answer*:

- **Professional Research & Analysis** — Track evolving hypotheses, contradicting papers, quotes, and revised judgments across months of study.
- **Software Engineering** — Carry outage postmortems, retry/backoff exceptions, and architecture tradeoffs across coding agents.
- **Personal Learning & Review** — Build a structured knowledge map from reading notes, distinguishing verified takeaways from tentative ideas.
- **Long-Term Project Management** — Keep decisions, constraints, open questions, and task checkpoints aligned across tools and sessions.
- **Craft, Photography & Everyday Ops** — Lighting setups, sourdough fermentation, equipment checklists, gardening — any real-world practice where conditions matter.

---

## Current Capabilities (`v0.6.0`)

*Core mechanisms below are implemented and covered by isolated synthetic tests; long-term real-chat and cross-client blind validation (Levels 4–6) is ongoing — see [Roadmap](docs/ROADMAP.md).*

| Capability | What works today |
|---|---|
| **Token-Efficient Research Prep & Handoff** | Enhanced `read-batch` (`--mode overview\|focused\|deep\|incremental`, `--expand`, `--resolve-aliases`, `--max-chars`/`--cursor`, `--compact`) deduplicates shared block UUIDs and alias duplicates, reuses live `image_status`, summarizes existing knowledge, and skips unchanged pages via a **hash-only** rebuildable coverage cache (zero raw note text cached; focused block diffs on local edits with safe full fallback on major edits). Single-call `resume --mode daily --with-handoff` bundles env + resume + active task + optional recall; trimmed `SKILL.md` cuts always-loaded prompt overhead by ~31%. |
| **Multi-Format Vaults & Relation Index** | Pure-stdlib parsing for **Logseq (file-based)**, **Tine**, **Obsidian (v1.9+ YAML)**, generic **Markdown**, and **mixed** vaults *(explicitly rejects Logseq DB-only `db.sqlite` and skips internal `logseq/bak`, `logseq/recycle`, `logseq/version-files` snapshots to eliminate false alias/block collisions)*. Opt-in `index-auth` decouples local alias/tag/backlink indexing from AI body reading — all new grants default **off**, `exclude` always wins, explicit `catalog_only` stays locked. Proactive `relation_hints` in `read` flag empty/stub pages and alias owners; fast `os.scandir` no-change scans run in ~0.3–0.36s on 13,000+ pages (zero LLM/semantic model). |
| **Progressive Graph Learning** | Starts from 1–3 core pages (`pages/` + `journals/`), discovers links on demand, and never widens body permissions silently. |
| **Active Long-Term Memory** | Saves durable preferences, decisions, failures, and corrections directly from dialogue (`--dialogue-source`) without background chat logging. |
| **Recall-First Retrieval & Handoff** | Layered L0–L3 recall (priority: **avoiding missed critical conditions/corrections > recall > precision > token cost > latency**), read-only `resume --mode daily` with 16-char `state_token`, and optimistic-locked task checkpoints. |
| **Evidence, Revisions & Safety** | Multi-source evidence bindings, SHA-256 image tracking, `--expected-rev` optimistic locking, non-destructive `retract`, and 4 deterministic 1-hop structural links. |
| **Portable Backup & Migration** | WAL-safe ZIP export with SHA-256 manifest, empty-dir-only restore, and Bottom-k MinHash graph identity verification on relocate. |

---

## How It Works

```mermaid
flowchart TD
    U["You · Natural language"]
    A["AI Agent<br/>Codex · Gemini · Claude Code"]
    S["Lindy Assistant Skill<br/>Learning, recall & handoff rules"]
    P["Local Python Core<br/>Scopes · Relation Index · Retrieval · Evidence"]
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

Original notes stay **strictly read-only**. Five scopes (`core`, `progressive`, `reference`, `catalog_only`, `exclude`) keep excluded files unread, unstored, never counted, and never echoed.

---

## Optional Offline Semantic Search

The core runs with **zero ML dependencies**. For stronger paraphrased, colloquial, or cross-lingual recall, you can optionally install **`Xenova/bge-m3` INT8 ONNX** (~586 MB / 558 MiB + ~150 MiB isolated `.venv` deps) outside the repository:

- **Never auto-downloaded** — asks at most once per session (7-day cooldown; decline permanently anytime) and never blocks your work.
- **Zero-maintenance index** — derived vectors in `<cache_root>/semantic_vectors_<graph_id>.sqlite` auto-sync incrementally before search (<2 ms no-op when fresh).
- **Verified download sources** — Official Hugging Face (`huggingface`), plus `modelscope` (5/5 exact bytes + full 64-char SHA-256 match) and `hf-mirror` (5/5 HTTP 206 + exact byte match; mainland China latency not directly tested). See [docs/SEMANTIC-MODELS.md](docs/SEMANTIC-MODELS.md).
- **Polite resource use** — stateless `AF_PIPE`/`AF_UNIX` worker (stdin authkey), zero network ports, no OS service, auto-unloads after **30 min idle** (configurable; `0` = immediate release).
- **Honest caveat** — dense embeddings score negated opposites highly (~0.73 for `bge-m3`). Semantic hits only surface candidates; always check exact negations, conditions, exceptions, and manual corrections.

---

## Privacy, Clients & Platforms

- **Local storage ≠ offline AI inference**: Notes, SQLite databases, checkpoints, configs, relation indexes, and optional model weights and derived vector indexes stay strictly **outside this repo** and remain solely yours. However, if you use a **cloud AI agent**, any excerpts you authorize it to read may be sent to that provider under its privacy policy.
- **Clients**: Verified on **Windows 10/11** with **Codex** and **Gemini / Antigravity** (directory junctions); installer supports **Claude Code** (`~/.claude/skills`) and CLI-only agents. Built to the [Agent Skills](https://agentskills.io/specification) spec.
- **Platforms**: **Windows 10/11** verified. **macOS** and **Linux** use portable stdlib paths and symlinks (full desktop client automation unverified on this host).

---

## Documentation

| Audience | Links |
|---|---|
| **Start here** | [Quick Start](docs/QUICK-START.md) · [Installation](docs/INSTALLATION.md) · [User Guide](docs/USER-GUIDE.md) · [FAQ](docs/FAQ.md) · [Trial Guide](docs/TRIAL-GUIDE.md) |
| **AI Agents** | [Agent Setup](docs/AGENT-SETUP.md) · [Agent Onboarding](docs/AGENT-ONBOARDING.md) · [SKILL.md](LindyAssistant/SKILL.md) · [Learning Guide](LindyAssistant/LEARNING_GUIDE.md) |
| **Reference** | [CLI Reference (48 commands)](docs/CLI-REFERENCE.md) · [Architecture](docs/ARCHITECTURE.md) · [Permissions](docs/PERMISSIONS.md) · [Semantic Models](docs/SEMANTIC-MODELS.md) · [Privacy & Security](docs/PRIVACY-AND-SECURITY.md) |
| **Ops & Extending** | [Multi-Agent & Migration](docs/MULTI-AGENT-AND-MIGRATION.md) · [External Tools](docs/EXTERNAL-TOOLS.md) · [Extending Tools](docs/EXTENDING-TOOLS.md) · [Troubleshooting](docs/TROUBLESHOOTING.md) |
| **Project & i18n** | [Roadmap](docs/ROADMAP.md) · [Changelog](docs/CHANGELOG.md) · [Glossary & i18n](docs/GLOSSARY-AND-I18N.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Third-Party Notices](THIRD_PARTY_NOTICES.md) |

---

## License

Lindy Assistant is released under **`GNU General Public License v3.0 only` (`SPDX-License-Identifier: GPL-3.0-only`)** — see [LICENSE](LICENSE). Optional models, ML packages, and external tools remain under their respective upstream licenses ([THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)). Your personal notes and knowledge databases remain solely yours.

<details>
<summary>Archived artwork</summary>
<p align="center"><img src="docs/assets/banner.jpg" alt="Earlier Lindy Assistant banner illustration" width="85%"></p>
</details>
