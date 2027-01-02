[English](ARCHITECTURE.md) · [简体中文](ARCHITECTURE.zh-CN.md)

# Architecture, Module Boundaries & Tool Orchestration (`v0.9.0` / schema `v11` / `REL_INDEX_VERSION=1`)

> **Separation of responsibilities**: `LindyAssistant/SKILL.md` provides the AI workflow contract; the host AI agent handles reasoning and (when capable) vision; the local `lindy_assistant/` Python stdlib package handles storage, permissions, retrieval, provenance, and handoff; SQLite and derived Markdown persist long-term assets; optional external CLIs/MCPs (Tine, Caelune, QuickKV, and the `lindy_engine` compatibility slot) plug in on demand.

## 1. Module Boundaries (Python 3.10+ Stdlib Core)

| Module | Responsibility |
|---|---|
| `lindy_assistant/i18n.py` | Lightweight stdlib i18n (`en` default, `zh-CN` preserved). Resolves `--lang` → `LINDY_LANG` → POSIX locale → Windows UI language → `en`. Never alters JSON machine keys, enums, IDs, error codes, or user content. |
| `lindy_assistant/paths.py` | `data_root` / `cache_root` resolution, `--trial` and `--data-root` isolation, `instance_id` tracking, and in-repo write guards. |
| `lindy_assistant/fsutil.py` | Atomic file replacement (`atomic_write_text` / `atomic_write_json`) and short cooperative file locks with stale-lock recovery (`file_lock`). |
| `lindy_assistant/admission.py` | Single source of truth for filesystem admission (`v0.7.0`): prunes internal/VCS/sync/OS dirs (`.git`, `.obsidian`/custom, `.trash`, `.sync`, `.stfolder`, `.stversions`, `.vscode`, `.idea`, `.venv`, `__pycache__`, `node_modules`, `$RECYCLE.BIN`, `System Volume Information`), confirmed Logseq/Tine dirs (`logseq/bak`, `recycle`, `.recycle`, `version-files`, `.tine-trash`), and dot-dirs/dot-files below vault root; detects suspect backups, nested vaults, AI exports, conflicts, temp files, Windows cloud placeholders, hardlinks, and binary `.md` without silently dropping valid notes. Optional per-graph config in `config.json` (`admission_prefs[graph_id]`). |
| `lindy_assistant/locator.py` | Shared page locator (`os.scandir`, `version=2` cache with `admission_hash`): delegates all filtering to `admission.py`, recursively walks `pages/`, `journals/`, and optional custom dirs, blocks symlink/junction loops and path escapes, deduplicates hardlinks, and flags `ambiguous` collisions. |
| `lindy_assistant/parser.py` | Logseq outline parser, controlled block-ref/embed expansion (depth, char, and count budgets), attachment extraction, and large-page outline summaries. |
| `lindy_assistant/prep.py` | Pure-stdlib research material prep (`v0.6.0`): alias deduplication, once-per-UUID `shared_blocks` expansion, boundary-safe Markdown block slicing/pagination, live `image_status`, existing knowledge summaries, and hash-only rebuildable coverage cache (`<CACHE_ROOT>/read_coverage_<graph_id>.json`; zero raw note text stored, revoked pages pruned immediately). |
| `lindy_assistant/md_parse.py` | Pure-stdlib multi-format Markdown parser (`v0.5.0`/`v0.6.0`): skips internal Logseq backup/recycle dirs (`logseq/bak`, `logseq/recycle`, `logseq/version-files`), vault format detection (`logseq_file`, `logseq_db`, `tine`, `obsidian`, `markdown`, `mixed`), CommonMark §4.5/§4.7/§6.3 code masking, YAML frontmatter subset, Logseq/Tine page & block properties (English `,` & Chinese `，`), tags/nested tags, wiki/MD/embed/image links, and struck/role hints. |
| `lindy_assistant/relation_index.py` | Rebuildable local SQLite relation index (`<CACHE_ROOT>/relations_<graph_id>.sqlite`, `REL_INDEX_VERSION=1`, WAL, batched commits, zero LLM/semantic): `catalog`/`metadata`/`structure` modes, transitive bidirectional cycle-safe `alias_groups`, O(1) ref resolution, live permission enforcement, insights, on-demand unlinked mentions, and block context. |
| `lindy_assistant/scope.py` | Five-scope permission model (`core` / `progressive` / `reference` / `catalog_only` / `exclude`) with strict most-restrictive-wins merging between persisted ceiling rules and CLI rules. |
| `lindy_assistant/fingerprint.py` | Expanded and primary-only SHA-256 fingerprints and incremental change detection. |
| `lindy_assistant/graphs.py` | Out-of-repo multi-graph registry (`graphs.json`), default graph lookup, structural signatures, and multi-signal relocation verification (`relocate`). |
| `lindy_assistant/store.py` | SQLite WAL authoritative knowledge store (schema `v11`, including `knowledge_cues` and monotonic `knowledge_cue_meta`). Creates WAL-safe `.bak-v<N>` backups before migrations and refuses unknown newer schemas. Marks unexpected loss of `knowledge_cue_meta` unhealthy and blocks cue writes rather than fabricating reset revisions. |
| `lindy_assistant/search_index.py` | Rebuildable derived SQLite FTS5 + BM25 index (overlapping CJK bigrams, collision-free symbol tokens, dedicated `alias_tok`/`cue_tok` columns, excludes `confusable`, preserves negation/order/comparison terms, `fts_dirty` and missing-trigger self-healing with `SAVEPOINT` safety, graceful fallback when FTS5 is absent). |
| `lindy_assistant/resume.py` | Strictly read-only (`mode=ro`, zero scan, zero model) dynamic cognitive overview, permission-safe 16-hex `state_token`, and 4 live-authorized 1-hop structural relations (`manual_correction`, `superseded_by`, `same_source_non_independent`, `supersedes`). |
| `lindy_assistant/semantic.py` | Optional offline dense embedding engine (default `Xenova/bge-m3` INT8 ONNX, `multilingual-e5-base` alt). Lazy imports ML deps only when invoked. Pinned 64-char SHA-256 manifest, structure-aware chunking preserving tail conditions/exceptions, out-of-repo derived vector DB (`<CACHE_ROOT>/semantic_vectors_<graph_id>.sqlite`), permission pre-filtering before ranking, auto incremental sync, and RRF (`k=60`) fusion. Zero implicit downloads. |
| `lindy_assistant/semantic_worker.py` | On-demand stateless embedding worker using stdlib `AF_PIPE` (Windows) / `AF_UNIX` (POSIX) with per-worker random `authkey` passed exclusively via `stdin`. Zero network ports, zero OS services, zero autostart, no cached note bodies or rules. Default 30-min idle auto-release (reset only by real inference), `idle_minutes=0` for immediate release, plus manual unload. |
| `lindy_assistant/cues.py` | Sparse retrieval cues (`alias`, `phenomenon_cue`, `confusable`), noise/secret filtering, deduplication, `fact_hash` invalidation, `cue_rev` optimistic locking, and scoped `query_aliases` resolution. Fails closed on missing/unreadable rules. |
| `lindy_assistant/images.py` | Stdlib image evidence tracking: safe relative path resolution, reference validation, streaming SHA-256, deduplicated cache (never caches visual judgments), and change/missing suspension & recovery. |
| `lindy_assistant/knowledge.py` | Ingestion, single `primary` + multi-role supporting evidence (`supporting`/`condition`/`exception`/`case`), live freshness & scope checks, optimistic-lock revisions, manual correction protection, derived Markdown rendering, compact recall, and weighted ranking. |
| `lindy_assistant/evolution.py` | Stdlib-only topic navigation (`recall --nav`/`--overview --topic`), bounded live-permission-filtered bidirectional evolution tracing (`--trace-chain`), separate read-only superseded history recall (`--include-superseded`), and 3-layer topic learning boundaries (`evidence` / `gaps` / `understanding: unverified_by_program`). Zero new DB tables. |
| `lindy_assistant/context_links.py` | Opt-in contextual retrieval (`--with-context`, `--brief`), dynamic hub-filtered 1-hop `relation_index` bridge (Logseq `parent_line_no` + Markdown `heading_path`), cross-source `concept_links` sidecar (`<data_root>/concept_links/<graph_id>.json`), and optional domain-neutral `priority_prefs` re-ranking. Zero DB schema bump (`v11`). |
| `lindy_assistant/study_frontier.py` | Strictly read-only multi-hop deep study frontier & pre-completion gap checker (`study-frontier [--check]`): 4-facet discovery (inline links/embeds, block refs/embeds, backlinks/`#tag`, opt-in mentions) + plain-Markdown sibling fallback + `__dialogue__` integration, `nav_entry` pass-through, honest learning stages, and `understanding: "unverified_by_program"`. Zero DB schema bump (`v11`). |
| `lindy_assistant/checkpoints.py` | Cross-agent task checkpoints (`task-save`/`task-list`/`task-show`), `--expected-rev` optimistic locking, staleness tracking, and restricted free-text redaction. |
| `lindy_assistant/backup.py` | WAL-safe backup export, SHA-256 verification, and empty-directory-only restore (restored graphs default to `binding_verified: false`). |
| `lindy_assistant/discovery.py` | Multi-signal related-page discovery built on `PageIndex` (never echoes `exclude`). |
| `lindy_assistant/tools.py` | Manages `tine`, `caelune`, `lindy_engine`, and `quickkv` with layered status (`configured` / `path_exists` / `executable` / `functional`). |
| `lindy_assistant/adapters/tine.py` | Read-only Tine Beta CLI adapter (`tine.cli/1` contract parsers, layered `probe_capabilities()`, timeout protection, `DEVNULL` stdin, never kills running desktop app). |
| `lindy_assistant/local_llm.py` | Optional, default-OFF, loopback-only OpenAI-compatible helper (pure stdlib `urllib.request`, no proxies/redirects, stores only `api_key_env`, advisory IDs/labels only). |
| `lindy_assistant/adapters/quickkv.py` | Read-only QuickKV CLI adapter (`--read-only --json`, `QKV_READ_ONLY=1`) with fail-closed `data_root`/`mode` validation and response `profile.root` verification to prevent fallback to an active desktop instance. |
| `scripts/install.py` | Cross-platform stdlib Skill installer/uninstaller (Windows junctions via `install.ps1`, POSIX symlinks via `install.sh`). Links only the single physical source `<PROJECT_ROOT>/LindyAssistant`; never copies just `SKILL.md` or touches user data. |
| `scripts/setup_check.py` | Standalone read-only environment and client-link checker. |

