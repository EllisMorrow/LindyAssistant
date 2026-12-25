[English](TROUBLESHOOTING.md) · [简体中文](TROUBLESHOOTING.zh-CN.md)

# Troubleshooting & Recovery Guide

> Full flags and error codes: [CLI-REFERENCE.md](CLI-REFERENCE.md).

## 1. Moved, Unverified, or Mismatched Graphs

- **`graph_path_unavailable` / `available: false`**: Path is unreachable; historical knowledge is **never** deleted. Rebind with `graph-relocate --name <NAME> --path <NEW_DIR>`.
- **`graph_binding_unverified`**: All graphs restored via `backup-restore` start unverified (even if the old path still exists). Run `graph-relocate` once to verify and unlock.
- **`identity_mismatch`**: Do **not** blindly pass `--force`. Structural signatures use shift-invariant Bottom-k MinHash (auto-upgrading legacy `v1` signatures), so small edits or subdir moves normally pass; if this still triggers, manually confirm the target is the same graph.
- **`confirmation_required`**: The original directory still exists (possible copy) or lacks enough content fingerprints. Confirm manually before proceeding.

## 2. Common Write, Revision, and Recall Errors

| Error / Status | Cause | Fix |
|---|---|---|
| `source_changed_on_disk_rescan_required` | Source note changed after the last `scan` | Re-`scan` → re-`read` for the new fingerprint, then write |
| `source_missing_or_moved_rescan_required` | File deleted or moved | Check path or `graph-relocate`, then `scan` |
| `source_ambiguous_rescan_required` | Duplicate logical page name in subdirs | Rename to make unique, then `scan` |
| `source_block_missing_on_disk_rescan_required` | Referenced `id::` block was removed | Re-`scan` and verify evidence blocks |
| `expected_rev_required_for_revision` | Missing `--expected-rev` when revising | Fetch latest `revision` with `recall --id` and pass it |
| `revision_conflict` | Another agent updated the item first | Re-`recall --id`, merge changes, and retry |
| `revise_requires_full_id` / `ambiguous_revise_id_use_full_id` | Short ID passed to `--revise-id` | Short IDs are query-only; pass the full 36-char UUID |
| `revise_target_isolated` | Target is `isolated` | Isolated items cannot be revived via revision |
| `primary_changed_explicit_evidence_required` | Primary source changed without explicit `--evidence-*` | Confirm the new supplementary evidence set (or `--evidence-json "[]"`) |
| `duplicate_evidence_source_role_conflict` | Same `(page, block_id)` assigned multiple roles | Schema `v8+` requires one role per block; split or pick one role |
| `budget_too_small` | `max_chars` smaller than empty JSON wrapper | Raise to at least `min_budget_for_empty` or `min_budget_for_next_item` |
| `status: "busy"` | Another process holds a short-lived lock | Wait briefly and retry |
| `rules_unreadable` / `rules_missing_unexpectedly` | Persisted rule JSON corrupt/invalid, or missing after prior setup | Inspect with `rules-show`/`doctor`, repair via `rules-set` or backup (never bypass with permissive temp `--rules`) |
| `cue_meta_unavailable_restore_from_backup` | `knowledge_cue_meta` missing/corrupt in a `v11` store | Cue writes are blocked to prevent version rollback; check `doctor` and restore from backup |

## 2.5 Edited Notes or Images, Yet `recall` Shows Old State

- **Cause**: `status`, `task-show`, and `recall` read only the last scanned SQLite snapshot—they do not scan disk.
- **Fix**:
  - Normal add/edit/delete: run `scan` (Skills typically run one at the start of a new research session, unless strict read-only).
  - Suspected same-size + same-mtime silent swap: use `scan --force-recheck` for text and `scan --recheck-images` for tracked images.
  - There is no background file watcher and no global `last_scan_at` field.

## 3. Incomplete Sync, Missing Files, or Ambiguous Pages

- **`page_missing:<PAGE>` / `mass_missing_detected:<M>/<N>:possible_sync_or_mount_issue`**: Non-excluded authorized pages are temporarily missing (partial cloud sync, unmounted drive, or rename). `scan` preserves `catalog_state` and `isolated` corrections, marking affected non-correction items `stale`. While ≥ 50% of non-excluded content pages (and total ≥ 5, excluding `catalog_only` and `exclude`) remain missing, every `scan` keeps returning `status: "partial"` (`rc=3`) with `mass_missing_detected`. Unchanged restored files automatically return to their prior state (`active` or `candidate`, never auto-promoted, never reviving `exclude`-isolated items); modified restored files stay `stale`.
- **Ambiguous pages (`ambiguous`)**: `read` refuses silent reads in both `auto` and `tine` modes; `scan` logs `ambiguous_page:<NAME>:<COUNT>` (excluded names are never echoed). Rename conflicting files so logical page names are unique, then re-`scan`.

## 4. Cannot Find Lindy Assistant After Moving the Repo

```powershell
python "<NEW_PROJECT_ROOT>\scripts\setup_check.py"
```

Inspect `client_links`, delete broken links, and recreate them per [INSTALLATION.md](INSTALLATION.md).

## 5. External Tool Moves or Timeouts

- Find candidates via `tool-locate --tool <TOOL>`, then update with `tool-set --tool <TOOL> --path <NEW_PATH>`.
- **Tine `doctor` timeout (`tine_cli_timeout_possible_serve_handle_inheritance`)**: Desktop handle inheritance can cause a 5s timeout while `page show` still works; `read --reader auto` falls back to local Markdown when needed.
- **QuickKV offline**: `qkv-search` safely returns `quickkv_unavailable` with no core impact.

## 6. Schema Versions and Backup Failures

- **Newer unknown schema**: `open_store` refuses to open to prevent downgrade corruption.
- **Auto-backup before migration**: Schema upgrades create `state.db.bak-v<N>` first.
- **`backup-restore` rejects non-empty directories**: Overwriting non-empty directories is permanently disabled (legacy `--force` is deprecated and ignored). Check with `backup-verify` and restore into a new empty directory.
