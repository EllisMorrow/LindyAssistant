[English](CLI-REFERENCE.md) · [简体中文](CLI-REFERENCE.zh-CN.md)

# CLI Reference (`v0.9.0` / schema `v11` / `REL_INDEX_VERSION=1`)

Structured research is disabled by default. The extension reference documents `structured-status`, `structured-config`, `structured-capture`, `structured-research`, `structured-evidence`, `structured-refresh`, `structured-cache` and `structured-backup`. [Structured research guide](STRUCTURED-RESEARCH.md)

Truncated queries return `truncated: true` and withhold incomplete statistics. Positive-only criteria return `match_ratio`. Add `negative_values` to return a classified `success_rate`.

> All flags and JSON keys below are verified against `lindy_assistant/__main__.py` and `python LindyAssistant/run_lindy.py <cmd> --help`.  
> **Quick synthetic demo**: `python scripts/demo.py [--json]` (stdlib only, uses `examples/demo_garden/` and an auto-cleaned temp dir).  
> **Global flags**: Most subcommands accept `--data-root <DIR>`, `--trial` (isolates to `<APPDATA>/LindyAssistant-Trial`), and `--json`. Any subcommand also accepts the global language flag **`--lang {en,zh-CN}`** (or `LINDY_LANG`; defaults to `en` when locale is non-Chinese; **never** changes JSON field names, enum values, IDs, or error codes).  
> **Standard invocation**: `python "<SKILL_DIR>/run_lindy.py" <cmd> ...` (quote paths containing spaces or non-ASCII characters).

## Command Overview (48 Subcommands)

| Group | Subcommands | Local Writes |
|---|---|---|
| Environment & Diagnostics | `status`, `doctor`, `tine-doctor` | **Zero writes** (uninitialized dirs return `initialized: false` and `env_state`) |
| Graph Management | `graph-list`, `graph-add`, `graph-default`, `graph-remove`, `graph-relocate` | `graph-list`: **zero writes**; others write `graphs.json` (`graph-add` also initializes `instance.json`) |
| External Tools | `tool-status`, `tool-set`, `tool-locate`, `qkv-search` | `tool-status`/`tool-locate`/`qkv-search`: **zero writes**; `tool-set` writes `config.json` |
| Scope & Permissions | `rules-set`, `rules-show` | `rules-show`: **zero writes**; `rules-set` saves rules and isolates/redacts derived Markdown |
| Scan & Read | `scan`, `discover`, `read`, `read-batch`, `image-hash` | `scan`/`discover` open/create SQLite & cache; `read`/`read-batch` write cache on miss; `image-hash`: zero writes |
| Knowledge & Retrieval | `ingest`, `correct`, `retract`, `recall`, `resume`, `cue-set`, `cue-list`, `index-rebuild` | `ingest`/`correct`/`retract`/`cue-set`/`index-rebuild` write SQLite (and derived views); `recall`/`resume`/`cue-list` **never create a missing DB** |
| Local Relation Index (`v0.5.0` / `v0.5.1`) | `index-auth`, `index-build`, `index-status`, `index-query`, `index-prefer` | `index-status`/`index-query --read-only`: **zero writes**; `index-auth` updates decoupled indexing authorization in `config.json` (and strips/purges cache on `--mode catalog`/`--revoke`/`--purge`); `index-build` writes derived `<CACHE_ROOT>/relations_<graph_id>.sqlite`; `index-prefer` writes `config.json` |
| Optional Offline Semantic | `semantic-status`, `semantic-decline`, `semantic-install`, `semantic-import`, `semantic-verify`, `semantic-switch`, `semantic-rebuild`, `semantic-remove`, `semantic-idle`, `semantic-unload` | `semantic-status`/`semantic-verify`: **zero writes** (never spawn worker or reset idle timer); others update config, model dir, vector DB, or unload worker |
| Task Checkpoints | `task-save`, `task-list`, `task-show` | `task-list`/`task-show`: **zero writes** (`task-list` verifies rules via `mode=ro` and redacts restricted free text); `task-save` writes checkpoint |
| Backup & Restore | `backup-export`, `backup-verify`, `backup-restore` | `backup-verify`: zero writes; others write archive or empty target directory |

---

## 1. Environment & Diagnostics

### `status` / `doctor`
- **Flags**: `[--data-root DIR] [--trial] [--deep] [--json]`
- **Purpose**: Read-only check returning `initialized`, `env_state` (`missing_dir` / `empty_dir` / `config_only_no_db` / `db_corrupt` / `unverified_restore` / `initialized`), `version`, `schema_version`, `instance_id`, `env_mode`, `data_root`, `cache_root`, default graph, tool status, and (when a default graph exists) read-only `relation_index` summary (`exists`, `status`, `index_mode`, `total_indexed_pages`, `needs_rebuild`). `doctor` adds workflow health and Skill presence; `--deep` probes external tool runtimes read-only. Returns `ok: false` (`rc=2`) on `db_corrupt`.
- **Example**: `python LindyAssistant/run_lindy.py --lang en doctor --trial --json`

