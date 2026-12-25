# Lindy Assistant — Project Charter

> Long-term charter so any new AI agent can understand the project's purpose, principles, boundaries, and roadmap without prior chat history.  
> Baseline: **`v0.4.0`** (SQLite schema **`v11`**, license **`GPL-3.0-only`**). Public docs use portable placeholders (`<PROJECT_ROOT>`, `<APPDATA>`, `<LOCALAPPDATA>`, `<GRAPH_DIR>`, `<TINE_BETA_EXE>`, `<CAELUNE_MCP_EXE>`)—never real usernames, drive letters, or private notes.

## 1. Positioning & Motivation

- **Name**: Lindy Assistant
- **Positioning**: A **local-first AI Skill** for long-term personal workflows, backed by a lightweight **Python runtime** (no built-in LLM; copying `SKILL.md` alone does not run; CLI works standalone). Public open-source value never justifies adding unnecessary maintenance burden to daily personal use.
- **Single Skill source**: `<PROJECT_ROOT>/LindyAssistant/` (shared via directory links/junctions across Skill-capable clients).
- **Problem**: Long-term research notes accumulate across hundreds of curated pages, raw logs, and attachments. The bottleneck is rarely storage—it is forgetting, fluctuating energy, repetitive review, subtle context hard to fit into one prompt, and AI context/quota limits.
- **"Loose thread" philosophy**: When a situation arises, the assistant surfaces the right thread of knowledge and context to recall your own experience; nuanced judgment and final decisions remain with the human.

## 2. Goals & Non-Goals

- **Goals**: Progressive learning, global knowledge maps, incremental updates, on-demand recall, omission/contradiction checks, historical case lookup, combined image-and-text analysis (when the host AI has vision), candidate distillation, protected manual corrections, and portable assets across models and clients.
- **Non-goals**: Autonomous execution or live order placement, replacing final human judgment, training LLMs from scratch, complex multi-agent frameworks, rewriting note apps, or rebuilding existing vector databases.

## 3. Universal Core & Domain Extensions

- One generic core with per-domain scope and configuration from day one—validated first on complex personal research, then applicable to mental models, learning, software engineering, gardening, baking, equipment maintenance, and more.
- Knowledge items can span multiple domains; default to the current domain with controlled cross-domain linking and independent access control for sensitive domains.

## 4. Engineering Restraint Principles

1. **Real usage first**: Every feature must solve a recurring, high-value, real bottleneck.
2. **Reuse before building**: Check the host AI, Skill rules, existing tools, and external MCP/CLIs (Tine, Caelune, QuickKV, custom research CLIs) before adding runtime code.
3. **Skill-first, lean runtime**: Leave understanding, synthesis, vision, and reasoning to the host AI; use Python strictly for deterministic logic, scope enforcement, state consistency, persistence, evidence checks, and concurrency safety.
4. **Evidence-driven evolution**: Use the system first; record speculative ideas instead of pre-building them.
5. **Net long-term value**: Weigh frequency, time saved, reliability gains, alternatives, maintenance cost, token budget, and migration cost.
6. **Low maintenance & portable assets**: Core stays Python 3.10+ stdlib + SQLite (WAL) + Markdown—no mandatory paid APIs, background daemons, GUIs, or custom search engines. Optional offline semantic search lives in an isolated out-of-repo `.venv` with on-demand release.

## 5. External Tool Boundaries

| Tool | Role | Boundary |
|---|---|---|
| **Tine** (`<TINE_BETA_EXE>`) | Primary Logseq/OG note reader (`tine.cli/1`) | Read-only; never alter source |
| **Caelune-MCP** (`<CAELUNE_MCP_EXE>`) | Hybrid search (FTS5 + LanceDB) & PDF passage locating | Read-only CLI/MCP; never touch internal DBs or copy vectors |
| **Custom research CLI** (`lindy_engine` compat slot) | User-owned structured matrix/KV/regex queries | Optional; zero impact when absent |
| **QuickKV** (`<QUICKKV_ROOT>`) | Personal glossary, aliases, and key-value definitions | Read-only reuse; never modify upstream |
| **OpenKB** (`Apache-2.0`) | Reference methodology (topic wiki, links, health checks) | Concepts only; not bundled |

