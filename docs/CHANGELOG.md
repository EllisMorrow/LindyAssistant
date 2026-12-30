[English](CHANGELOG.md) · [简体中文](CHANGELOG.zh-CN.md)

# Changelog

> Clean open-source baseline and concise release summary with SQLite schema compatibility notes.

## v0.9.0 — Knowledge Evolution, Learning Boundaries & Experience Navigation (schema `v11` / `REL_INDEX_VERSION=1`)

### Summary

- **Topic navigation & 3-layer learning boundaries (`lindy_assistant/evolution.py`)**: `recall --nav` / `--overview --topic <T>` groups authorized items into evolution families (with neutral branch counts), `map` anchors, same-source groups, and standalone items; omits redundant `gist` values; surfaces real `checkpoint_pending_overlap`, partial/stale source pages, and tracked image counts; and always marks `scope_completeness: "unknown"` and `understanding.status: "unverified_by_program"`. Optional `structured_evidence` sidecar appears only when `structured_research` is enabled for the queried graph.
- **Bounded multi-step evolution chains**: `recall --id <ID...> --trace-chain [--max-hops 10]` performs cycle-safe bidirectional BFS over `supersedes_id` with live per-node permission checks, silent stops at restricted nodes (zero side-channel truncation flags), `queried` vs. `chain_tail` labeling, and `date_basis: "record_updated_not_event_time"`.
- **Read-only historical recall**: `recall --include-superseded` retrieves authorized `status='superseded'` items in a dedicated `superseded` partition with collision-free short IDs (`history_role: "superseded_not_current"`), never mixing them into active results or reviving them.
- **Fail-closed QuickKV data-root isolation (`adapters/quickkv.py`, `structured/quickkv_client.py`, `tools.py`, `__main__.py`)**: Fixes read-only QuickKV calls (`qkv-search`, `tool-status --deep`, and placeholder/missing/corrupt config handling in `_run_qkv_ro`) that could otherwise omit `--data-root` and query an unintended active desktop instance. Validates explicit roots, enforces `QKV_READ_ONLY=1`, verifies response `profile.root`, and keeps default unconfigured desktop usage compatible.
- **Reliability & tests**: Fixed `read_coverage_pages_known` cross-topic reporting, `complete: false` and stale `primary_fp` checks, prefix-collision safety on `--trace-chain`, and `related_topics` SQL scoping. Added `tests/test_evolution_nav_boundary.py` (**`61`** isolated synthetic suites total). Zero `state.db` schema migration (`v11`), zero new dependencies.

## v0.8.1 — Structured Research Truncation & Event Lineage (schema `v11` / `REL_INDEX_VERSION=1`)

- Report parent-chain truncation and withhold incomplete statistics and comparisons.
- Bind capture verification to the current event node and lineage.
- Separate match ratios from classified success rates.

## v0.8.0 — Optional Structured Research (schema `v11` / `REL_INDEX_VERSION=1`)

- Added opt-in structured research (`disabled` by default) with native QuickKV templates, Markdown capture, Lindy Engine queries, and sidecar evidence links.

## v0.7.1 — Cross-Platform Native Paths, Unicode Normalization & 3-OS Automated CI (schema `v11` / `REL_INDEX_VERSION=1`)

### Summary

- **Native OS standard directories (`lindy_assistant/paths.py`, `lindy_assistant/semantic.py`)**: Keeps Windows `%APPDATA%` / `%LOCALAPPDATA%` unchanged while adding native macOS (`~/Library/Application Support`, `~/Library/Caches`) and Linux XDG (`$XDG_DATA_HOME`, `$XDG_CACHE_HOME`, `$XDG_CONFIG_HOME`) defaults for data, cache, bootstrap, `--trial`, and optional models. Preserves any existing legacy `APPDATA` store on upgrade so users never split stores accidentally.
- **POSIX hardening (`lindy_assistant/locator.py`, `lindy_assistant/semantic_worker.py`, `scripts/setup_check.py`)**: Added NFC normalization fallback in `PageIndex.resolve()` for macOS NFD filenames, case-sensitive `os.path.normcase` worker keys and `0o600` Unix socket permissions, and 4-client detection (`codex`, `antigravity`, `gemini`, `claude`) with OS-accurate repair hints in `setup_check.py`.
- **Cross-platform CI & test hygiene**: Added `.github/workflows/ci.yml` (Ubuntu `3.10`/`3.13`, Windows `3.10`/`3.13`, macOS Apple Silicon `3.12` — **56/56 PASS on all 5 runners**) and opt-in `workflow_dispatch` `.github/workflows/semantic-verify-manual.yml` (regular CI downloads zero large models). Added `tests/test_cross_platform_v071.py`, fixed `check_i18n_docs.py` inline-code link stripping, and normalized LF fixtures in `tests/test_final_patch_v0334.py`.
- **Copy polish**: Replaced `"10 seconds"` promises with honest `"Try the free demo"` wording across website and READMEs; updated OS support matrices and CI badge. Zero `state.db` schema migration (`v11`).