### `tine-doctor`
- **Flags**: `--tine-exe <EXE> --graph <DIR> [--json]`
- **Purpose**: Read-only Tine Beta CLI probe for a graph (zero local DB/dir writes).
- **Note**: `tine_cli_timeout_possible_serve_handle_inheritance` means the desktop app's handle inheritance timed out `doctor`, though `page show` may still work.

---

## 2. Graph Management

### `graph-list`
- **Flags**: `[--discover] [--probe-caelune] [--data-root DIR] [--trial] [--json]`
- **Purpose**: List registered graphs (`graph_id`, `available`, `binding_verified`). `--discover` checks known configs only (no full-disk scan); `--probe-caelune` calls Caelune's read-only CLI (slower cold start).

### `graph-add`
- **Flags**: `--path <DIR> [--name NAME] [--alias A1 A2 ...] [--default] [--data-root DIR] [--trial] [--json]`
- **Purpose**: Register a note graph in `<DATA_ROOT>/graphs.json` with a structural signature. Refuses to overwrite an unverified graph signature.

### `graph-default` / `graph-remove`
- **Flags**: `--name <NAME> [--data-root DIR] [--trial] [--json]`
- **Purpose**: Switch the default graph or remove its registry entry (**never** deletes raw notes or SQLite history).

### `graph-relocate`
- **Flags**: `--name <NAME> --path <NEW_DIR> [--force] [--data-root DIR] [--trial] [--json]`
- **Purpose**: Rebind a moved graph or clear `binding_verified: false` after `backup-restore`, preserving `graph_id`, knowledge, and corrections.
- **Verification**: Combines order-invariant Bottom-k signature (`v2_bottom_k_jaccard`; auto-upgrades legacy `v1_legacy_containment_count_ratio`), authorized `primary_fingerprint`, block UUIDs, and original-directory existence (never reads `exclude`/`catalog_only`). Returns `signature_mode`.
- **Key statuses**: `identity_mismatch`, `confirmation_required`. **Only pass `--force` after the user explicitly verifies it is the same graph.**

---

## 3. External Tools

### `tool-status` / `tool-locate` / `tool-set`
- `tool-status [--deep] [--data-root DIR] [--trial] [--json]` — layered reporting: `configured` / `path_exists` / `executable` / `functional`.
- `tool-locate --tool {tine,caelune,lindy_engine,quickkv} [--data-root DIR] [--trial] [--json]` — checks known locations and `PATH` (no full-disk scan, zero writes).
- `tool-set --tool {tine,caelune,lindy_engine,quickkv} --path <PATH> [--data-root DIR] [--trial] [--json]` — updates `<DATA_ROOT>/config.json` only; never modifies external tools.

### `qkv-search`
- **Flags**: `--query <Q> [--limit N] [--quickkv-data-root DIR] [--mode {auto,ipc,offline}] [--data-root DIR] [--trial] [--json]`
- **Purpose**: Read-only QuickKV CLI lookup (`QKV_READ_ONLY=1`). Honors `--quickkv-data-root` / `--mode` or `structured_research/config.json` isolation settings and fails closed on invalid/missing/mismatched roots (never silently falls back to the active desktop instance). Returns `quickkv_unavailable` when unconfigured.

---

## 4. Scope & Permissions

### `rules-set` / `rules-show`
- `rules-set --rules <RULES_JSON_FILE> [--graph G] [--data-root DIR] [--trial] [--json]` — persists graph rules to `<DATA_ROOT>/rules/<graph_id>.json`. Combined with CLI `--rules` via **most-restrictive-wins** merge. Revoking access immediately isolates affected items and redacts derived Markdown (preserves manual corrections; relaxing rules never auto-revives isolated items).
- `rules-show [--graph G] [--data-root DIR] [--trial] [--json]` — read-only display of persisted rules (returns `initialized: false` and `env_state` if uninitialized).

---

## 5. Scanning, Discovery & Reading

### `scan`
- **Flags**: `[--graph G] [--rules JSON] [--force-recheck] [--recheck-images] [--preview] [--details] [--data-root DIR] [--trial] [--json]`
- **Purpose**: Recursively indexes `pages/`, `journals/`, and optional custom dirs using unified `admission.py` rules (skips internal/sync/OS dirs, Logseq/Tine internal dirs, dot-dirs/dot-files below vault root, symlinks/junctions, and cloud placeholders; flags binary-disguised `.md`). `--preview [--details]` runs a strictly read-only admission health check (zero DB/cache writes, zero `exclude` leaks). Also incrementally updates `catalog_state`, `block_index`, `dependencies`, `unresolved_refs`, and the `version=2` `PageIndex` cache (`admission_hash`). Temporarily missing non-excluded pages mark non-correction items `stale` (corrections remain preserved). While **≥ 50% of non-excluded body pages are missing and total ≥ 5** (excluding `catalog_only` and `exclude`), `scan` keeps returning `rc=3`, `status="partial"`, and `mass_missing_detected`. Default `scan` runs a `stat()` pre-check on tracked `image_evidence` (hashing only on change); `--recheck-images` forces SHA-256 recomputation across all tracked images (deduplicated).