## 2. Hybrid Read & Caching Strategy

| Task | Strategy |
|---|---|
| Directory & subfolder lookup | Shared `PageIndex` cache validated by `dir_mtimes` (`scan` and `--fresh-index` always rebuild fully) |
| Normal unique hit body | Fast local Markdown (CRLF→LF normalized, single read) |
| Missing / subfolder anomaly / explicit check | Auto or explicit route to Tine CLI (`page show`); `ambiguous` refuses silent reads under both `auto` and `tine` |
| Block refs, embeds & completeness | Controlled expansion + scope checks + budgets; reports `complete` / `partial` / `truncated` / `primary_only` / `ambiguous` |
| Large pages | Outline first (`--outline`), then slice with `--no-expand --offset/--limit-chars` |
| Images & attachments | Extracts safe relative paths (`attachments`); visual reading requires a vision-capable host model; Markdown fingerprints do not detect image edits |

## 3. Storage Model & Key Invariants (schema `v11`)

- **Single source of truth**: SQLite `state.db` (WAL + `busy_timeout=5000`) is authoritative. `knowledge/L1-*.md` and `L2-*.md` are rebuildable derived views.
- **Multi-evidence primary key**: `knowledge_sources` keys on `(knowledge_id, graph_id, source_page, source_block_id)` (excluding `role`). One `primary` location plus optional `supporting`/`condition`/`exception`/`case` entries; conflicting roles on the same block fail atomically; revoking or invalidating any required source isolates the entire item.
- **Layer naming disambiguation**: Storage layers `L1` (topic map Markdown) / `L2` (SQLite knowledge items) are distinct from retrieval content layers `map` / `judgment` / `case`.
- **Compact recall (`recall --compact`)**: Leaves stored content intact, builds shared `sources`/`notes` dictionaries with unique short ID prefixes at response time, strictly enforces `max_chars` on the compact payload, and returns `budget_too_small` honestly when budgets are too tiny.
- **Revision consistency**: `ingest --revise-id` and `correct --revise-id` validate full UUIDs and `--expected-rev` inside `BEGIN IMMEDIATE`, preserve omitted fields (re-verifying permissions), clean up old topic Markdown on topic moves, and refuse to revive `isolated` or `withdrawn` items.