## v0.7.0 — Unified Filesystem Admission, Tine/Obsidian/Logseq Hygiene & `evidence_pack` (schema `v11` / `REL_INDEX_VERSION=1`)

### Summary

- **Single source of truth for filesystem admission (`lindy_assistant/admission.py`)**: Fixes the `locator.py` vs. `md_parse.py` inconsistency (`os.walk` with zero directory skipping vs. `os.scandir` skipping). Strictly separates 5 layers: filesystem admission, discovery metadata, structure indexing, AI body reading, and knowledge-source eligibility.
- **Confirmed software-internal rules (pruned BEFORE descending)**: Skips `.git`, `.obsidian` (plus custom `obsidian_config_dir`), `.trash`, `.sync`, `.stfolder`, `.stversions`, `.vscode`, `.idea`, `.venv`, `__pycache__`, `node_modules`, `$RECYCLE.BIN`, `System Volume Information`, confirmed Logseq/Tine dirs (`logseq/bak`, `logseq/recycle`, `logseq/.recycle`, `logseq/version-files`, `logseq/.tine-trash`), and dot-dirs/dot-files below vault root (no `.well-known` carve-out; dot-prefixed vault root itself works cleanly; middle-dot filenames preserved). Never auto-excludes `archive/` or legitimate backup-themed notes.
- **Suspect review, cache invalidation & Tine fallback guard**: Surfaces suspect backup dirs, nested vaults, AI-export/derived dirs (`knowledge/`), conflict files, temp files, Windows cloud placeholders (zero download), hardlinks, and binary-disguised `.md` files via read-only `scan --preview [--details]` (zero `exclude` name leaks). Embeds `admission_hash` in `PageIndex` cache (`version=2`) and `relations_<graph_id>.sqlite` `rules_hash` for automatic stale-cache invalidation. Blocks Tine CLI fallback on admission-blocked paths (`is_page_name_admitted`). Supports optional `admission_prefs[graph_id]` in `config.json` (`keep_dirs` can never override `.git`, symlinks, escapes, or `ScopeRules.exclude`).
- **Compact `evidence_pack` in `read-batch`**: Zero-extra-query summary grouping `manual_corrections`, `existing_items`, and `stale_items` for the requested batch.
- **Homepage comparison & tagline**: Updated "Common Focus of General Agent Memory Tools vs. Lindy Assistant" design-focus table without naming competitors.
- **Tests**: Added `tests/test_v070_admission.py` (**`55`** isolated synthetic suites total). Zero `state.db` schema migration (`v11`).

## v0.6.1 — Research-Prep Reliability Hardening & Homepage Value Upgrade (schema `v11` / `REL_INDEX_VERSION=1`)

### Summary

- **Fixed 5 real reliability gaps in `v0.6.0` incremental research prep (`lindy_assistant/prep.py`, `lindy_assistant/__main__.py`)**:
  - **Fresh-window `unchanged_skip` guard**: Emits `skip_warning` when a cached unchanged page has no distilled `existing_knowledge`; tracks normalized `goal_hash` so passing a different `--goal` or `--query` triggers a fresh full read (`goal_changed_reread`).
  - **Sensitive edit & image-text re-verification reminders**: Local `focused_blocks` edits containing negations/corrections, conditions/exceptions, or numbers/units/dates — or touching pages with existing knowledge — now set `recheck_required: true` with `sensitive_signals`. When an image's SHA-256 is unchanged but surrounding page text changed, emits `reverify_image_relation: true`.
  - **Shared-block parent context**: `shared_blocks[uuid]` now attaches `usage_contexts` mapping each referencing page to its parent/line snippet so different contexts are never flattened.
  - **Immediate revocation pruning**: Revoked/excluded/deleted keys are pruned from `read_coverage_<graph_id>.json` on the very next non-read-only call even if no new page body is written.
  - **Explicit user/AI controls**: Added `--goal <TEXT>`, `--force-full`, and read-only `--coverage-status` to `read-batch`.