### `image-hash`
- **Flags**: `--page <PAGE> --path <REL_OR_LINK_TARGET> [--graph G] [--rules JSON] [--data-root DIR] [--trial] [--json]`
- **Purpose**: Read-only SHA-256 for an image referenced by an authorized page (supports file-relative paths, Logseq `../assets/...`, and graph-root-relative paths; rejects `image_path_ambiguous`, external URLs, absolute paths, escapes, symlinks/junctions, and non-image extensions). Returns `{relative_path, size_bytes, mtime_ns, content_hash, verified_at}`. Hashing does not imply visual inspection.

### `discover`
- **Flags**: `--core <P1> [P2 ...] [--graph G] [--rules JSON] [--max-candidates N] [--data-root DIR] [--trial] [--json]`
- **Purpose**: Finds related candidate pages starting from core notes (never echoes `exclude` pages).

### `read`
- **Flags**: `--page <PAGE> [--graph G] [--rules JSON] [--reader {auto,markdown,tine}] [--tine-exe EXE] [--no-expand] [--outline] [--fresh-index] [--read-only] [--offset N] [--limit-chars N] [--compact] [--data-root DIR] [--trial] [--json]`
- **Notes**:
  - `--reader auto` uses fast local Markdown for unique hits and falls back to Tine when needed.
  - `ambiguous` collisions refuse silent reads in both `auto` and `tine` modes.
  - `--offset` / `--limit-chars` **require** `--no-expand`; default preserves exact char slicing (`chunk.next_offset`), and adding `--compact` switches to **boundary-safe Markdown slicing** (preserving code fences and tables).
  - When referenced local images exist in `image_evidence`, emits live `image_status` (`verified_unchanged` / `changed_recheck` / `unverified` / `missing`; zero vision calls).
  - `--compact` omits empty default arrays and boilerplate reader/cache labels.
  - When a page returns `not_found` and a local relation index exists, read-only `alias_matches` hints suggest authorized matching owner pages (never auto-reads or leaks `exclude` / `catalog_only` targets).

### `read-batch`
- **Flags**: `--pages <P1> [P2 ...] [--graph G] [--rules JSON] [--mode {raw,overview,focused,deep,incremental}] [--query Q] [--goal TEXT] [--force-full] [--coverage-status] [--expand] [--resolve-aliases] [--discover-depth {0,1}] [--max-pages N] [--max-chars N] [--cursor C] [--compact] [--read-only] [--no-expand] [--outline] [--fresh-index] [--data-root DIR] [--trial] [--json]`
- **Purpose**: Default `--mode raw` stays 100% legacy compatible. Opt-in smart modes (`overview`, `focused`, `deep`, `incremental`) run unified pure-stdlib research prep: alias deduplication (`also_requested_as`, never widening body access), once-per-UUID `shared_blocks` expansion (with `usage_contexts` parent snippets), live `image_status` (plus `reverify_image_relation` when text changes around an unchanged image), `skip_warning` on cached skips lacking distilled knowledge, `recheck_required`/`sensitive_signals` on edits touching negations/conditions/numbers/dates, `--goal` hash change re-reads, `--force-full`, read-only `--coverage-status`, boundary-safe `--max-chars`/`--cursor` pagination, and a **hash-only** rebuildable coverage cache (`<CACHE_ROOT>/read_coverage_<graph_id>.json`; zero raw note text stored, revoked pages pruned immediately). `--read-only` disables coverage cache writes and auto-refresh.
- **Note on `resume` & `index-query`**: `resume --mode daily --with-handoff [--query Q]` bundles `env` + `resume` + latest `active_task` + optional recall in one read-only call; `index-query --compact` strips verbose empty defaults while preserving resolution/permission/match details.

---

## 6. Knowledge Ingestion, Revision & Retraction

### `ingest`
- **Flags**:
  - Required: `--topic`, `--title`, `--content`, `--kind`, and **either `--source-page` or `--dialogue-source`**
  - Native dialogue memory: `--dialogue-source`, `--dialogue-basis {user_statement,user_approved,ai_inference,joint_conclusion}`, `--dialogue-context <TEXT>` (stored with `source_page="__dialogue__"`; forbids `--source-block-id` / `--image-evidence-*`; filters secret patterns; `ai_inference` accepts only `candidate` / `ai_inference` kinds)
  - Location & freshness: `--source-block-id`, `--source-fp`
  - Multi-evidence: `--evidence-json <JSON>` or `--evidence-file <PATH>` (prefer file to avoid escaping issues); `--image-evidence-json <JSON>` or `--image-evidence-file <PATH>` (must carry `sha256`; omitted preserves existing values, `"[]"` clears)
  - Revision: `--revise-id <FULL_ID>`, `--expected-rev <N>`
  - Superseding & structure: `--supersedes-id`, `--conditions [...]`, `--exceptions [...]`, `--unverified-notes [...]`
  - Authorization: `--user-approved`, `--primary-only`, `--independent-primary-evidence`, `--agent <CLIENT>`, `--graph`, `--rules`
  - Optional sparse retrieval cues: `--alias-cues [...]`, `--phenomenon-cues [...]`, `--confusable-cues [...]` (do not bump fact `revision`)
