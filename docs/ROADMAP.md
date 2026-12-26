[English](ROADMAP.md) · [简体中文](ROADMAP.zh-CN.md)

# Roadmap

## Completed (`v0.4.0` / schema `v11`)

- [x] Five-level scope model, instant revocation isolation, and conservative indirect dependency checks (P0–P3.1.1)
- [x] Shared subdirectory page locator, ambiguous-page detection, link-loop protection, and `PageIndex`-cached batch reads (P3.0–P3.2)
- [x] Hybrid Tine + Markdown reading (`--reader auto`), outline mode, chunked reads, and attachment locating
- [x] Out-of-repo multi-graph registry, default graph memory, shift-invariant Bottom-k MinHash migration signatures, and WAL-safe backup/restore (P3.0–`v0.3.12`)
- [x] Explicit opt-in asset migration (`--include-query-aliases`, `--include-user-tools` with sensitive scanning and `USER_TOOLS.imported.md` staging) and removal of destructive `backup-restore --force`
- [x] Tiered external tool probes, relocation, read-only QuickKV term lookup, and `doctor`
- [x] Independent primary-content candidate persistence, partitioned recall, and live freshness verification (P3.2–P3.2.1)
- [x] Compact recall (`--compact`), weighted ranking/dedup/exact lookup, and on-demand `LEARNING_GUIDE.md` (P3.3)
- [x] Multi-evidence sources (single `primary` + multi-role supplements), atomic validation, revocation cascade, and `budget_too_small` fix (P3.3.1, schema `v8`)
- [x] Mandatory optimistic locking on revisions and manual corrections, field/evidence preservation, full-ID enforcement, topic-change view cleanup, and `isolated` non-revival (P3.3.2–P3.3.4)
- [x] `--trial` / `--data-root` isolation, zero-`PYTHONPATH` shared Skill entry, and one-command synthetic demo (`scripts/demo.py`)
- [x] Persistent missing-file protection, tracked image SHA-256 verification, and subdirectory Logseq image paths (`v0.3.13`–`v0.3.16`, schema `v9`)
- [x] Zero-init read-only queries (`inspect_env_state`) and beginner guides (`v0.3.17`)
- [x] Dialogue memory (`__dialogue__`) and consistent retraction views (`v0.3.18`–`v0.3.19`)
- [x] Retrieval foundation, FTS5 with stable `fts_rowid_map` (`FTS_INDEX_VERSION="4"`), sparse retrieval cues, unified visibility gate, and L0–L3 layered recall (`v0.3.20`–`v0.3.32`, schema `v11`)
- [x] Gen-1 hardening (`v0.3.33`–`v0.3.34`): persisted rules ceiling, checkpoint redaction on revocation, cross-file snapshot backup retries, Unicode/CJK acronym boundaries, AI-inference default-candidate gate, `scripts/privacy_check.py`, and Level 1–6 framework
- [x] Gen-2 retrieval, zero-maintenance auto-incremental semantic index, and open-source release (`v0.3.35`–`v0.3.37`): `r` revision on cards, Stage-C negation/modifier safeguards, RRF ordering fix and gentle tail trim, compact `resume`/`state_token`, 4 single-hop structural relations, optional offline `bge-m3` (official + 2 verified mirrors, 7-day prompt snooze, 30-minute idle release), and `GPL-3.0-only` licensing
- [x] **`v0.4.0` Internationalization & Global Open-Source Readiness**: Full English-primary documentation paired with `.zh-CN.md` counterparts, canonical glossary and bilingual sync checker (`scripts/check_i18n_docs.py`), single canonical English-core `SKILL.md` with EN/ZH triggers, bilingual root docs, and `50` synthetic test suites (`tests/test_*.py`)
- [x] **`v0.5.0`–`v0.7.0` Multi-Format Vaults, Relation Indexing, Unified Admission & Research Prep**: Pure-stdlib multi-format Markdown parser (`logseq`/`tine`/`obsidian`/`markdown`/`mixed`), single-source-of-truth `admission.py` (skipping internal/trash/backup dirs such as `logseq/bak` and `logseq/.tine-trash`, dot-entries below vault root, plus read-only `scan --preview --details` review hints), decoupled `index-auth` local relation index (`REL_INDEX_VERSION=1`), enhanced `read-batch` (`overview`/`focused`/`deep`/`incremental`, `--goal`, `--force-full`, `--coverage-status`, `--expand` with `usage_contexts`, hash-only coverage cache, compact `evidence_pack`, `skip_warning`, `recheck_required`, `reverify_image_relation`), single-call `resume --with-handoff`, trimmed `SKILL.md`, and `55` isolated synthetic test suites