- **Homepage & asset polish**: Restructured bilingual `README.md` / `README.zh-CN.md` around massive-notes/finite-context progressive learning, displayed **Level 1–6** roadmap directly (distinct from L0–L3 recall tiers), clarified all product boundaries, and optimized the 4 README JPEGs to crisp `1280×720` q82 (~45% smaller). (Root-caused intermittent GitHub image failures to transient `raw.githubusercontent.com` HTTP `503 Backend.max_conn reached`, not file size or format.)
- **Zero `state.db` schema migration (`v11`)**. All **`54`** isolated synthetic test suites passing.

## v0.6.0 — Logseq Backup Snapshot Filtering, Unified Research Prep & Token-Efficiency Optimization (schema `v11` / `REL_INDEX_VERSION=1`)

### Summary

- **Fixed false collisions from Logseq internal backup snapshots (`lindy_assistant/md_parse.py`)**: `walk_vault_files()` now skips `logseq/bak`, `logseq/recycle`, and `logseq/version-files` in `mixed` / `obsidian` / `markdown` vaults before indexing, key disambiguation, and collision checks. Eliminates false `page_ambiguous` block-ref collisions and false `alias_ambiguous` wikilink collisions caused by historical backup copies.
- **Unified pure-stdlib research prep & hash-only incremental coverage (`lindy_assistant/prep.py`, enhanced `read-batch`)**: Keeps default `--mode raw` 100% backward compatible while adding opt-in `--mode overview|focused|deep|incremental`, `--query`, `--expand` (expands each shared `((uuid))` once into `shared_blocks`), `--resolve-aliases` (collapses multi-alias requests without widening body permissions), `--discover-depth 1`, `--max-pages`, `--max-chars`/`--cursor` (boundary-safe pagination preserving code fences, tables, and bullet subtrees), `--compact`, and `--read-only`. Stores a **hash-only** rebuildable coverage cache (`<cache_root>/read_coverage_<graph_id>.json`; zero raw note text stored, revoked pages pruned immediately, safe `full_fallback` on >40% edits or anchor shifts). Surfaces live `image_status` (`verified_unchanged`/`changed_recheck`/`unverified`/`missing`) and existing distilled knowledge summaries per page.
- **Single-call handoff, compact reads & trimmed `SKILL.md`**: Added `resume --mode daily --with-handoff [--query <Q>]` (read-only single-call `env` + `resume` + latest `active_task` + optional targeted recall), boundary-safe slicing (`next_offset`) and `image_status` on `read`, and `--compact` on `read` and `index-query`. Trimmed always-loaded `LindyAssistant/SKILL.md` from `11,063` to `7,616` chars (`-31.2%`, preserving all safety guards) and added section jump indexes to both `LEARNING_GUIDE` files.
- **Controlled 12-scenario synthetic benchmark (`v0.5.1 → v0.6.0`, zero LLM/semantic)**: 5-page deep study calls `8 → 1` (`-60.9%` returned chars, `1,717 → 256 ms`), 20-page batch study `3 → 1` (`-29.9%` returned chars), new-window handoff `5 → 1` (`-62.5%` returned chars, `1,102 → 216 ms`), local 1-section edit on 50-section note `7,786 → 869` chars (`-88.8%`). Zero `state.db` schema migration (`v11`).
- **Tests**: Added `tests/test_v060_research_prep.py` (`16/16` checks; **`54`** synthetic suites total).

## v0.5.1 — Decoupled Relation-Index Authorization, Proactive `read` Hints & 40–60× Faster Incremental Maintenance (schema `v11` / `REL_INDEX_VERSION=1`)

### Summary