- **Allowed `kind` values**: `experience`, `historical_view`, `case`, `external_reference`, `ai_inference`, `candidate`, and `user_principle` (requires `--user-approved`). `manual_correction` is forbidden via `ingest`.
- **Key guarantees**:
  - **Independent primary-only candidate**: Only `--kind candidate --primary-only --independent-primary-evidence` may be ingested from `partial`/`truncated` pages with unexpanded unknown refs/images; known restricted dependencies and expand markers remain blocked.
  - **Evidence roles**: `supporting`, `condition`, `exception`, `case` (forbids `primary`/`embedded`/`referenced`). Same graph only; conflicting roles on the same `(page, block_id)` are rejected atomically.
  - **Revisions**: Always require the **full 36-char `knowledge_id`** plus latest `--expected-rev <N>`. Omitted fields/evidence are preserved and re-verified; pass `--evidence-json "[]"` to clear supporting evidence; topic changes repaint and clean up the old topic Markdown.
- **Common error codes**: `source_changed_on_disk_rescan_required`, `source_missing_or_moved_rescan_required`, `source_ambiguous_rescan_required`, `source_block_id_invalid`, `source_block_missing_on_disk_rescan_required`, `duplicate_evidence_source_role_conflict`, `evidence_conflict_use_revise_id`, `expected_rev_required_for_revision`, `revision_conflict`, `revise_requires_full_id`, `ambiguous_revise_id_use_full_id`, `revise_target_not_found`, `revise_target_isolated`, `primary_changed_explicit_evidence_required`, `protected_by_manual_correction`, `cross_graph_evidence_forbidden`.

### `correct`
- **Flags**: `--topic`, `--title`, `--content`, `--source-page | --dialogue-source`, `[--evidence-json | --evidence-file]`, `[--supersedes-id]`, `[--revise-id <FULL_ID>]`, `[--expected-rev N]`, `[--conditional]`, `[--conditions ...]`, `[--exceptions ...]`, `[--agent]`, `[--graph]`, `[--rules]`
- **Purpose**: Record an explicit user manual correction. New corrections don't require `--expected-rev`; revising an existing correction requires full ID + `--expected-rev`, preserves omitted fields/evidence, and refuses to revive `isolated` corrections. `--supersedes-id` only supersedes `active`/`candidate` items (never `isolated`).

### `retract`
- **Flags**: `--id <FULL_ID> --expected-rev <N> [--reason <TEXT>] [--graph G] [--rules JSON] [--agent CLIENT] [--data-root DIR] [--trial] [--json]`
- **Purpose**: Non-destructively marks an active/candidate/correction item `status='withdrawn'` (requires full 36-char ID + matching `--expected-rev`). Immediately hides it from `recall` and derived topic Markdown. `withdrawn` is terminal: revisions return `revise_target_withdrawn`, exact duplicate re-ingestion returns `previously_withdrawn_do_not_auto_recreate:<ID>`, and scans/rule changes never revive it.

---

## 7. Retrieval & Dynamic Overview

### `recall`
- **Flags**: `[--graph G] [--rules JSON] [--topic T] [--query Q] [--queries Q1 Q2 ...] [--limit 20] [--max-chars N] [--include-candidates | --candidates-only | --formal-only] [--catalog | --cards | --compact | --nav [--brief]] [--with-context [--max-neighbors 5] [--max-context-chars 1600]] [--trace-chain [--max-hops 10]] [--include-superseded] [--explain] [--semantic {auto,on,off}] [--layer|--layers map judgment case] [--prefer-layer {map,judgment,case}] [--exclude-ids ID...] [--id|--ids ID_OR_PREFIX...] [--alias-file JSON] [--data-root DIR] [--trial] [--json]`
- `--brief` (with `--nav`): Returns an ultra-compact domain knowledge map plus user-stated thinking anchors (excludes AI candidate inferences and noisy DB counts).
- `--with-context [--max-neighbors 5] [--max-context-chars 1600]` (on `--id` expansion): Attaches longitudinal parent context (`parent_line_no` for Logseq/Tine or `heading_path` for Markdown), up to `N` live-authorized 1-hop neighbors (adaptive hub-filtered; deduplicated across items; includes directional `concept_links` with `rel_view`), and compact `evo` hints. Tracks `base_chars`, `context_chars`, `returned_chars_total`, `context_truncated`, and `context_deduped_neighbors` inside `budget`. Safe fallback when `relations_*.sqlite` is absent or corrupt.
- `link-set --from <FULL_ID> --to <PAGE_OR_FULL_ID> [--role related] [--basis user_confirmed] [--note "..."]` / `link-list --id <FULL_ID>` / `link-remove --from <FULL_ID> --to <PAGE_OR_FULL_ID>`: Manage optional cross-source concept links in `<data_root>/concept_links/<graph_id>.json` (zero DB schema bump; included in `backup-*`; refuses silent overwrite on corrupt or mismatched `graph_id`; live permission checks on both endpoints; rejects secrets and self-links).
- `priority-discover [--max-items 300]`: On-demand read-only scan of authorized primary knowledge blocks to surface repeated unconfirmed candidate markers/tags (`candidate_unconfirmed`; never writes `config.json` or assigns permanent weights).
- **Topic navigation, evolution chains & superseded history**:
  - `--nav` (alias `--overview`, standalone with `--topic <T>`, default `max_chars=2800`): Read-only semantic experience series (evolution families with branch counts, `map` anchors, same-source groups, standalone items; omits `gist` when identical to `label` and uses `st` consistently), authorized 1-hop `related_topics`, and topic-scoped 3-layer learning boundary (`evidence`, `gaps` including real `checkpoint_pending_overlap`, `understanding: unverified_by_program`). Never scans unrelated topics, never leaks `exclude` counts/bools/names, and adds sidecar `structured_evidence` only when `structured_research` is enabled for this graph.
  - `--trace-chain [--max-hops 10]`: On `--id` expansion, attaches bounded live-permission-filtered `supersedes_id` evolution chains (`queried: true`, `chain_tail: true`, `earlier`, `later`, `branches`, `date_basis: record_updated_not_event_time`). Stops silently at restricted nodes; flags `chain_truncated: true` only on real hop/node/char limits among authorized nodes.
  - `--include-superseded`: Returns authorized `status='superseded'` historical items in a separate read-only `superseded` partition (`history_role: superseded_not_current`); never mixes into active `items` or revives them.
