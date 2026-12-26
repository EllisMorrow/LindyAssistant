<p align="center">
  <strong>English</strong> · <a href="README.zh-CN.md">简体中文</a>
</p>

<p align="center">
  <img src="docs/assets/expert-en.jpg" alt="Lindy Assistant: Give AI your experience and grow a personal specialist grounded in your notes" width="100%">
</p>

<div align="center">

# Lindy Assistant

**You’ve spent years building your expertise. Let your AI learn from it.**  
*Your knowledge stays local, reviewable, and portable across AI agents.*

[![Version](https://img.shields.io/badge/version-v0.7.0-2563eb)](https://github.com/EllisMorrow/LindyAssistant/releases)
[![License](https://img.shields.io/badge/license-GPL--3.0--only-ea580c)](LICENSE)
[![Core](https://img.shields.io/badge/core-Python%203.10%2B%20stdlib-0f766e)](docs/INSTALLATION.md)
[![Privacy](https://img.shields.io/badge/privacy-local--first-6d28d9)](docs/PRIVACY-AND-SECURITY.md)

[Official Website](https://ellismorrow.github.io/LindyAssistant/en/) · [Why It Matters](#why-your-notes-outgrow-a-chat-window) · [See It in Action](#see-it-in-action) · [Quick Start](#quick-start) · [Level 1–6 Roadmap](#long-term-capability-roadmap-level-16) · [How It Works](#how-it-works-and-what-it-is-not) · [Docs](#documentation) · [中文](README.zh-CN.md)

</div>

---

## Why Your Notes Outgrow a Chat Window

Imagine you’ve built **thousands or tens of thousands of personal notes** over years — and you want AI to truly understand one complex topic. The answers aren’t in a single file; they’re scattered across **hundreds of related notes, block references, aliases, tags, images, and past revisions**.

- **Without Lindy Assistant**: AI’s context window runs out fast. You spend hours hunting, filtering, copying files one by one — and every time a chat fills up or you switch AI tools, you repeat the background from scratch.
- **With Lindy Assistant**: You give your AI a **research goal**, **a few starter notes**, and an **allowed reading scope**. Local code handles deterministic discovery, alias resolution, deduplication, and incremental tracking — while your AI progressively reads, checks conditions and exceptions, saves evidence-backed findings, and picks up cleanly in the next window or agent.

> **Illustrative scale** *(fictional scenario)*: Start from 2–3 core notes and expand safely across hundreds of related records over multiple chats — without dumping your entire vault into context or building your own knowledge app.

---

## Goal-Driven Progressive Learning

| Local Python Core (deterministic) | Host AI Agent (reasoning) |
|---|---|
| Discovers links, aliases, tags, backlinks & stubs | Understands meaning, nuance & domain tradeoffs |
| Deduplicates shared block UUIDs & multi-alias requests | Compares conditions, exceptions & counterexamples |
| Tracks reading coverage (hash-only) & file changes | Raises new questions & synthesizes insights |
| Stores knowledge, revisions, evidence & checkpoints | Applies past lessons carefully to new problems |

<!-- Reserved slot: future EN illustration — Massive Notes & Finite Context -->

You reuse the AI client you already have (Codex, Gemini / Antigravity, Claude Code, or any CLI-capable agent) paired with a lightweight local Python runtime.

---

## See It in Action

**“Watering fixed the wilted leaves last time. Should I do it again?”**

<p align="center">
  <img src="docs/assets/case-en.jpg" alt="Case comic: same wilted-leaves symptom, last time dry soil vs this time wet soil — Lindy reminds you to check conditions before reusing past experience" width="90%">
</p>

*Fictional gardening scenario (`examples/demo_garden_en/`). Run the 10-second demo below to try permissions, saving a finding, and fresh-process recall.*

---

## Quick Start

### 1. Try it in 10 seconds (disposable sandbox, zero config)

```bash
git clone https://github.com/EllisMorrow/LindyAssistant.git
cd LindyAssistant
python3 scripts/demo.py --lang en
```

*(Windows: `python scripts/demo.py --lang en`.)* Runs a 9-step loop inside an auto-cleaned temp folder — zero personal files touched.

### 2. Install the Skill for your AI agent

```bash
# Windows PowerShell
.\install.ps1

# macOS / Linux (Python 3.10+)
python3 scripts/install.py --client auto
```

Or hand this URL to your local-capable AI agent:

> "Install and verify Lindy Assistant from `https://github.com/EllisMorrow/LindyAssistant`: read `docs/AGENT-SETUP.md` and `docs/INSTALLATION.md`, link the Skill with `scripts/install.py` (do not copy `SKILL.md` alone), and run `scripts/demo.py --lang en`. Do not touch my personal files."

> **Note on `npx skills add`**: Generic skill installers copy only `LindyAssistant/` without the companion `lindy_assistant/` Python package. Always clone/extract the full repo and run `scripts/install.py`.

### 3. Talk naturally

- *"Use Lindy Assistant to connect my notes folder, and allow only these 2 starter notes for now."*
- *"Study this topic step by step — keep conditions, exceptions, and open questions."*
- *"Remember this correction: never over-expose highlights in harsh midday sun."*
- *"Continue where the previous AI agent left off."*
- *"Do not save anything from this chat."* / *"Analyze independently without my history."*

---

## Continuous Growth & Cross-Agent Handoff

One long research project can span **hundreds of notes, many conversations, fresh chat windows, and different AI agents**:

1. **Today’s research becomes tomorrow’s reusable asset** — distilled findings, conditions, counterexamples, and manual corrections stay structured and traceable.
2. **Switch windows or agents without restarting** — `resume --mode daily --with-handoff` restores environment state, overview, active task checkpoint, and targeted recall in one read-only call *(saved artifacts carry over; raw chat logs do not auto-transfer)*.
3. **No platform lock-in** — pure Python stdlib + local SQLite (WAL) + derived Markdown. Back up and move between machines anytime.

<!-- Reserved slot: future EN illustration — Progressive Learning, Cross-Window Handoff & Local Ownership -->

---

## Common Focus of General Agent Memory Tools vs. Lindy Assistant

Different tools overlap in features and make smart tradeoffs for different jobs. Below compares **design focus** — not superiority:

| Dimension | General agent memory tools (typical focus) | Lindy Assistant (design focus) |
|---|---|---|
| **Core goal** | Remember chat facts & preferences across sessions | Cultivate a domain-focused personal specialist from years of notes |
| **Knowledge starting point** | Ongoing conversations & agent logs | User-owned Markdown vaults (read-only) + dialogue lessons |
| **What gets learned** | Snippets, preferences, task facts | Judgments, reasoning, conditions, exceptions, counterexamples & corrections |
| **Learning style** | Automatic session capture or chat distillation | Goal-driven, permission-scoped progressive study |
| **Source structure** | Flat memory store / single DB | Multi-format vaults (`Logseq`/`Tine`/`Obsidian`/`Markdown`) with unified admission |
| **Conditions & evidence** | Often concise summaries | First-class conditions/exceptions, multi-source block IDs & image SHA-256 |
| **Handoff & reuse** | Recalling prior facts | Task checkpoints, hash-only coverage cache & compact `evidence_pack` |
| **Long-term direction** | Better general agent recall | Specialist research, contradiction checks & human-led calibration (Levels 4–6) |

---

## Core Capabilities (`v0.7.0`) & Use Cases

Useful anywhere **context flips the right answer** — professional research, software outage postmortems, long-term project decisions, personal study, photography, baking, or gardening.

- **Unified file admission & multi-format vaults**: A single pure-stdlib `admission.py` governs `scan` (plus read-only `scan --preview --details`), `read`, `read-batch`, `discover`, `index-build`, and Tine fallback — supporting **Logseq (file-based)**, **Tine** (verified `logseq/.tine-trash`), **Obsidian (v1.9+ YAML & custom config dirs)**, generic **Markdown**, and **mixed** vaults *(rejects Logseq DB-only `db.sqlite`; skips `.git`, `.obsidian`, `.trash`, `.sync`, `.stfolder`, `.stversions`, `.vscode`, `.idea`, `.venv`, `__pycache__`, `node_modules`, `$RECYCLE.BIN`, `System Volume Information`, `logseq/bak`, `logseq/recycle`, `logseq/.recycle`, `logseq/version-files`, `logseq/.tine-trash`, and dot-dirs/dot-files below vault root; never auto-drops `archive/` or legitimate backup-themed notes)*. Suspect backup dirs, nested vaults, conflict copies, temp files, cloud placeholders, hardlinks, and binary-disguised `.md` files are cleanly surfaced for review.
- **Token-efficient batch prep & `evidence_pack`**: `read-batch` (`overview` / `focused` / `deep` / `incremental`, `--expand`, `--resolve-aliases`, `--goal`, `--force-full`, `--coverage-status`, `--max-chars`/`--cursor`, `--compact`) deduplicates shared blocks (preserving `usage_contexts`), emits a compact `evidence_pack` separating manual corrections, existing items, and stale items, warns on sensitive edits, reminds you to re-check image-text links when captions change, and uses a **hash-only** rebuildable coverage cache.
- **Active memory, recall-first retrieval & safety**: Layered L0–L3 recall, dialogue memory (`--dialogue-source`), optional offline `bge-m3` INT8 ONNX hybrid search *(explicit consent before download, auto-unloads after 30 min idle)*, optimistic-locked revisions (`--expected-rev`), non-destructive `retract`, SHA-256 image tracking, and WAL-safe ZIP backup/restore.

<details>
<summary><strong>Technical note: why we avoid false claims about Token savings & indexing</strong></summary>

- Benchmark comparisons in [CHANGELOG.md](docs/CHANGELOG.md) use a transparent character heuristic — **not** billed provider API tokens. Actual subscription/API savings depend on your host client, model tokenizer, and prompt caching.
- Full-vault relation indexing only maps structure (links, aliases, tags, block ranges); it does **not** read or summarize unauthorized note bodies, and returning text does **not** prove the host AI understood it.
- External PDFs, papers, and web pages can be read by optional external tools (e.g., MCP/CLI tools you connect), **not** by a built-in PDF/web engine inside Lindy Assistant; knowledge storage still requires a valid graph source page.

</details>

---

## Long-Term Capability Roadmap (Level 1–6)

> **Important distinction**: **Level 1–6** describes the *product capability roadmap* below — distinct from **L0/L1/L2/L3** *retrieval/knowledge layers* used during recall. **Levels 5–6 are long-term core goals**, not finished autonomous features.

| Level | Capability | In plain English | Current status |
|---|---|---|---|
| **Level 1** | **Preserve Knowledge** | Durably save knowledge, experience, corrections & provenance | ✅ Basic implemented *(ongoing validation)* |
| **Level 2** | **Retrieve Knowledge** | Find relevant items cheaply as your store grows | ✅ Basic implemented *(ongoing validation)* |
| **Level 3** | **Inherit & Connect** | Carry progress, context & structural links across chats and AIs | ✅ Basic implemented *(ongoing validation)* |
| **Level 4** | **Research & Apply** | Solve new problems using conditions, exceptions & raw evidence | 🟡 Foundation ready *(quality relies on host AI)* |
| **Level 5** | **Proactive Assistance** | Surface relevant experience, contradictions & blind spots timely | 🎯 Long-term core goal *(vision / Skill rules)* |
| **Level 6** | **Continuous Evolution** | Calibrate cognition via real outcomes, feedback & corrections | 🎯 Long-term core goal *(human-led, not autonomous)* |

**Future directions explored under Levels 5–6** *(roadmap only — not built in this release)*:
- Goal-driven knowledge linking & long-running open research question lists
- Proactively spotting contradictions between old and new notes
- Surfacing easily overlooked counterexamples from past cases
- Highlighting candidate patterns worth verifying based on real feedback
- Identifying blind spots and promising next research directions

<!-- Reserved slot: future EN illustration — Level 1–6 Capability Growth Roadmap -->

See [docs/ROADMAP.md](docs/ROADMAP.md) for full milestones and explicit non-goals.

---

## How It Works & What It Is Not

```mermaid
flowchart TD
    U["You · Research goal & scope"]
    A["Host AI Agent<br/>Codex · Gemini · Claude Code"]
    S["Lindy Assistant Skill<br/>Learning, recall & handoff rules"]
    P["Local Python Core (stdlib)<br/>Scopes · Relations · Prep · Evidence"]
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

**Be honest about boundaries**:
- **Skill + local Python runtime** — copying `SKILL.md` alone does not run.
- **Indexing ≠ full learning; parsing ≠ AI understanding; progressive ≠ background autonomy.**
- **Cross-window handoff ≠ infinite context or zero forgetting.**
- **Does not** bundle an LLM, train model weights, clone your personality, or guarantee 100% recall/accuracy.
- **Local storage ≠ offline cloud AI**: SQLite, vector embeddings, and indexing stay on your machine, but text sent to a cloud AI host follows that host’s privacy terms.
- **External tools stay external**: optional Tine/QuickKV/Caelune/MCP tools are not built-in features of Lindy Assistant, and PDF/web storage still requires a valid graph source page.
- Five strict scopes (`core`, `progressive`, `reference`, `catalog_only`, `exclude`) keep excluded files unread, unstored, never counted, and never echoed.

---

## Documentation

| Start here | Guides & reference |
|---|---|
| [Quick Start](docs/QUICK-START.md) · [User Guide](docs/USER-GUIDE.md) · [Trial Guide](docs/TRIAL-GUIDE.md) | [CLI Reference](docs/CLI-REFERENCE.md) · [Architecture](docs/ARCHITECTURE.md) · [Permissions](docs/PERMISSIONS.md) |
| [Installation](docs/INSTALLATION.md) · [Agent Setup](docs/AGENT-SETUP.md) · [Onboarding](docs/AGENT-ONBOARDING.md) | [Semantic Models](docs/SEMANTIC-MODELS.md) · [Privacy & Security](docs/PRIVACY-AND-SECURITY.md) · [Multi-Agent & Migration](docs/MULTI-AGENT-AND-MIGRATION.md) |
| [FAQ](docs/FAQ.md) · [Troubleshooting](docs/TROUBLESHOOTING.md) · [External Tools](docs/EXTERNAL-TOOLS.md) | [Roadmap](docs/ROADMAP.md) · [Changelog](docs/CHANGELOG.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) |

**License**: [GNU GPL v3.0 only (`GPL-3.0-only`)](LICENSE). See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