## 6. Strict Separation of Code & Personal Data

- **Long-term data**: `<APPDATA>\LindyAssistant\` (config, scope rules, L1–L3 Markdown, SQLite store, corrections, backups).
- **Rebuildable cache**: `<LOCALAPPDATA>\LindyAssistant\` (L0 cache, parse intermediates, logs, stats, optional derived vector DB).
- **Hard rules**: No hardcoded usernames/drives; support `bootstrap.json` overrides; **reject writing user data inside the repo** (`is_inside_repo()`); migrate via copy-and-verify without deleting originals.
- **Git hygiene**: Repo holds only generic code, Skill files, templates, bilingual docs, synthetic tests, and license notices—never real notes, memories, paths, DBs, credentials, or model weights.

## 7. Five Scope Levels (`exclude` Always Wins)

1. `core` — Deep active reading and L2 long-term knowledge.
2. `progressive` — Expanded gradually as needed.
3. `reference` — Retrievable for temporary reference; not treated as personal stance.
4. `catalog_only` — Location metadata only; body never sent to model.
5. `exclude` — **Never read, indexed, sent to a model, or echoed**; cannot be bypassed via refs, embeds, or search hits.

## 8. Layered Knowledge Model (L0–L4) & Fidelity

- **L0**: Lightweight zero-token catalog, outlines, links, properties, and fingerprints.
- **L1**: Global topic maps.
- **L2**: Core domain principles and personal judgment framework.
- **L3**: Topic experience, cases, and counterexamples.
- **L4**: External books, PDFs, and low-frequency attachments (read on demand).
- **Fidelity**: Preserve nuance, exceptions, and provenance instead of forcing rigid IF-THEN rules; distinguish formal views, demos, external sources, others' opinions, AI inference, historical views, and manual corrections; prevent duplicate counting and AI feedback loops.

## 9. Capability Framework (Levels 1–6)

> Distinct from L0–L3 recall tiers. **Levels 5 and 6 are core long-term goals**; Level 6 does **not** mean full autonomy, replacing human judgment, or training model weights.

| Level | Definition | Status (`v0.4.0`) |
|---|---|---|
| **Level 1 · Preserve** | Durably store knowledge, experience, preferences, corrections, and provenance | Implemented & hardened |
| **Level 2 · Retrieve** | Find relevant knowledge accurately and cheaply as stores grow | Implemented (real-chat blind test pending) |
| **Level 3 · Inherit & Connect** | Carry knowledge, progress, and links across agents and sessions | Implemented (cross-client blind test pending) |
| **Level 4 · Apply & Research** | Assist new problems using conditions, exceptions, counterexamples, and originals | Ready at foundation; host AI reasons |
| **Level 5 · Proactive Assistance** | Surface relevant experience, omissions, and blind spots timely without noise | Long-term core goal |
| **Level 6 · Continuous Calibration** | Calibrate cognition from outcomes, new evidence, and user corrections | Long-term core goal (usage-driven) |

## 10. License & Acceptance Baseline

- **License**: **`GNU General Public License v3.0 only` (`SPDX-License-Identifier: GPL-3.0-only`)** — see [LICENSE](LICENSE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- **Baseline invariants**: Zero unauthorized writes to originals; zero `exclude` leakage; explicit errors or controlled expansion for refs; manual corrections never overwritten by re-distillation; zero redundant distillation on unchanged notes; no duplicate counting of same-source files; safe recovery from interruptions.
- **Target metrics (real-world validation)**: ≥ 90% key knowledge recall; 500–1,500 extra tokens for light calls; 1,500–4,000 extra tokens for standard assistance; ≤ 5 minutes/day extra maintenance.