- **Progressive layered recall**:
  - `--catalog` (L0 minimal catalog, default `max_chars=1200`): Deterministic SQL aggregation (no LLM, no body loading, `mode=ro` compatible). Includes candidates by default for awareness; use `--formal-only`, `--candidates-only`, or `--topic <T>` (mutually exclusive). Incompatible flags return `rc=2`. Reports exact final CLI JSON length in `budget.returned_chars`, payload size in `budget.payload_chars`, and `min_budget_for_empty` when `budget_too_small`.
  - `--cards` (L1 low-cost index cards, default `max_chars=2000`): Reuses `--compact` ranking, formal-first ordering, live permission checks, and exact budget control. Returns unique short `id`, `k`/`st`, `r` (revision), `tp`, `t`, `ly`, and compact flags `f` (`cond`/`exc`/`img`/`src`/`sup`, plus permission-filtered 1-hop flags `corr`/`sup_by`/`ss`) — **no truncated body snippets** (to avoid cutting off negations/conditions). Marks `role: "index_cards_expand_before_deciding"`. When optional offline semantic search is ready and `--semantic` is `auto` or `on`, runs **auto incremental sync** (zero model load when fresh) and fuses with FTS5 via RRF (`k=60`), returning `semantic_status` (e.g., `hybrid_rrf`, `not_installed`).
  - L2 expansion: `recall --compact --include-candidates --id <ID1> <ID2> ...` (adds permission-filtered 1-hop `rel`: `manual_correction`, `superseded_by`, `same_source_non_independent`, `supersedes`).
  - L3 verification: reuse `read`, `read-batch`, `image-hash`, `cue-list`.
- **Key behaviors**:
  - **Partitioning**: Default `recall` excludes candidates. Use `--include-candidates` (separate `items` and `candidates` arrays) or `--candidates-only`.
  - **Exact topic match**: `--topic <T>` is exact-match; use `--query` for partial matching.
  - **Budgets & omissions**: `budget.omission_reason` is one of `none`, `no_match`, `budget`, `limit`, `budget_and_limit`, `budget_too_small`. Also reports `omitted_by_layer`, `omitted_critical`, `omitted_with_exceptions`, and `suggest_expand`. Under `--include-candidates`, formal and candidate pools are capped independently (`matched_count_is_lower_bound`, `candidate_pool_capped`, `formal_pool_capped`). Soft diversity backfills only the safe tail (`pos >= max(1, len(sel_idx) // 2)`).
  - **Honesty note**: `recall` never modifies knowledge facts, though it may refresh the derivable `knowledge_fts` index (and, when semantic mode is enabled, the derived `<CACHE_ROOT>/semantic_vectors_<graph_id>.sqlite`).
  - **Short IDs, aliases & explain**: `--compact` computes unique authorized short prefixes (≥ 8 chars); `--id` accepts short prefixes or full UUIDs (`ambiguous_id` on collision). `--alias-file` overrides `query_aliases` in `<DATA_ROOT>/config.json` (flat or scoped `{"global": [...], "topics": {...}}`, single-hop non-recursive). Pass `--explain` to include `why` (`dir`/`alias`/`phen`) and `cf` (confusable hints).