- **Fixed `v0.5.0` coupling between relation indexing and AI body-reading permission**: Added explicit opt-in `RelationIndexPolicy` and `index-auth` subcommand (`48` CLI subcommands total). All new grants (`allow_non_excluded_index`, `expose_indexed_metadata`) default to **`false`**. When explicitly enabled, default-unlisted non-excluded pages can be indexed locally at `metadata`/`structure` level to discover aliases, tags, backlinks, and empty/stub targets — while AI body reading (`read`/`ingest`/`query_block_context`/`query_unlinked_mentions`) remains strictly locked to `ScopeRules`, `exclude` always wins, and explicit `rules.catalog_only_pages` are never overridden.
- **Strict metadata-only minimization & audit fixes**: For `body_allowed=false` pages, snippets, `heading_path`, `display_text`, `sub_target`, and arbitrary custom `page_props` are never stored or returned. Fixed all 4 MEDIUM independent-audit findings: `query_insights.unresolved_refs` omits unauthorized/excluded targets; `index-auth --mode catalog` strips & `VACUUM`s the derived DB and blocks metadata immediately; `maybe_auto_refresh_relation_index` reloads persisted policy/rules (preventing stale-policy re-population) and catches `LockBusyError`; `index-auth --show` fails closed on `rules_unreadable`. Also tightened strict boolean parsing, `vault_format` hashing, locked `purge_relation_index`, anti-thrash missing-target cooldown, symlink-dir `exclude_prefixes` warning checks, and N+1 permission caching in `query_target_overview`.
- **Proactive `read` relation hints**: `read` attaches compact `relation_hints` (`is_empty`, `is_stub`, `has_alias_owners`, `has_group_peers`, `has_backlinks`, `has_tagged_blocks`, `ambiguous`, `related_unread_count`, `alias_owners`) on hits (including empty/stub/header-only pages) and `not_found` — without auto-reading unauthorized bodies or merging identities.
- **40–60× faster incremental maintenance**: Replaced `os.walk` + per-file `Path.resolve()`/`stat()` with recursive `os.scandir()` cached stats (keeping NTFS junction/reparse-point blocking), added O(1) `_CompiledRules` sets (replacing O(N²) list scans), and skipped global rebuilds on pure no-op scans. Added cooldown-aware `maybe_auto_refresh_relation_index` (strictly skipped on `--read-only`, CLI `--rules` narrowing, or unbuilt/`catalog` indexes).
- **Permanent version test fix**: Updated `tests/test_p3_0.py` to assert `doctor.version == __version__` (SemVer) instead of hardcoded major/minor prefixes.
- **13,000-page split synthetic benchmark** (`tests/test_v051_decoupled_index.py`, 50 body-authorized / 12,950 discovery-indexed, Windows, zero LLM/semantic): `first_build_ms=21760.2`, `noop_scan_ms=439.8` (down from `17630.0`, **~40× faster**; ~`299 ms` quiescent), `single_edit_ms=637.8` (down from `17767.6`, **~28× faster**), `query_alias_ms=16.95`, `query_tag_ms=8.72`, `db_mb=7.62`.
- **Tests**: Added `tests/test_v051_decoupled_index.py` (`21/21` checks; **`53`** synthetic suites total). Zero `state.db` schema migration (`v11`).

## v0.5.0 — Multi-Format Markdown Native Understanding & Local Rebuildable Relation Index (schema `v11` / `REL_INDEX_VERSION=1`)

### Summary

- **Pure-stdlib multi-format Markdown parser (`lindy_assistant/md_parse.py`)**: Detects and parses `logseq` (file-based), `tine`, `obsidian` (v1.9+ plural YAML `aliases`/`tags`), `markdown`, and `mixed` vaults; explicitly rejects Logseq DB-only (`db.sqlite`) vaults (`logseq_db_unsupported`). Supports English `,` and Chinese `，` property splitting (preserving quotes and `[[...]]`), UTF-8 BOM stripping, tab-indented properties/fences, GFM table escaped pipes (`\|`), multi-line HTML comment masking, CommonMark §4.5/§4.7/§6.3 code masking, YAML flow lists with trailing comments, nested tags, block UUIDs/Obsidian `^block-id`, embeds, attachment resolution, and role hints.
- **Local rebuildable SQLite relation index (`lindy_assistant/relation_index.py`)**: Stored strictly outside the repo at `<CACHE_ROOT>/relations_<graph_id>.sqlite` (WAL, batched 500-file commits, 600s lock TTL, mid-edit `(mtime_ns, size_bytes)` guard, zero LLM, zero semantic model loading). Three opt-in tiers: `catalog` (default, filenames only), `metadata` (headers only), and `structure` (full syntax graph).
- **Hardened privacy & permission isolation (verified by independent security audit & 25 regression checks)**:
  - `exclude` files are filtered before collision detection, key disambiguation, and warnings (zero collision/count oracles; `excluded_skipped` removed).
  - `catalog_only` pages never read headers or persist `page_props`, `aliases`, or `tags`.
  - `_page_visible_for_rules` enforces strict most-restrictive-wins across both `page_key` and `stem` (explicit `catalog_only_pages` and unlisted subpaths never silently upgrade via stem).
  - `resolve_target_in_index` runs an indexed O(component-size) live BFS strictly over `can_read_body` pages (zero hidden bridging or alias leaks via `exclude`/`catalog_only` pages).
  - `get_relation_index_status` and `status` filter counts against live rules (fail-closed on `rules_unreadable`); `query_unlinked_mentions` adds symlink/escape checks and masks headers, code fences, inline code, URLs, wikilinks, embeds, tags, and HTML comments.
  - Uses `Path.as_uri()` for `?mode=ro` SQLite URIs (safe with `#`, `?`, `%`, spaces) and recovers cleanly from mid-file corruption outside the lock.