## 4. Graph Identity & Migration

- **Out-of-repo registry**: `<DATA_ROOT>/graphs.json` stores `graph_id -> path` and privacy-safe hashed structural signatures (no plaintext titles). Uses order-invariant **Bottom-k MinHash** (`sig_version: 2`, `bottom_k_sha256_v2`, `k=128`) and seamlessly upgrades legacy `v1` signatures after verification.
- **Multi-signal relocation**: `graph-relocate` checks structural signature (threshold `0.6`), authorized `primary_fingerprint` and `block_index` UUIDs, and whether the old path still exists. Never uses `--force` by default.
- **External tool discovery**: `graph-list --discover` inspects known configs only; `--probe-caelune` invokes Caelune read-only; QuickKV powers `qkv-search`.

## 5. Multi-Format Vault Compatibility Matrix (`v0.5.0`)

| Vault Format | Detection & Support Status | Notes |
|---|---|---|
| **Logseq (file-based)** | Full native support | First-block page properties, block UUIDs, `((uuid))`, `{{embed}}`, `#[[multi word]]`, `../assets/` |
| **Logseq (DB-only `db.sqlite`)** | Explicitly rejected (`logseq_db_unsupported`) | Cannot be live-parsed/edited safely as flat Markdown files |
| **Tine** | Native Markdown + optional read-only CLI | Alias groups (transitive, bidirectional) supported natively; local CLI probes work read-only (MCP status unverified in public docs) |
| **Obsidian (v1.9+)** | Native Markdown + YAML subset | Plural YAML lists (`aliases`, `tags`; legacy singular removed in v1.9+), `[[page#h]]`, `[[page#^id]]`, `![[img\|400]]`; flags `complex_yaml_unsupported` |
| **Generic Markdown** | Native support | CommonMark §4.5/§4.7/§6.3 code masking, ATX headings, standard/reference links & images, GFM tables |
| **Mixed vaults** | Native support (`mixed`) | Combines rules safely per file while rejecting `exclude` and `logseq_db_unsupported` |