### `resume`
- **Flags**: `[--mode {daily,deep}] [--max-chars N] [--graph G] [--rules JSON] [--data-root DIR] [--trial] [--json]`
- **Purpose**: Strictly read-only (`mode=ro`, zero disk scan, zero model load) dynamic overview returning a permission-safe 16-hex `state_token` (detects same-count in-place revisions, swaps, and retractions) plus authorized topic/principle/correction/checkpoint summaries. Defaults: `daily` = `1800` chars, `deep` = `5000` chars.

### `cue-set`
- **Flags**: `--id <FULL_ID> [--expected-cue-rev N] [--alias ...] [--phenomenon ...] [--confusable ...] [--graph G] [--rules JSON] [--agent CLIENT] [--data-root DIR] [--trial] [--json]`
- **Purpose**: Maintains sparse retrieval cues independently of fact `revision` (`knowledge_cue_meta` holds monotonic `cue_rev`). Enforces live permission checks, rejects `withdrawn`/`isolated`/`superseded`/`stale`/`read_failed`/cross-graph targets, `rules_unreadable`, `cue_meta_unavailable_restore_from_backup`, overly long/generic terms, and secret-like strings. When inline cues fail after a fact save in `ingest`/`correct`, returns `rc=3` with `ok=false`, `partial=true`, `fact_saved=true`, and `next_action` (use `cue-set`; do not re-submit the fact).

### `cue-list`
- **Flags**: `--id <FULL_ID> [--include-stale] [--graph G] [--rules JSON] [--data-root DIR] [--trial] [--json]`
- **Purpose**: Read-only cue inspection gated by live permissions. Returns top-level `cue_rev` (or `cue_rev: null`, `cue_meta_status: "unavailable"` if metadata is missing). `withdrawn`/`isolated`/revoked/cross-graph/corrupt-rule targets are always rejected without leaking metadata even with `--include-stale` (which applies only to still-authorized stale/superseded entries).

### `index-rebuild`
- **Flags**: `[--graph G] [--data-root DIR] [--trial] [--json]`
- **Purpose**: Rebuilds the derivable FTS5 index `knowledge_fts` purely from SQLite `knowledge_items` / `knowledge_sources` (skips `withdrawn` and `isolated`).

### Local Relation Index (`v0.5.0` / `v0.5.1`, `REL_INDEX_VERSION=1`, Zero LLM / Zero Semantic Model)

- `index-auth [--graph G] [--show] [--mode {catalog,metadata,structure}] [--allow-non-excluded-index] [--expose-metadata | --hide-metadata] [--revoke] [--purge] [--rebuild] [--vault-format FMT] [--cooldown-seconds N] [--data-root DIR] [--trial] [--json]` — Manages independent, opt-in relation-index authorization (all new grants default to `false`). Strictly separates local indexing of default-unlisted non-excluded pages from AI body-reading permission (`ScopeRules`), never overrides `exclude` or explicit `catalog_only_pages`, fails closed on `rules_unreadable`, strips & `VACUUM`s the derived DB on `--revoke` / `--mode catalog`, and deletes cache files under lock on `--purge`.
- `index-build [--graph G] [--mode {catalog,metadata,structure}] [--vault-format {auto,logseq_file,logseq_db,tine,obsidian,markdown,mixed}] [--force-recheck] [--full-rebuild] [--set-mode] [--data-root DIR] [--trial] [--json]` — Incrementally builds the rebuildable SQLite relation index at `<CACHE_ROOT>/relations_<graph_id>.sqlite` using `os.scandir` cached stats and compiled O(1) rule lookups (no-op fast-path skips global rebuilds).
- `index-status [--graph G] [--data-root DIR] [--trial] [--json]` — Strictly read-only status of `<CACHE_ROOT>/relations_<graph_id>.sqlite` (`policy`, `freshness`, `body_authorized_pages`, `discovery_indexed_pages`, `catalog_only_pages`, live-filtered counts).
- `index-query [--graph G] [--read-only] [--target <NAME_OR_ALIAS>] [--tag <TAG> [--include-children]] [--mentions <TERM>] [--insights] [--context --page <PAGE> [--line N | --block-id ID]] [--include-backlinks] [--include-neighbors] [--max-chars 1800] [--limit 30] [--rules JSON] [--data-root DIR] [--trial] [--json]` — Enforces live persisted rules and decoupled discovery policy (no snippets, heading anchors, or custom props for `body_allowed=false` pages; `insights.unresolved_refs` omits unauthorized/excluded targets). Cooldown-aware auto-refresh runs unless `--read-only` or CLI `--rules` narrowing is passed.
- `index-prefer [--graph G] [--alias <A> --page <P>] [--clear] [--list] [--data-root DIR] [--trial] [--json]` — Lists, sets, or clears explicit disambiguation preferences for colliding aliases in `config.json`.

---

## 8. Optional Offline Semantic Commands