- **4 new CLI subcommands (`47` total)**: `index-build`, `index-status`, `index-query`, `index-prefer`. `status` adds read-only `relation_index` summary; `read` adds read-only `alias_matches` hint on `not_found`.
- **Zero `state.db` schema change (`v11`)**: `v0.4.1` knowledge reliability invariants remain intact.
- **13,000-page synthetic benchmark** (`tests/test_v050_relation_index.py`, Windows, zero LLM/semantic): `first_build_ms=22912.3`, `noop_scan_ms=17630.0`, `single_edit_ms=17767.6` (`processed=1`), `query_alias_ms=15.83`, `query_tag_ms=5.96`, `db_mb=9.3`.
- **Tests**: Added `tests/test_v050_relation_index.py` (`25/25` checks; **`52`** synthetic suites total).

## v0.4.1 — Long-Term Knowledge Reliability & Lifecycle Hardening (schema `v11` / `FTS_INDEX_VERSION="4"`)

### Summary

- **Eliminated false stale cascades on authorization expansion**: `scan` now loads `primary_fingerprint` and distinguishes `newly_authorized_pages` (`catalog_only` → authorized), `primary_changed` (real primary-text edits or missing `primary_fingerprint` fail-safe), and `expanded_only_changed` (expanded composite fingerprint recomputed while primary text is verified unchanged). Reverse-dependency `stale` propagation runs only for real `primary_changed` edits, eliminating false cascades and cross-scan ping-pong loops.
- **Evidence-scope-aware invalidation & visibility**: `invalidate_knowledge_for_pages(..., restricted=False)` now accepts selective `primary_changed_pages` / `expanded_changed_pages` checks, never overwrites `superseded` to `stale`, and preserves `primary_only` / `independent_primary_partial_page` items whose explicit primary/supporting `source_fingerprint` still matches the page's verified `primary_fingerprint`. Shared freshness gate `_source_row_fresh_for_item` unifies `check_knowledge_visibility`, recall, L0 catalog, short-ID scoping, and superseded-link checks (zero relaxation of `exclude`, `catalog_only`, `reference`, `read_failed`, or image checks).
- **Explicit `primary_only` persistence (zero schema change)**: `ingest_l2_item` persists `evidence_scope="primary_only"` when `primary_only=True` without `independent_primary_evidence` (legacy `"full"` items are never guessed to be `primary_only`).
- **Closed stale-vector leak in semantic search**: `compute_semantic_allowed_ids` now sets `require_fresh_sources=True, allow_stale_status=False`, keeping unverified non-correction items out of semantic results.
- **Safe restore of deleted-and-restored pages**: `scan` now restores `primary_only` items when a temporarily missing file returns with verified matching `primary_fingerprint` (never restores `superseded`/`withdrawn`/`isolated` and never auto-promotes `candidate` → `active`).
- **Additive `scan` diagnostics**: Added `newly_authorized_count`, `expansion_updated_count`, and `expansion_updated_pages` (capped at 50) without breaking existing JSON fields.
- **Skill & learning guides**: Updated `LindyAssistant/SKILL.md`, `LEARNING_GUIDE.md`, and `LEARNING_GUIDE.zh-CN.md` for autonomous in-scope study planning, evidence-gap focus, contradiction/temporal preservation, and natural user-facing reporting.
- **Tests**: Added `tests/test_knowledge_reliability_v041.py` (`13/13` checks; **`51`** synthetic suites total). Zero schema change (`v11`).

## v0.4.0 — Internationalization & Global Open-Source Release (schema `v11` / `FTS_INDEX_VERSION="4"`)

### Summary

