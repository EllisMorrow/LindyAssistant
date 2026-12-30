[English](STRUCTURED-RESEARCH.md) · [简体中文](STRUCTURED-RESEARCH.zh-CN.md)

# Optional Structured Research Extension (`v0.9.0`)

> **Default state**: **`disabled`**. Core Lindy Assistant users who do not enable this extension incur **zero** extra dependencies, scans, schema changes (`state.db` remains schema `v11`), or token overhead.

## 1. Purpose & Responsibility Boundaries

When explicitly enabled, the extension connects three independent local tools through stable public CLI/JSON interfaces without coupling private engine code into the open-source repository:

| Component | Responsibility |
|---|---|
| **QuickKV** *(optional)* | Terms, prefixes/suffixes, key-value expressions, composition rules, modules, read-only validation (`--read-only --json`, zero desktop draft interference) |
| **External Query Engine** *(optional compat slot `lindy_engine`)* | Markdown structured record parsing, outline lineage & context inheritance, multi-condition queries, pre-query scope filtering, cross-tabulation |
| **Lindy Assistant** *(this repo)* | Intent orchestration, safe idempotent Markdown capture, event deduplication, statistical checks, versioned caching, sidecar evidence links, cognitive synthesis |
| **Markdown / Tine** | Durable plain-text source of truth (readable even if all three tools are removed) |

## 2. Enabling, Configuring & Removing

All extension state lives under `<DATA_ROOT>/structured_research/` (separate from `state.db`).

The full integration targets QuickKV v2.1.3 for Windows (native `comp.compose`, snippet discovery and per-occurrence verification) and Lindy Engine v0.3.11 (Python 3.13+, with `parse`, `scope_filter`, `scope_manifest`, `vault_root_filter`, `scoped_node_lookup` and `incremental_scope_scan`). Earlier QuickKV builds such as `v2.1.2` do not support the `comp snippet list --summary/--limit/--query/--id` flags. Explicit `quickkv_data_root` / `mode` settings are enforced fail-closed across `qkv-search`, `tool-status --deep`, and structured research calls (never silently falling back to an active desktop instance). Engine access is managed by its maintainer. The public Assistant distribution ships without the engine. Basic Markdown rendering is available without QuickKV, with role verification marked accordingly. Structured queries require a compatible engine. Core learning, recall and resume still work.

```sh
# 1. Check status (read-only; disabled by default)
python "<PROJECT_ROOT>/LindyAssistant/run_lindy.py" structured-status --deep --json

# 2. Configure optional tools (paths stay outside Git)
python "<PROJECT_ROOT>/LindyAssistant/run_lindy.py" tool-set --tool quickkv --path "<QKV_CLI_EXE>"
python "<PROJECT_ROOT>/LindyAssistant/run_lindy.py" tool-set --tool lindy_engine --path "<ENGINE_ROOT>"

# 3. Explicitly opt in for one graph (modes: disabled | read_only | capture | full)
python "<PROJECT_ROOT>/LindyAssistant/run_lindy.py" structured-config \
  --mode full --allow-graph "<GRAPH_ID>" \
  --write-mode journal --write-template "journals/{year}_{month}_{day}.md" --json
```

Inspect scope with `rules-show --graph <GRAPH_ID>`. Grant body access to the intended notes as needed and preview via `structured-capture --dry-run`.

To **disable** without deleting anything: `structured-config --mode disabled`.  
To **clear only rebuildable caches** (keeps `config.json`, `studies.json`, write ledgers, and evidence links): `structured-cache clear`.  
To **remove user extension assets permanently** (after backing up what you want to keep): delete `<DATA_ROOT>/structured_research/` (still leaves `state.db`, notes, and QuickKV libraries untouched).

## 3. Unified CLI Surface (Layered L0–L3)

| Command | Role |
|---|---|
| `structured-status` | L0 availability, mode, allowed graphs, QuickKV catalog digest; optional `--deep` engine capabilities, `--discover` module/role/value/category summary, `--schema` capture schema, `--query` related snippets and vocabulary, and `--template-id` for one saved snippet |
| `structured-config` | Set mode (`disabled`/`read_only`/`capture`/`full`), authorized graphs, prefixes, write mode (`journal`/`topic_prefix`/`explicit_file`), and optional isolated overrides |
| `structured-capture` | Single event or zero-LLM `--events-file` batch (shared schema: `ordered_fields`, `time_prefix`, arbitrary-depth `children`; rejects unknown fields & empty/garbage batches) → native `+`/`-`/`、` render → full `comp recognize` token check → optional `lindy-engine parse` pre-parse → atomic append with honest `validation_status` and disk-reconciled `disk_state` |
| `structured-research` | Scoped standalone query (`query` / `parent` / `cross`, plus single-call `--compare-json`), complete pagination, `strict` default conflict-safe event aggregation (explicit `mean`/`min`/`max`/`sum`/`first`/`latest`), missing/zero/unknown/N/A/negation separation, baseline delta, versioned cache, `--level 0\|1\|2\|3` |
| `structured-evidence` | Sidecar `attach` / `list` / `check` / `suggest-old` linking knowledge IDs to structured studies without cascading core `stale` |
| `structured-refresh` | Refresh QuickKV catalog diff (`added`/`removed`/`changed`/`renamed`), engine scan, and evidence freshness check |
| `structured-cache` | `clear` rebuildable caches only (`research_cache.json`, `qkv_catalog_cache.json`, `scope_allowlist_*.txt`, sidecar index DBs); keeps all user assets |
| `structured-backup` | `export` / `restore` non-rebuildable assets only (`studies.json`, `capture_ledger_*.json`, `evidence_links_*.json`) with SHA-256 manifest & conservative merge-restore; explicitly excludes `config.json`, permissions, and caches |