- `semantic-status [--graph G] [--data-root DIR] [--trial] [--json]` — Strictly read-only status (never spawns worker, resets idle timer, or accesses network). Reports `semantic_status`, `enabled`, `active_model`, `idle_minutes`, `worker`, `model_root`, `installed_models`, `deps`, `deps_ok`, `host_deps`, `host_deps_ok`, `runtime_source` (`"isolated_venv"` / `"host_python"` / `"missing"`), `runtime_ready`, `runtime_note`, `runtime_python`, `prompt_dismissed`, `install_prompt`, `download_sources`, `source_audit_note`, `vector_chunk_count`, `indexed_model`, and `available_models`.
- `semantic-decline [--snooze-days N | --reset] [--data-root DIR] [--trial] [--json]` — Dismiss permanently, snooze the install prompt for `N` days (`--snooze-days`; default cooldown is 7 days), or `--reset` to re-enable prompts.
- `semantic-install --model {bge-m3,multilingual-e5-base} [--source {huggingface,modelscope,hf-mirror}] --approve-download [--data-root DIR] [--trial] [--json]` — Downloads from a verified source **only after explicit user consent** (supports retries, HTTP 206 `.part` resume, pinned SHA-256 verification, and atomic install; skips re-download when already verified).
- `semantic-import --model {bge-m3,multilingual-e5-base} --from-dir <DIR> [--data-root DIR] [--trial] [--json]` — Offline import from a local directory with exact size & SHA-256 verification.
- `semantic-verify --model {bge-m3,multilingual-e5-base} [--data-root DIR] [--trial] [--json]` — Read-only integrity verification of installed model files.
- `semantic-switch --model {bge-m3,multilingual-e5-base} [--disable] [--data-root DIR] [--trial] [--json]` — Switches active model or disables semantic search (auto-unloads previous worker).
- `semantic-rebuild [--graph G] [--full] [--data-root DIR] [--trial] [--json]` — Manual incremental sync or full rebuild of `<CACHE_ROOT>/semantic_vectors_<graph_id>.sqlite` (**normally unnecessary**: `recall --cards` auto-syncs incrementally before search).
- `semantic-remove --model {bge-m3,multilingual-e5-base} [--data-root DIR] [--trial] [--json]` — Removes an installed model and disables it if active.
- `semantic-idle --minutes <N> [--data-root DIR] [--trial] [--json]` — Sets worker idle auto-release timeout (default `30`; `0` disables residency and releases immediately after each call).
- `semantic-unload [--model <ID>] [--data-root DIR] [--trial] [--json]` — Immediately unloads the resident worker and frees model memory.

---

## 9. Task Checkpoints & Deep Study Frontier

- `study-frontier [--topic <T>] [--pages <P...>] [--goal <G>] [--task-id <ID>] [--max-hops 8] [--include-mentions] [--limit 8] [--offset 0] [--max-chars 1400] [--check] [--graph G] [--rules JSON] [--data-root DIR] [--trial] [--json]` — Strictly read-only (`mode=ro`, never initializes dirs/DBs) multi-hop deep study frontier with 4-facet discovery + plain Markdown fallback, `nav_entry` pass-through, `__dialogue__` integration, and pagination. Reports explicit truncation boundaries (`stop_reasons`: `depth_cap|branch_cap|visit_cap|hub_throttled|output_budget|pagination_has_more`, plus authorized `boundary_pages` for staged continuation beyond single-call `max_hops=15`). Add `--check` before claiming study completion (`can_claim_complete`, `discovered_authorized_pages` [compat alias `visited_authorized_pages` — reachable, not necessarily read], `gaps.case_evidence_status`: `linked|partial|keyword_hint_only|unknown|not_required`, `understanding: "unverified_by_program"`). `read-batch --discover-depth` now accepts `{0,1,2,3}` (default `0`).
- `task-save --task-id <ID> [--graph G] [--goal] [--topic] [--status] [--agent] [--completed ...] [--pending ...] [--knowledge-ids ...] [--open-questions ...] [--constraints ...] [--next-step] [--study-stage-json JSON] [--frontier-remaining ...] [--pause-reason TEXT] [--expected-rev N] [--data-root DIR] [--trial] [--json]` — Updating an existing checkpoint requires `--expected-rev`. Put only real graph page names in `--completed`/`--pending`; put notes, questions, and proposed scope requests in `--open-questions` or `--next-step` (otherwise non-allowlisted strings can trigger `restricted_free_text` redaction). Immediate `task-save` responses also apply live visibility redaction so restricted names are never echoed. Optional `--study-stage-json` / `--frontier-remaining` / `--pause-reason` persist cross-window deep-study state (rejects unknown stage enums; newly completed pages automatically prune matching retained `pending_pages`/`frontier_remaining`; `--status completed` clears retained `pause_reason` unless explicitly set; pass empty `--pending` / `--frontier-remaining` or `--pause-reason ""` to clear explicitly).
- `task-list [--graph G] [--data-root DIR] [--trial] [--json]` — Lists checkpoint summaries (read-only; redacts restricted free text when rules fail or references hit excluded pages).
- `task-show --task-id <ID> [--graph G] [--data-root DIR] [--trial] [--json]` — Shows checkpoint details and `stale_sources` (hides `exclude` page names).

---

## 10. Backup & Migration

