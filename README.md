<p align="center">
  <strong>English</strong> · <a href="README.zh-CN.md">简体中文</a>
</p>

<p align="center">
  <img src="docs/assets/expert-en.jpg" alt="Lindy Assistant: Give AI your experience and grow a personal specialist grounded in your notes" width="100%">
</p>

<div align="center">

# Lindy Assistant

**You’ve spent years building your expertise. Now let AI learn from you.**  
Start with a question and a few notes. Lindy follows aliases, tags and references to prepare approved material in batches. Your AI can compare cases, check the originals and save findings with sources for the next session.

> Try asking: *“When did I change my mind? Separate the reasons I wrote down at the time from explanations I added later.”*

[![Version](https://img.shields.io/badge/version-v0.14.0-2563eb)](https://github.com/EllisMorrow/LindyAssistant/releases/tag/v0.14.0)
[![CI](https://github.com/EllisMorrow/LindyAssistant/actions/workflows/ci.yml/badge.svg)](https://github.com/EllisMorrow/LindyAssistant/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-GPL--3.0--only-ea580c)](LICENSE)
[![Core](https://img.shields.io/badge/core-Python%203.10%2B%20stdlib-0f766e)](docs/INSTALLATION.md)

[Official Website](https://ellismorrow.github.io/LindyAssistant/en/) · [Feature Overview](docs/FEATURE-OVERVIEW.md) · [Quick Start](#quick-start) · [See It in Action](#see-it-in-action) · [Research Prompts](docs/PROMPTS.md) · [Level 1–6 Roadmap](#long-term-capability-roadmap-level-16) · [Docs](#documentation) · [中文](README.zh-CN.md)

*Requires Python 3.10+. Run the demo on its own. For research, use an AI client that can run local commands. Findings stay on your device; a cloud model may process excerpts you share. A new chat picks up saved work, not the entire conversation.*

</div>

---

## Quick Start

### 1. Try the free demo (disposable sandbox, zero personal notes)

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

> "Install and verify Lindy Assistant from `https://github.com/EllisMorrow/LindyAssistant`: read `docs/AGENT-SETUP.md` and `docs/INSTALLATION.md`, clone the full repository (do not copy `SKILL.md` alone), link the Skill with `scripts/install.py`, and run `scripts/demo.py --lang en` inside its temporary sandbox. Do not scan my personal notes, download any semantic model, or widen permissions without my explicit approval."

> **Note on `npx skills add`**: Generic skill installers copy only `LindyAssistant/` without the companion `lindy_assistant/` Python package. Always clone/extract the full repo and run `scripts/install.py`.

### 3. Talk naturally

- *"Use Lindy Assistant to connect my notes folder, and allow only these 2 starter notes for now."*
- *"Compare this case with past notes — name one difference that could change the conclusion and cite the original passage."*
- *"Remember this correction: never over-expose highlights in harsh midday sun."*
- *"Continue where the previous AI agent left off."*
- *"Do not save anything from this chat."* / *"Analyze independently without my history."*

More copy-ready examples: [docs/PROMPTS.md](docs/PROMPTS.md).

---

<a id="why-your-notes-outgrow-a-chat-window"></a>

## Why Your Notes Outgrow a Chat Window

<p align="center">
  <img src="docs/assets/research.webp" alt="A researcher moves from piles of notes to three relevant cards with AI" width="88%">
</p>
<p align="center"><em>AI-generated concept illustration, not a product screenshot. Original notes stay read-only on your device.</em></p>

Imagine you’ve built **thousands or tens of thousands of personal notes** over years — and you want AI to truly understand one complex topic. The answers aren’t in a single file; they’re scattered across **hundreds of related notes, block references, aliases, tags, images, and past revisions**.

- **Without Lindy Assistant**: AI’s context window runs out fast. You spend hours hunting, filtering, copying files one by one — and every time a chat fills up or you switch AI tools, you repeat the background from scratch.
- **With Lindy Assistant**: You give your AI a **research goal**, **a few starter notes**, and an **allowed reading scope**. Local code handles deterministic discovery, alias resolution, deduplication, and incremental tracking — while your AI progressively reads, checks conditions and exceptions, saves evidence-backed findings, and picks up cleanly in the next window or agent.

---

## Goal-Driven Progressive Learning

| Local Python Core (deterministic) | Host AI Agent (reasoning) |
|---|---|
| Discovers links, aliases, tags, backlinks & stubs | Understands meaning, nuance & domain tradeoffs |
| Deduplicates shared block UUIDs & multi-alias requests | Compares conditions, exceptions & counterexamples |
| Tracks reading coverage (hash-only) & file changes | Raises new questions & synthesizes insights |
| Stores knowledge, revisions, evidence & checkpoints | Applies past lessons carefully to new problems |

You reuse the AI client you already have (Codex, Gemini / Antigravity, Claude Code, or any CLI-capable agent) paired with a lightweight local Python runtime.

---

<a id="see-it-in-action"></a>

## See It in Action

**“Watering fixed the wilted leaves last time. Should I do it again?”**

<p align="center">
  <img src="docs/assets/evidence.webp" alt="A robot and a researcher compare wilted plants in dry and wet soil" width="82%">
</p>
<p align="center"><em>AI-generated concept illustration, not a product screenshot. Try the full interactive walkthrough on the <a href="https://ellismorrow.github.io/LindyAssistant/en/#demo">official website</a>.</em></p>

<details>
<summary><strong>View the 3-panel gardening comic illustration</strong></summary>
<p align="center">
  <img src="docs/assets/case-en.jpg" alt="Case comic: same wilted-leaves symptom, last time dry soil vs this time wet soil — Lindy reminds you to check conditions before reusing past experience" width="90%">
</p>
</details>

*Fictional gardening scenario (`examples/demo_garden_en/`). Run `python3 scripts/demo.py --lang en` above to try permissions, saving a finding, and fresh-process recall.*

---

## Continuous Growth & Cross-Agent Handoff

One long research project can span **hundreds of notes, many conversations, fresh chat windows, and different AI agents**:

1. **Today’s research becomes tomorrow’s reusable asset** — distilled findings, conditions, counterexamples, and manual corrections stay structured and traceable.
2. **Switch windows or agents without restarting** — `resume --mode daily --with-handoff` restores environment state, overview, active task checkpoint, and targeted recall in one read-only call *(saved artifacts carry over; raw chat logs do not auto-transfer)*.
3. **No platform lock-in** — pure Python stdlib + local SQLite (WAL) + derived Markdown. Back up and move between machines anytime.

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

## Core Capabilities (`v0.14.0`) & Use Cases

**What’s new in v0.14.0 — Read-Only Memory Browser, Control Panel Polish & Accurate Stats *(includes v0.13.1 fixes)***:
- **Single-file local Memory Browser (`memory` / `dashboard --with-memory`)**: Zero-server, zero-CDN, zero-LLM offline HTML view with 4-layer navigation (KPI panorama, Topics sidebar incl. uncategorized, 30/page paginated filter list, Detail view with conditions/exceptions/sources/cues/authorized links/evolution + copyable review requests). Uses bounded 3-pass keyset pagination (`--before-cursor`) and full-vault authorized SQL `--query` search so stores past 5,000–10,000+ entries remain fully reachable without loading all bodies at once.
- **Ownership-verified snapshot safety**: Every generated HTML binds a one-way SHA-256 `lindy-owner` tag to `(kind, full_instance_id)`. `--clean-snapshots [--dry-run]` removes **only** verified snapshots belonging to this exact instance (never loose names like `memory_backup.html`, legacy HTML, or other vaults) and refuses to overwrite unowned files.
- **Accurate knowledge stats & task visibility (`v0.13.1` fix)**: Unified read-only counts across `status`, `status --summary`, `dashboard`, and `memory` now include `status == 'candidate'` items and candidate-only topics, keep manual corrections mutually exclusive, enforce live `ScopeRules`/provenance/`image_evidence` checks, fix false `[restricted]` task redaction, and display `pause_reason` plus friendly task buckets.
- **Control panel polish**: Balanced 6-column KPIs, Chinese-first model/tool labels with collapsible technical details, localized timestamps, full local paths with Copy button (private local HTML only — chat summaries stay redacted), and optional `total_tokens` column. *Existing users need no DB migration, re-scan, or re-learning (`schema v11` unchanged).*

**Previous highlight (`v0.13.0` — Multi-Vault Isolation, Complete Reading, Optional Local LLM & Local Control Panel)**:
- **Multi-vault switching & safety**: Lightweight `vaults.json` aliases (`--vault`), instance ID verification (`--expect-instance`), `--no-create`, `--session-readonly`, process-level `LINDY_DATA_ROOT`, explicit `vault-init` (refuses non-empty or raw graph dirs), and canonical symlink/junction `cache_root` collision checks.
- **Complete reading & virtual concepts**: Unmaterialized concept backlinks via `refs.target_norm` with cursor pagination past large excluded ranges (zero Tine dependency), direct authorized `read --block-id <UUID>`, outline `collapsed_blocks_count` & `unexpanded_block_refs_count`, and collapsed repetitive warnings (`--all-warnings` for raw output).
- **Optional loopback local LLM & Tine hardening**: Default-OFF, loopback-only OpenAI-compatible helper (`off` / `on_demand` / `smart`, DNS-pinned loopback check, bounded batching, circuit breaker, end-to-end `recall --cards --local-filter` protecting `manual_correction` items) plus `tine.cli/1` contract parsers and layered capability probes.
- **Control panel, status & Feature Overview**: Unified `status --summary`, opt-in default-OFF `runtime-calls`, single-file zero-server/zero-CDN local HTML `dashboard` (SHA-256 CSP, bilingual light/dark), and [Feature Overview](docs/FEATURE-OVERVIEW.md).

**Previous highlight (`v0.12.0` — Progressive Deep Study, Honest Gaps & Precision Dependencies)**:

- **Deep topic exploration (`study-frontier`)**: Follow meaningful links across pages, outlines, block refs/embeds, backlinks, tags, and opt-in unlinked mentions—passing cleanly through short directory/index pages to reach deeper principles and cases. Works with plain Markdown directories (with `pages/` and `journals/` layout; flat linkless folders are not yet supported) and integrates dialogue-based insights.
- **Honest gap & boundary checks (`study-frontier --check`)**: Surfaces unexplored branches, resource/depth/branch/output limits (`stop_reasons` + `boundary_pages`), stale sources, and structured case links (`case_evidence_status`: `linked` / `partial` / `keyword_hint_only` / `unknown` / `not_required`). Never confuses reading counts or frontier limits with full mastery (`understanding: "unverified_by_program"`).
- **Cross-window study continuity**: Task checkpoints persist `study_stage`, `frontier_remaining`, and `pause_reason` across supported agents sharing the same local data root, pruning newly completed items automatically and clearing `pause_reason` when completed *(no automatic cloud/cross-device sync)*.
- **More accurate permission & dependency protection (includes `v0.11.1` fixes)**: Forward dependency checks inspect only referenced block subtrees (stopping spillover from unrelated sibling blocks while blocking restricted content inside referenced subtrees or full-page embeds), redact `exclude` / `catalog_only` / `missing` dependency names to `[restricted]`, and prevent immediate `task-save` echo of excluded names.
- **Large-graph speed & low Token overhead**: Proper partial-index lookup (`idx_rel_refs_dst`), precompiled `O(1)` rule checks, and compact bounded JSON outputs keep exploration fast and lean without adding daemons, ML models, or core dependencies (`schema v11` unchanged). Try saying: *“Study this topic system deeply”*, *“Check what important gaps remain”*, *“Continue where we left off”*, or *“Analyze this new problem using my past experience.”*

*Honest limits*: Deep study never guarantees 100% coverage or comprehension; model behavior varies across hosts and note structures; no fixed billing-Token savings percentage is claimed; the 10,500-page / 35,000-ref benchmark (`~78 ms`, `0.85 MB` peak) used anonymous synthetic data on one local machine. Guides: [Learning Guide](LindyAssistant/LEARNING_GUIDE.md) · [CLI Reference](docs/CLI-REFERENCE.md) · [Permissions](docs/PERMISSIONS.md) · [Architecture](docs/ARCHITECTURE.md).

**Previous highlight (v0.11.0 — Personal Knowledge Association & Application)**:

- **Compact domain maps & user method hints**: Retrieve a concise overview of core trunks, active corrections, open gaps, and user-stated `when`/`limit` hints without loading entire topics (AI inferences are excluded).
- **Original note context & cross-source links**: Pull outline/heading background and live-authorized 1-hop neighbors on demand, and connect dialogue-based experiences with note pages or other entries using explicit directional roles (e.g., `premise`, `limit`, `counterexample`, `correction`).
- **Optional priorities & candidate discovery**: Optionally surface repeated source-block markers and tags for review (`priority-discover`, read-only) and apply bounded user-configured importance signals without overriding relevance or manual corrections—zero hardcoded personal symbols or AI self-reinforcement loops.
- **Bounded context budgets & safe persistence**: Shared neighbors are deduplicated across results under a request-level character cap; concept links are backed up and restored with integrity checks, refusing silent overwrites on corrupt files.
- **Lean routing across domains**: Works for engineering, learning, research, and daily knowledge workflows with `schema v11` unchanged and zero new mandatory dependencies. Guides: [Learning Guide](LindyAssistant/LEARNING_GUIDE.md) · [CLI Reference](docs/CLI-REFERENCE.md) · [Architecture](docs/ARCHITECTURE.md).

**Previous highlight (v0.10.0 — Optional Visual-First Window Capture & Read-Only OpenBar Compaction)**:

- **Optional Windows window capture (`tools/window_capture/cli.py`)**: Zero-pip-dependency Win32 `PrintWindow` + built-in `gdiplus.dll` helper for capturing one background composite screenshot (e.g., multi-pane OpenBar tabs) in `standard` (1920 PNG), `hd` (2560 PNG), `raw`, or native-pixel `region` crop mode—with compact JSON output (~303 chars vs. ~931 `--verbose`), local privacy masks (`--mask` / `--privacy-config`), and fail-closed `--privacy-profile chart-only`. No desktop-capture fallback; does not modify OpenBar or require its HTTP API.
- **Visual-first routing**: Minimal `SKILL.md` rule sends routine chart checks directly to one screenshot and host vision read without unrelated DB scans, recall, or chart API calls.
- **Optional stateless OpenBar bar compactor (`tools/openbar_bars.py`)**: Pure stdlib, loopback-only (bypassing system proxies), read-only CLI for on-demand exact numbers—lossless decimal CSV (in an offline 140-bar 30m sample, raw text dropped from 20,072 to 7,996 chars; an approximate BPE estimate fell ~51%, **not** a fixed provider billing ratio), objective bar anatomy metrics (no signals/EMA), and fail-closed replay boundary guards.
- **Honest optional boundaries**: Core remains cross-platform stdlib (`schema v11`, zero new mandatory deps). Visual understanding depends on the host AI; masks do not auto-detect all sensitive UI; no automated trading or ordering; not every window/DPI/layout is live-verified. Guides: [Window Capture](docs/WINDOW-CAPTURE.md) · [OpenBar Bars](docs/OPENBAR-BARS.md).

**Previous highlight (v0.9.0 — Knowledge Evolution, Learning Boundaries & Experience Navigation)**:

- **Topic navigation on demand (`recall --nav` / `--overview --topic`)**: Summarize authorized experience series (evolution families with branch counts, `map` anchors, same-source groups), 1-hop related topics, and a 3-layer topic boundary (`evidence`, `gaps`, and `understanding: unverified_by_program`). Simple single-point queries stay lightweight and skip unrelated gaps.
- **Bounded multi-step evolution (`recall --id <ID...> --trace-chain [--max-hops]`)**: Trace authorized ancestors, descendants, and branches over `supersedes_id` with silent stops at restricted nodes, cycle safety, and explicit `queried` vs. `chain_tail` distinctions (*a chain tail is not automatically the most correct rule*).
- **Read-only historical recall (`recall --include-superseded`)**: Inspect authorized superseded entries in a separate `superseded` partition without reviving or mixing them into active advice.
- **Fail-closed QuickKV data-root isolation**: `qkv-search` (`--quickkv-data-root`, `--mode`), `tool-status --deep`, and `structured/quickkv_client.py` enforce explicit data roots and verify response `profile.root` rather than silently falling back to an active desktop instance.

> **Example (experience evolution across sessions)**  
> Earlier record: *watering helped wilted leaves*. Follow-up: *check soil moisture first*. Later manual correction: *if soil is still wet, inspect roots and drainage*.  
> Next session asks: *"Watering worked last time, and it's wilted again — should I water?"*  
> Lindy surfaces the active correction, traces the evolution chain back to earlier stages (and read-only superseded mistakes when requested), lists what still hasn't been checked (unread photos or partial long notes), and asks for missing conditions instead of guessing.

```mermaid
flowchart LR
    Q["New question / fresh session"] --> L0["Single-point --cards or topic --nav"]
    L0 -->|"Need evolution"| C["--trace-chain (live auth, bounded)"]
    L0 -->|"Need old advice"| H["--include-superseded (read-only partition)"]
    L0 -->|"Boundary hint"| B["evidence · gaps · unverified understanding"]
    C --> A["Answer with conditions, exceptions & sources"]
    H --> A
    B --> A
```

*Honest note*: Catalog samples are not complete knowledge; source counts and image hashes never prove model comprehension; unlinked cross-note connections may be missed without an optional semantic model; actual results depend on your host AI model and note organization.

*No schema migration (`v11`), zero new core dependencies.* Ordinary users need only Python 3.10+ and built-in SQLite; **optional structured research** (disabled by default) integrates QuickKV v2.1.3 and Lindy Engine v0.3.11 for multi-variable Markdown records and native templates. [CLI Reference](docs/CLI-REFERENCE.md) · [Structured research guide](docs/STRUCTURED-RESEARCH.md)

Useful anywhere **context flips the right answer** — professional research, software outage postmortems, long-term project decisions, personal study, photography, baking, or gardening.

- **Unified smart file admission & multi-format vaults**: Supports **Logseq (file-based)**, **Tine**, **Obsidian (v1.9+ YAML)**, generic **Markdown**, and **mixed** vaults *(rejects Logseq DB-only `db.sqlite`)*. Automatically skips software/backup/trash internal dirs without dropping legitimate `archive/` notes, and surfaces suspect backup or nested-vault folders via read-only `scan --preview --details`.
- **Token-efficient batch prep & evidence summaries**: `read-batch` deduplicates shared blocks, uses a hash-only coverage cache, and bundles a compact `evidence_pack` separating manual corrections, existing items, and stale items — plus warnings on sensitive edits or caption changes.
- **Active memory, recall-first retrieval & safety**: Layered L0–L3 recall, dialogue memory (`--dialogue-source`), optional offline `bge-m3` INT8 ONNX hybrid search *(explicit consent before download, auto-unloads after 30 min idle)*, optimistic-locked revisions (`--expected-rev`), non-destructive `retract`, SHA-256 image tracking, and WAL-safe ZIP backup/restore.

<details>
<summary><strong>Technical note: token estimates, indexing boundaries & external sources</strong></summary>

- Full technical skip lists (`logseq/bak`, `logseq/.tine-trash`, `.obsidian`, `.git`, `.sync`, dot-entries below vault root, etc.), `admission.py`, and all CLI flags are documented in [docs/CLI-REFERENCE.md](docs/CLI-REFERENCE.md) and [docs/PERMISSIONS.md](docs/PERMISSIONS.md).
- Benchmark comparisons in [CHANGELOG.md](docs/CHANGELOG.md) use a transparent character heuristic — **not** billed provider API tokens. Actual subscription/API savings depend on your host client, model tokenizer, and prompt caching.
- Full-vault relation indexing only maps structure (links, aliases, tags, block ranges); it does **not** read or summarize unauthorized note bodies, and returning text does **not** prove the host AI understood it.
- External PDFs, papers, and web pages can be read by optional external tools (e.g., MCP/CLI tools you connect), **not** by a built-in PDF/web engine inside Lindy Assistant; knowledge storage still requires a valid graph source page.

</details>

---

## Long-Term Capability Roadmap (Level 1–6)

> **Important distinction**: **Level 1–6** describes the *product capability roadmap* below — distinct from **L0/L1/L2/L3** *retrieval/knowledge layers* used during recall. **Levels 5–6 are long-term core goals**, not finished autonomous features.

| Level | Capability | In plain English | Current status |
|---|---|---|---|
| **Level 1** | **Preserve** | Durably save knowledge, experience, corrections & provenance | Basic ready *(ongoing validation)* |
| **Level 2** | **Find** | Locate relevant items cheaply as your store grows | Basic ready *(ongoing validation)* |
| **Level 3** | **Connect** | Carry progress, context & structural links across chats and AIs | Basic ready *(ongoing validation)* |
| **Level 4** | **Apply** | Solve new problems using conditions, exceptions & raw evidence | Relies on host AI |
| **Level 5** | **Spot gaps** | Surface relevant experience, contradictions & blind spots timely | Vision *(prompt guidelines only)* |
| **Level 6** | **Calibrate** | Calibrate cognition via real outcomes, feedback & corrections | Vision *(human-led, not autonomous)* |

**Future directions explored under Levels 5–6** *(planned direction — not yet implemented)*:
- Goal-driven knowledge linking & long-running open research question lists
- Proactively spotting contradictions between old and new notes
- Surfacing easily overlooked counterexamples from past cases
- Highlighting candidate patterns worth verifying based on real feedback
- Identifying blind spots and promising next research directions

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
- **Skill + local Python runtime** — copying `SKILL.md` alone does not run, and your host AI mode must support local execution (e.g., Codex or verified local desktop modes; in our `2026-12-26` Windows Plus test, ChatGPT Instant did not expose local Skill/CLI/MCP execution — see [FAQ](docs/FAQ.md) and `DECISIONS.md` `D-026`).
- **Indexing ≠ full learning; parsing ≠ AI understanding; progressive ≠ background autonomy.**
- **Cross-window handoff ≠ infinite context or zero forgetting.**
- **Does not** bundle an LLM, train model weights, clone your personality, or guarantee 100% recall/accuracy.
- **Local storage ≠ offline cloud AI**: SQLite, vector embeddings, and indexing stay on your machine, but text sent to a cloud AI host follows that host’s privacy terms.
- **External tools stay external**: optional companion MCP/CLI tools (see [docs/EXTERNAL-TOOLS.md](docs/EXTERNAL-TOOLS.md)) are not built-in features of Lindy Assistant, and PDF/web storage still requires a valid graph source page.
- Five strict scopes (`core`, `progressive`, `reference`, `catalog_only`, `exclude`) keep excluded files unread, unstored, never counted, and never echoed.

---

## Platform Support Matrix

| Platform | Python CI (`60` suites) | Local desktop Skill links | Optional real `bge-m3` model |
|---|---|---|---|
| **Windows 10/11 (x64)** | CI automated (`3.10`, `3.13`) | Fully verified (Codex / Antigravity) | Verified on maintainer host |
| **Linux (Ubuntu x64)** | CI automated (`3.10`, `3.13`, XDG paths) | Symlink installer CI-tested; desktop apps untested | Runtime deps unverified in CI *(manual workflow)* |
| **macOS (Apple Silicon `arm64`)** | CI automated (`3.12`, native `Library/` paths) | Symlink installer CI-tested; desktop apps untested | Runtime deps unverified in CI *(manual workflow)* |
| **macOS (Intel `x86_64`)** | Theoretically compatible (untested) | Untested | Untested |

> Default data directories follow OS conventions automatically (`%APPDATA%` / `%LOCALAPPDATA%` on Windows; `~/Library/Application Support` & `~/Library/Caches` on macOS; `$XDG_DATA_HOME` / `$XDG_CACHE_HOME` / `$XDG_CONFIG_HOME` on Linux). Existing legacy `APPDATA` stores are preserved automatically. Regular CI uses zero large model downloads; see [docs/INSTALLATION.md](docs/INSTALLATION.md).

---

## Documentation

| Start here | Guides & reference |
|---|---|
| [Quick Start](docs/QUICK-START.md) · [User Guide](docs/USER-GUIDE.md) · [Research Prompts](docs/PROMPTS.md) | [CLI Reference](docs/CLI-REFERENCE.md) · [Architecture](docs/ARCHITECTURE.md) · [Permissions](docs/PERMISSIONS.md) |
| [Trial Guide](docs/TRIAL-GUIDE.md) · [Installation](docs/INSTALLATION.md) · [Agent Setup](docs/AGENT-SETUP.md) | [Onboarding](docs/AGENT-ONBOARDING.md) · [Semantic Models](docs/SEMANTIC-MODELS.md) · [Privacy & Security](docs/PRIVACY-AND-SECURITY.md) |
| [Multi-Agent & Migration](docs/MULTI-AGENT-AND-MIGRATION.md) · [FAQ](docs/FAQ.md) · [Troubleshooting](docs/TROUBLESHOOTING.md) | [External Tools](docs/EXTERNAL-TOOLS.md) · [Window Capture](docs/WINDOW-CAPTURE.md) · [OpenBar Bars](docs/OPENBAR-BARS.md) · [Structured Research](docs/STRUCTURED-RESEARCH.md) · [Roadmap](docs/ROADMAP.md) · [Changelog](docs/CHANGELOG.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) |

**License**: [GNU GPL v3.0 only (`GPL-3.0-only`)](LICENSE). See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

[Changelog](CHANGELOG.md)
