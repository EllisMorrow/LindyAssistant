[English](PERMISSIONS.md) · [简体中文](PERMISSIONS.zh-CN.md)

# Permissions & Scope Control

Lindy Assistant enforces a **five-scope permission model** designed to prevent accidental exposure of sensitive notes and to keep scope narrowing strict and verifiable.

---

## 1. The Five Scopes

| Scope | Can catalog? | Can read body? | Can distill into knowledge? | Typical use |
|---|---|---|---|---|
| **`core`** | Yes | Yes | Yes | 2–3 backbone starter notes chosen by you |
| **`progressive`** | Yes | Yes | Yes | Related notes approved batch by batch (*same hard code ceiling as `core`*) |
| **`reference`** | Yes | Yes | No *(temporary read only)* | One-off lookup or context checks |
| **`catalog_only`** | Yes | **No** | **No** | Default safe state for unclassified pages |
| **`exclude`** | **No** | **No** | **No** | Private/sensitive pages & prefixes — never read, stored, sent to model, or echoed |

> **Default-safe posture**: Any page not explicitly listed falls back to `catalog_only` — its body is never sent to a model by default. **`exclude` always wins** over every other rule (matching exact page names, substrings in `exclude_pages`, or prefixes in `exclude_prefixes`).

---

## 2. Persisted Upper Bound & Most-Restrictive-Wins Merging

Graph rules saved via `rules-set` live in `<DATA_ROOT>/rules/<graph_id>.json` and act as the **authorization ceiling**:

- **CLI `--rules` can only narrow, never widen**: When both persisted rules and a caller-supplied `--rules` argument exist, `merge_rules()` applies a **most-restrictive-wins** merge:
  - Restrictions (`exclude_pages`, `exclude_prefixes`, `catalog_only_pages`, `reference_pages`) take their **union**.
  - If the caller passes explicit `core_pages` / `progressive_pages`, allowed distillation pages take their **intersection** — removed pages drop to `catalog_only`, and `progressive` never upgrades to `core`.
  - A caller can never re-grant a revoked page by passing a wider `--rules` payload.