- `backup-export --out <ZIP> [--include-query-aliases] [--include-user-tools] [--data-root DIR] [--trial] [--json]` — Exports a WAL-safe snapshot ZIP + SHA-256 manifest (`v1` compatible). Excludes `config.json`, `USER_TOOLS.md`, caches, logs, and raw notes/attachments by default. `--include-query-aliases` exports only `query_aliases` (no local paths or secrets); `--include-user-tools` runs secret-pattern checks first and refuses to export if anything looks like a credential (never echoes the secret value).
- `backup-verify --archive <ZIP> [--json]` — Offline integrity, SHA-256, and schema compatibility check (zero writes).
- `backup-restore --archive <ZIP> --target-data-root <EMPTY_DIR> [--json]` — Restores **only into a new empty directory** (legacy `--force` is deprecated/ignored). Marks all restored graphs `binding_verified: false` until verified via `graph-relocate`. Imported `query_aliases` write a minimal alias-only `config.json`; imported `USER_TOOLS.md` is staged as `USER_TOOLS.imported.md` for manual review (never auto-enabled).

---

## 11. Multi-Vault Isolation & Optional Local LLM (`v0.13.0`)

- Global guard flags (may appear anywhere before/after subcommand): `--vault <ALIAS>` (implies `--no-create`; conflicts with `--data-root`), `--expect-instance <ID>` (env `LINDY_EXPECT_INSTANCE`), `--no-create`, `--session-readonly` (env `LINDY_SESSION_RO`). Process-level `LINDY_DATA_ROOT` applies when neither `--data-root` nor `--trial` is passed.
- `vault-list [--json]` · `vault-show [--data-root DIR] [--trial] [--json]` — Read-only vault registry and active instance check (never modifies `bootstrap.json`).
- `vault-add --alias <A> --path <DIR> [--json]` · `vault-remove --alias <A> [--json]` — Register/remove lightweight aliases in `vaults.json` (never deletes user data; rejects raw note graph dirs and `cache_root` collisions).
- `vault-init --path <DIR> [--alias <A>] [--json]` — Explicitly initializes a fresh isolated store (refuses existing `instance.json` or `state.db`, repo paths, raw note graph dirs, and colliding `cache_root`).
- `read ... [--all-warnings]` — Under `--compact` expanded reads, repetitive warnings fold into `warnings_summary`; pass `--all-warnings` for raw output. Missing files with authorized `refs.target_norm` backlinks return `status: "virtual_concept"`. `--outline` reports `unexpanded_block_refs_count` and `collapsed_blocks_count`.
- `llm-status | llm-configure --base-url <LOOPBACK_URL> --model <M> [--api-key-env <ENV>] [--timeout 45] [--max-tokens 2048] [--mode off|on_demand|smart] [--enable] | llm-mode --mode off|on_demand|smart | llm-enable | llm-disable | llm-remove | llm-probe | llm-rerank --query <Q> --candidates-json/--candidates-file [--offset N --batch-size 50 --max-batches 4] | llm-classify --candidates-json/--candidates-file [--offset N --batch-size 50 --max-batches 4]` — Optional, default-OFF, loopback-only OpenAI-compatible helper with bounded batching (zero silent truncation) and per-instance circuit breaker. Stores only `api_key_env` (never raw keys); `llm-configure`/`mode`/`enable`/`disable`/`remove` are blocked under `--session-readonly`.
- `recall ... [--local-filter off|auto|on]` — End-to-end in-process filtering over already-authorized candidates (`auto` triggers only in `smart` mode when pool >= 5 and total chars >= 600 — a simple size heuristic, not task-complexity understanding; protects `manual_correction` items; host AI never receives unselected candidate bodies). Reports `retrieval_mode` (`basic|semantic_only|llm_only|dual_model`).
- `read --block-id <UUID> [--page <P>]` — Directly reads an authorized block UUID and its subtree (useful after `expansion_budget_exceeded`).
- `index-query --target <NAME> [--offset N --limit M]` — Cursor-based pagination for virtual concept backlinks past large excluded blocks.
- `status [--graph G]` · `status --summary [--graph G]` · `dashboard [--out <PATH>] [--with-memory] [--open] [--deep] [--text] [--clean-snapshots [--dry-run]]` · `memory [--graph G] [--out <PATH>] [--open] [--topic T] [--status S] [--query Q] [--before-cursor C] [--max-items 2000] [--clean-snapshots [--dry-run]]` · `runtime-calls [--limit N | --enable | --disable]` — Unified runtime status (mutually exclusive `knowledge` counts across `status`, `status --summary`, `dashboard`, and `memory`; fails closed on unreadable/missing rules or unknown `--graph`), single-file local HTML control panel (full local paths only inside private HTML; chat/diagnostics stay redacted), read-only Memory Browser with bounded 3-pass keyset pagination & full-vault SQL `--query` search (zero server/CDN/LLM, strict CSP, refuses repo/symlink/unowned-overwrite/read-only writes), ownership-verified snapshot cleanup with `--dry-run`, and opt-in default-OFF call log.