## Long-Term Capability Framework (Levels 1–6)

> Distinct from L0–L3 recall tiers. **Levels 5 and 6 are core long-term goals**; Level 6 does **not** mean full autonomy, replacing human judgment, or training model weights.

| Level | Definition | Status |
|---|---|---|
| **Level 1 · Preserve** | Durably store knowledge, experience, preferences, corrections, and provenance | ✅ Basic implemented *(ongoing validation)* |
| **Level 2 · Retrieve** | Accurately and cheaply find relevant items as the store grows | ✅ Basic implemented *(ongoing validation)* |
| **Level 3 · Inherit & Connect** | Share knowledge, progress, and useful links across agents and sessions | ✅ Basic implemented *(ongoing validation)* |
| **Level 4 · Apply & Research** | Support solving new problems with conditions, exceptions, counterexamples, and raw evidence | 🟡 Foundation ready *(quality relies on host AI)* |
| **Level 5 · Proactive Assistance** | Surface relevant experience, omissions, contradictions, and blind spots timely without noise | 🎯 Long-term core goal *(vision / Skill rules)* |
| **Level 6 · Continuous Calibration** | Calibrate cognition via real outcomes, new evidence, and user corrections | 🎯 Long-term core goal *(human-led, not autonomous)* |

**Future long-term research directions (Levels 5–6, roadmap only)**:
- Goal-driven knowledge linking and long-running open research question lists
- Proactively spotting contradictions between old and new knowledge
- Surfacing overlooked counterexamples from past cases
- Highlighting candidate patterns worth verifying from real feedback
- Identifying cognitive blind spots and potential research opportunities

## Real-World Validation Phase

- [x] `v0.4.0` bilingual open-source baseline ready
- [ ] Cross-client blind validation in fresh windows
- [ ] Long-term real-world domain research and progressive distillation
- [ ] Validate candidate-to-formal review workflows under current provenance and revision rules

## Candidate Feature Classification (A–E)

**A** Must-have · **B** Worth building after real usage evidence · **C** Solvable via Skill/existing tools · **D** Already sufficient · **E** Out of scope / cancelled.

| Candidate | Class | Notes |
|---|---|---|
| Zero-init read-only queries | **Done (`v0.3.17`)** | Read-only commands return `initialized: false` and `env_state` without creating DBs |
| Image SHA-256 tracking & change detection | **Done (`v0.3.14`–`v0.3.16`)** | `image-hash`, `--image-evidence-*`, `scan --recheck-images` (schema `v9`; no vision comparison) |
| Finer-grained invalidation on source edits | **B** | Conservative page/block isolation is safe; refine only if false invalidations hurt real work |
| Structured JSON input for `ingest` / `correct` | **B** | Add `--input-json` only if long CLI quoting becomes a real pain point |
| Candidate review & promotion workflow | **C (validate in use)** | `--independent-primary-evidence` stays `candidate` + `primary_only`; `--user-approved` cannot bypass source integrity or revision checks |
| Evolution history of personal viewpoints | **C** | Covered by `--supersedes-id`, `--revise-id`, status/timestamps, and `LEARNING_GUIDE.md` |
| External PDFs, papers, web pages | **C (boundary note)** | External tools (e.g., Caelune-MCP) can search/read them, but storage still requires a valid graph source page—never fake-bind unrelated notes |
| Arbitrary flat Markdown folders | **E** | Outside target Logseq/Tine workflow; avoids unnecessary maintenance |
| Built-in Lindy Assistant MCP Server | **E** | CLI is reliable and zero-dependency; `2026-12-26` ChatGPT Instant study (`D-026` in `DECISIONS.md`) confirmed deferral—revisit only if platform triggers change |
| Heavyweight services (HTTP server, GUI, etc.) | **E** | Cancelled; see non-goals below |

## Explicitly Out of Scope

- New general-purpose full-text engines, vector databases, personal dictionaries, or regex query engines
- Built-in OCR, vision models, LLMs, or custom PDF readers
- GUIs, plugin marketplaces, always-on background daemons, public HTTP servers, or file-watcher queues
- Automated offline two-way multi-machine merges
- Whole-disk scanning or auto-installing/modifying external tools
- Committing private notes, real paths, personal tool lists, or credentials