## 4. Safety, Privacy & Statistical Guardrails

1. **Pre-query scope enforcement**: Queries fail closed with `engine_scope_filter_unsupported` if the configured engine does not advertise `scope_filter`. `ScopeRules` (`exclude`, `catalog_only`) and `allowed_prefixes` are intersected **before** querying—never filtered after retrieving sensitive rows.
2. **Draft, native format & file safety**: QuickKV is invoked strictly read-only (`--read-only --json`, `QKV_READ_ONLY=1`). Lindy Assistant uses native QuickKV delimiters (`-` between modifiers, `+` between roles, `、` between multiple values without touching `/` in paths/URLs), separates leading time prefixes from business tokens, and prefers native read-only `comp.compose` when advertised (falling back to the verified compatibility renderer on older binaries). `lindy-engine` provides read-only `parse --stdin`, `--vault-root` isolation, and exact `prune_deleted_files` manifest shrinking. `core_prefixes` directories granted in `ScopeRules` (e.g., `structured/`) participate in discovery and `read` while `exclude` always wins. `validation_status: "validated_full"` is emitted **only** when role verification (whenever role tokens are present) and engine pre-parse both pass; if post-write index verification fails, the file stays on disk and status is honestly reported as `written_not_queryable`. `structured-refresh` returns `ok: false`, `status: "partial_failure"`, and exit code `2` if any required stage fails. Normal Markdown indentation is preserved losslessly (`O000`/`O001`/`O002` are internal engine level codes—users never type them). Markdown writes use content-addressed manifests, file locks, atomic replace, optimistic `expected_sha256` conflict checks, BOM/CRLF/UUID preservation, disk-reconciled retries (`present_matched` / `modified_on_disk` / `deleted_on_disk`), and full-line `lindy-event-id::` idempotency ledgers. *(Note: `file_lock` coordinates Lindy Assistant processes only; external editors such as Tine/Logseq do not hold it.)*
3. **Facts ≠ Knowledge & Integration Boundary**: Raw events stay in Markdown and the engine index; they are **not** copied into 100k knowledge cards or embeddings. Only curated lessons, exceptions, corrections, and representative cases enter `knowledge_items`. Core `resume` (L0 hook when enabled, zero bytes when disabled), pre-query `ScopeRules` intersection, `structured-cache`, and `structured-backup` are program-wired; choosing between `recall`, `read-batch`, `evidence_pack`, manual corrections, checkpoints, and `structured-*` commands is orchestrated by the host AI.
4. **Evidence freshness ≠ Knowledge validity**: New events, index rebuilds, or QuickKV dictionary renames update sidecar `evidence_freshness` (`fresh` / `data_updated` / `vocab_changed` / `review_suggested`) and **never** mark core knowledge `stale`.
5. **Statistical honesty**: Chain count, associated record count, and distinct event count are reported separately. Missing, unknown, N/A, negation, and zero are never merged. Exploratory associations are labeled descriptive—not causal—and never auto-promoted to formal principles.
6. **Public/private boundary**: Private engine implementations, personal paths, dictionaries, and trading schemas live strictly outside this repository. Users point to an external engine via `engine_cli` / `engine_python` in `<DATA_ROOT>/structured_research/config.json` (`private_adapter` is a reserved configuration slot, not dynamically loaded in `v0.8.1`).

## 5. Templates, Capture and Research Units

- In an enabled and authorized graph, use `structured-status --query "<topic>" --json` to find committed QuickKV templates. Use `--template-id <ID>` for one snippet and its groups. Persist a topic binding with `structured-config --graph <GRAPH> --template-topic "<topic>" --template-id <ID>`, or pass an empty ID to remove it. Knowledge and corrections can also reference a template ID via `recall`. Bindings store IDs only. QuickKV supplies live committed content. Discovery labels results `live_committed`, `cached`, or `unavailable`.
- Capture accepts the QuickKV `module_id` and choices with `group_id` and `option_id`. Space remains the default field separator. Pass `--field-separator "，"` or the event's `field_separator` to use the updated native renderer. `、` still delimits values of one key. Assign different explicit IDs to separate events with identical content and reuse the ID for a retry. Without an explicit ID, capture derives an idempotency key from the date and event contents.
- Existing write targets require body scope and filesystem admission. Explicit `exclude` and `catalog_only` block creation, append and pre-parse. A batch shares one index scan after writing. The updated engine verifies the event's source and node. Older engines report that index verification remains incomplete.
- Research checks the authorized source list and file metadata before reusing the result cache. The index updates when those inputs change. Engines with incremental scan support reparse changed files and prune index entries outside the current manifest. `--refresh` bypasses the result cache.
- Set `outcome_level` to select a level. Strict aggregation excludes conflicting outcomes within a record. Use both `positive_values` and `negative_values` to define the classified rate. Pending, unknown, missing, N/A and other unclassified values are reported separately. Positive-only queries emit `match_ratio`. Define both positive and negative values for `success_rate`. Unclassified values do not count as failures. Unit price, numeric outcomes and rates report their own sample counts.
- `unit_basis` accepts `distinct_event` (default), `record`, `enclosing_event`, or `field`. With `field`, set `event_unit_key` and optionally `event_unit_level` for a shared prediction or feedback identity. The linking field must appear in each relevant record's context.

- Multi-condition parent queries require the `parent_chain_truncation` capability. If resource limits or pagination produce `truncated: true`, output preserves the flag and observed counts while withholding incomplete statistics and comparisons. Earlier research caches are invalidated.