- **English-first bilingual documentation**: Added concise, idiomatic English primary `.md` docs paired with preserved Simplified Chinese `.zh-CN.md` counterparts across `docs/` and root guides, linked via consistent single-line top language switches (`[English](...) · [简体中文](...)`).
- **Terminology & sync tooling**: Established official EN/ZH terminology in [GLOSSARY-AND-I18N.md](GLOSSARY-AND-I18N.md) and added the stdlib-only bilingual documentation checker `scripts/check_i18n_docs.py` (verifies paired files, top switch links, relative links, local images, and balanced Mermaid fences).
- **Root open-source docs**: Updated `CONTRIBUTING.md` (with bilingual doc-sync checklist), `SECURITY.md`, `AGENTS.md`, `PROGRESS.md`, and `PROJECT_CHARTER.md` to crisp English aligned with `v0.4.0`, `schema v11`, `GPL-3.0-only`, and `50` synthetic test suites (`tests/test_*.py`).
- **Zero runtime schema change**: SQLite schema remains `v11` (`FTS_INDEX_VERSION="4"`); existing stores require no migration.

## v0.3.37 — Gen-2 Productization: Auto-Incremental Semantic Index, Verified Mirrors & Prompt Snooze (schema `v11` / `FTS_INDEX_VERSION="4"`)

### Summary

- **Zero-maintenance incremental semantic sync**: `recall --cards --semantic auto|on` calls `ensure_semantic_index_synced(..., max_items_per_sync=16)` before retrieval—fresh indexes short-circuit in SQLite (<2 ms, no model load), deletions/retractions clean up in pure SQLite, and additions/revisions/corrections/model switches encode incrementally. Large backlogs report `budget.semantic_sync.partial=true` and `remaining_items` without blocking FTS5.
- **Model weights separated from Git**: `.gitignore` and `scripts/privacy_check.py` block `*.onnx`/`*.gguf`/`*.safetensors`/`*.pt`/`*.pth`/`*.ckpt`/`*.part`, `.venv/`, `models/`, `runtime/`, `semantic_vectors_*.sqlite*`, and `.worker_*`.
- **Verified download sources & hardened downloads**: `MODEL_DOWNLOAD_SOURCES` includes only verified exact matches (`huggingface` official; `modelscope` 5/5 SHA-256 match and `hf-mirror` 5/5 byte match; excludes mismatched `onnx-community/bge-m3-ONNX`). `install_model` adds `--source`, retries, HTTP 206 `.part` resume, pinned SHA-256 atomic replacement, and verified-file short-circuit.
- **Polite prompt cooldown**: `status`, `resume`, and `semantic-status` return read-only `install_prompt` (default 7-day snooze; never hits the network or blocks tasks). `semantic-decline` adds `--snooze-days <N>`.
- **Open-source release polish**:
  - Fixed `recall --cards` hybrid RRF truncation order (sort by true RRF before `limit`/`max_chars`) and added gentle relative tail trimming (`anchor_score=0.65`, `max_drop=0.12`; never raises the global `0.50` floor or drops lexical hits); `--explain` tags low-score semantic-only hits as `semantic_weak`.
  - Fixed `resume --mode daily` restricted historical checkpoints exhausting the 1,800-char budget via compact markers and two-phase fair trimming favoring maps and recent revisions.
  - Clarified `semantic-status` fields (`host_deps`, `host_deps_ok`, `runtime_source`, `runtime_ready`, `runtime_note`).
  - Added official `LICENSE` (`GPL-3.0-only`) and `THIRD_PARTY_NOTICES.md`.
- **Tests**: Added `tests/test_semantic_productization.py` (`49` synthetic suites at `v0.3.37`).

## v0.3.36 — Gen-2 Retrieval Enhancements & Optional Offline Hybrid Semantic Recall (schema `v11` / `FTS_INDEX_VERSION="4"`)

### Summary