- **Fail-closed on damaged/missing rules**: If `rules/<graph_id>.json` exists but is unreadable or invalid JSON (`rules_unreadable`), or was previously persisted and unexpectedly disappeared (`rules_missing_unexpectedly`), read/recall/cue/checkpoint commands fail closed instead of falling back to permissive defaults.
- **Revocation side effects**: Calling `rules-set` to restrict or exclude a page immediately isolates affected knowledge items and redacts derived topic Markdown. Manual corrections are preserved safely, and later relaxing rules **never** auto-revives isolated items.
- **Block-subtree dependency precision & error redaction (`v0.11.1`)**: Forward dependency checks inspect only referenced block subtrees (never spilling across unrelated sibling blocks while still blocking restricted content inside a referenced block's own subtree or full-page embed). On `ingest` rejection, `dep_diag` emits fixed anonymized enums only, and `exclude` / `catalog_only` / `missing` dependency names are redacted to `[restricted]` in `result` and `auto_unverified_notes`.

---

## 3. Checkpoint Free-Text Redaction

Task checkpoints (`task-save` / `task-list` / `task-show`) store compact handoff metadata outside SQLite. To prevent indirect leakage:

- `task-list` and `task-show` validate live persisted rules (read-only) before returning fields.
- If rules are unreadable/missing, or a checkpoint references a page that is now restricted/excluded (or contains non-allowlisted strings in `--completed` / `--pending`), Lindy Assistant redacts free text:
  - `goal` → `"[restricted_free_text]"`
  - `topic` → `""`
  - `next_step` → `"[restricted_free_text]"`
  - `open_questions` → `[]`
  - `constraints` → `[]`
  - Sets `restricted_free_text: true`
- **Best practice when saving checkpoints**: Put **only real graph page names** in `--completed` and `--pending`. Put commentary, open questions, and scope-expansion requests in `--open-questions` or `--next-step`.

---

## 4. External Tool Scoping Before Query

Lindy Assistant's scope rules **only govern commands executed through Lindy Assistant**. They cannot intercept direct filesystem tools or external search CLIs/MCPs (such as Tine, Caelune, or QuickKV).

When an AI agent uses any external tool alongside Lindy Assistant:

1. **Apply the same scope *before* querying** — restrict external searches to already-approved pages or paths.
2. **Never search the whole graph and filter afterward** — doing so risks pulling `exclude` or `catalog_only` bodies into the model context even if you discard them later.
3. **Never leak excluded names or counts** — do not mention excluded page titles, hit counts, or inferred topics in summaries, diagnostics, or checkpoints.
4. **Live permission pre-filtering in semantic search**: When optional offline semantic search runs inside Lindy Assistant, `allowed_ids` are filtered against live rules *before* cosine ranking and Top-K selection (`search_semantic_vectors`).

---

## 5. Relation Index Authorization Modes (`v0.5.0` / `v0.5.1`)

The optional local rebuildable relation index (`<CACHE_ROOT>/relations_<graph_id>.sqlite`, `REL_INDEX_VERSION=1`) strictly separates **4 independent layers** via `index-auth`:

| Layer | Controlled by | Default | Notes |
|---|---|---|---|
| **A. File catalog (`catalog`)** | `ScopeRules` (`exclude` excluded) | On when built | Filenames, paths, `mtime`, `size` only |
| **B. Header metadata index (`metadata`)** | `index-auth --mode metadata --allow-non-excluded-index` | **Off** | Only `title`/`aliases`/`tags` for default-unlisted non-excluded pages |
| **C. Local structure graph (`structure`)** | `index-auth --mode structure --allow-non-excluded-index` | **Off** | Links, backlinks, tags, block bounds (NO snippets, heading anchors, or custom props for `body_allowed=false`) |
| **D. AI body reading & learning** | `ScopeRules` (`core`/`progressive`/`reference`) | **Unchanged** | **Never widened** by `index-auth`; optional `--expose-metadata` exposes discovery metadata only |

- **`exclude` always wins** and is never read, indexed, counted, echoed, or bridged.
- **Explicit `rules.catalog_only_pages`** (and `index_catalog_only_pages`) are **never** overridden by global `--allow-non-excluded-index`.
- **Instant revocation & cleanup**: `index-auth --revoke` or `--mode catalog` blocks live exposure immediately, strips the derived DB, and runs `VACUUM` (never touches `state.db` or invalidates existing knowledge); `--purge` deletes the derived DB under lock.
- **Hash-only incremental coverage cache (`v0.6.0`)**: `<CACHE_ROOT>/read_coverage_<graph_id>.json` stores only block-level SHA-256 hashes for already-authorized pages (never raw note text, `exclude`, or `catalog_only` pages); revoked pages are ignored and pruned immediately.
- **Unified filesystem admission (`v0.7.0`)**: `lindy_assistant/admission.py` separates filesystem entry rules from `ScopeRules` and relation-index grants. Optional `admission_prefs[graph_id]` in `config.json` supports `extra_exclude_dirs`, `keep_dirs`, `keep_files`, `obsidian_config_dir`, `extra_page_dirs`, and `extra_journal_dirs`; `keep_dirs` can **never** override `.git`, symlinks/junctions, path escapes, or `ScopeRules.exclude`, and allowing discovery never widens AI body reading.
- **Multi-vault isolation & loopback LLM guard (`v0.13.0`)**: Switching vaults via `--vault <ALIAS>` or `LINDY_DATA_ROOT` never falls back to another instance on missing aliases, validates `instance_id` when `--expect-instance` is set, resolves symlinks/junctions to block shared `cache_root` collisions, and enforces `--session-readonly` across write commands. Virtual concept lookups (`refs.target_norm`) filter every referencing page through live `ScopeRules`. The optional `local_llm` helper accepts loopback hosts only, disables proxies/redirects, stores only `api_key_env`, and operates exclusively on caller-supplied already-authorized snippets.

---

## 6. Quick CLI Checks

```sh
# Read-only view of persisted rules for the default graph
python "<SKILL_DIR>/run_lindy.py" rules-show --json

# Save updated rules (merges restrictively; isolates revoked items)
python "<SKILL_DIR>/run_lindy.py" rules-set --rules '{"core_pages":["Tomato Watering"],"exclude_prefixes":["Private/"]}' --json
```

See [CLI-REFERENCE.md](CLI-REFERENCE.md) for full flags and [PRIVACY-AND-SECURITY.md](PRIVACY-AND-SECURITY.md) for storage and IPC boundaries.