- **WP1 hardening (zero schema change)**: Removed negation/order/comparison/quantifier bigrams from `_STAGE_C_STOP_BIGRAMS`; substantive `ingest`/`correct` revisions now report `stale_cues` (`stale_count`, `knowledge_id`, `cue_refresh_recommended: true`); updated `LEARNING_GUIDE.md` to point global overviews to dynamic read-only `resume`.
- **WP4 dynamic overview, `state_token`, and single-hop relations**: Added stdlib-only `lindy_assistant/resume.py` and `resume --mode daily|deep` (`mode=ro`, zero disk scan, zero model) computing a 16-hex `state_token`. L2 `recall --compact --id` exposes `rel` single-hop relations and L1 `recall --cards` exposes `f.corr` / `f.sup_by` / `f.ss` flags across 4 structural relation types (`manual_correction`, `superseded_by`, `same_source_non_independent`, `supersedes`; does **not** cover cross-item decisive counterexamples).
- **WP2 / WP3 optional offline semantic engine & on-demand resident worker**: Added `lindy_assistant/semantic.py` and `lindy_assistant/semantic_worker.py` (core stays pure stdlib; no Caelune dependency; no implicit downloads). Supports `Xenova/bge-m3` INT8 ONNX (default) and `Xenova/multilingual-e5-base` INT8 ONNX with pinned 64-hex SHA-256 checks, `tokenizers 1.0+`/`0.x` compatibility, structure-aware chunking preserving conditions/exceptions, separate vector DB at `<cache_root>/semantic_vectors_<graph_id>.sqlite`, and permission-prefiltered FTS5 + vector RRF (`k=60`). Worker uses `AF_PIPE`/`AF_UNIX` + random `authkey` via `stdin` (POSIX state file `0o600`), no network port or daemon, 30-minute idle auto-release (`idle_minutes=0` supported), plus per-item `fact_hash` staleness filtering. Added 10 semantic CLI subcommands (total `43` CLI subcommands).
- **Tests**: Added `tests/test_gen2_wp1_wp4_semantic.py` (`48` synthetic suites).

## v0.3.35 — Phase 2: Low-Cost Cognitive Inheritance & Retrieval/Checkpoint Polish (schema `v11` / `FTS_INDEX_VERSION="4"`)

### Summary

- Exposed `r` (revision number) on `recall --cards` L1 index cards (~6 bytes/card) for cheap detection of same-count in-place edits.
- Added domain-agnostic `_STAGE_C_STOP_BIGRAMS` in `search_index.py` (long-query `n >= 7` fallback only) to curb spurious function-word bigram hits.
- Tightened `SKILL.md`, `LEARNING_GUIDE.md` (Section 10), and `CLI-REFERENCE.md` for formal-mode defaults, exact `--topic` matching, event-triggered recovery, and checkpoint field contracts.
- **Tests**: Added `tests/test_phase2_cognitive_inheritance.py` (`47` synthetic suites).

## v0.3.34 — Gen-1 Baseline (schema `v11` / `FTS_INDEX_VERSION="4"`)

### Key Capabilities & Compatibility

- **Permissions & isolation**: Five-class scope (`exclude` absolute priority), persisted rules as authorization ceiling, `mode=ro` checkpoint authorization with free-text redaction (`conn=None` fail-closed), fail-closed corrupt/missing rule handling, and runtime `is_inside_repo()` write block.
- **Governance & trust**: Dialogue and non-dialogue `ai_inference` default to `candidate`; no silent promotion; legacy unapproved `ai_inference+active` read conservatively into candidates; withdrawn/isolated entries cannot revive via revision.
- **Retrieval & layered recall**: FTS5 (`FTS_INDEX_VERSION="4"`) via derived `fts_rowid_map`, Unicode/CJK-safe acronym boundaries (e.g., `.NET`), sparse retrieval cues (`alias` / `phenomenon_cue` / `confusable`), and L0–L2 recall (`--catalog` / `--cards` / `--compact`).
- **Migration & backups**: Cross-file snapshot retries and `manifest.json` rule digests in `backup-export`; `backup-restore` rejects newer schemas, requires empty targets, and blocks unredacted Markdown when rules are unexpectedly missing.
- **Privacy hook**: Added stdlib-only `scripts/privacy_check.py` and `.githooks/pre-commit`.

### SQLite Schema Compatibility (auto-backup `.bak-v<N>` before upgrades)

| Schema | Key Addition | Compatibility Note |
|---|---|---|
| `v8` | Multi-evidence source table & optimistic locking base | Older binaries refuse to open newer schemas |
| `v9` | Tracked image SHA-256 evidence (`image_evidence`) | `v9 → v11` verified lossless on isolated copies |
| `v10` | Sparse retrieval cues (`knowledge_cues`) | Separate table; leaves fact body and `revision` intact |
| `v11` | Monotonic cue version table (`knowledge_cue_meta`) | Clearing cues never resets `cue_rev`; write-protected if missing |
