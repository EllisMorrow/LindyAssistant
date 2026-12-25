[English](MULTI-AGENT-AND-MIGRATION.md) · [简体中文](MULTI-AGENT-AND-MIGRATION.zh-CN.md)

# Multi-Agent Collaboration & Migration Guide

> Goal: **Multiple AI agents, one shared long-term memory.** Public docs use placeholders only—never record real paths, credentials, or private notes.

## 1. Data Asset Inventory: What to Migrate vs. Rebuild

| Asset | Location | Core Asset | Auto-Rebuildable | In Default `backup-export` | Extra Flag / Separate Step | Loss Impact |
|---|---|---|---|---|---|---|
| **Code & Skill files** | `<PROJECT_ROOT>/` | No | Reinstall | No | Re-clone / extract | Clients lose entry point |
| **Knowledge store (incl. dialogue memory, corrections, image hashes, `knowledge_cues`)** | `<data_root>/state.db` | **Yes** | **No** | **Yes** | — | **Permanent loss of knowledge & cues** |
| **Derived search index (`knowledge_fts`)** | Inside `<data_root>/state.db` | No | **Yes** (`index-rebuild`) | With `state.db` | None | Rebuilt automatically |
| **Instance ID / graph registry** | `<data_root>/instance.json`, `graphs.json` | **Yes** | No | **Yes** | — | Must re-bind graphs |
| **Scope rules / checkpoints** | `<data_root>/rules/`, `checkpoints/` | **Yes** | No | **Yes** | — | Loses authorization & task handoff state |
| **Local tool config** | `<data_root>/config.json` | No (local paths) | Reconfigure | No | `--include-query-aliases` for aliases only | Must re-set tool paths |
| **Personal tool guide** | `<data_root>/USER_TOOLS.md` | Workflow preference | No | No | `--include-user-tools` (secret-scanned) | Loses orchestration conventions |
| **Default directory pointer** | `<APPDATA>\LindyAssistant\bootstrap.json` | Local pointer | Recreate | No | Re-set on new machine | Falls back to default dir |
| **Cache, logs, derived Markdown** | `<cache_root>/`, `<data_root>/knowledge/` | No | **Yes** | No | None | Rebuilt automatically |
| **Backups** | Separate `<BACKUP_DIR>/` | Recovery safety net | No | No | Store off-disk / off-site | Loses rollback |
| **Original notes & images** | Your Logseq/Tine graph dir | **Yes (separate)** | **No** | **No** | **Back up separately** | Cannot verify originals/images |
| **Historical experiment DBs** | Separate test dirs | Reference archive | No | No | Archive separately | Loses historical comparisons |

> **Safety notes**: Backups contain personal knowledge, dialogue memory, corrections, and rules—keep them private and **never** commit them to Git. Same-disk backups do not protect against drive failure. Do **not** live-sync an active SQLite database with consumer cloud drive clients.

## 2. Common Collaboration & Migration Scenarios

### Scenarios 1–2: Add Another Agent or Switch Clients

1. For Skill-capable clients, link to the single physical source `<PROJECT_ROOT>/LindyAssistant` (see [INSTALLATION.md](INSTALLATION.md)). Otherwise invoke `python "<PROJECT_ROOT>/LindyAssistant/run_lindy.py"` directly (see [AGENT-ONBOARDING.md](AGENT-ONBOARDING.md)).
2. Run `status --json` in each client and confirm `instance_id`, `data_root`, `schema_version`, `version`, and `env_mode` **all match**.
3. **Privacy note**: Local storage does not imply local cloud-model inference. Review a new client's data retention policy and test with synthetic data before granting access to real notes.

### Scenarios 3–4: Move the Repo Directory on the Same Machine

1. Run the read-only checker `python "<NEW_PROJECT_ROOT>/scripts/setup_check.py"` to find broken links (it does not recreate them).
2. Remove old links and recreate them pointing to `<NEW_PROJECT_ROOT>/LindyAssistant` per [INSTALLATION.md](INSTALLATION.md), then re-run `setup_check.py`. Your `<data_root>` is untouched.

### Scenario 5: Move the Source Note Directory

```powershell
python "<SKILL_DIR>/run_lindy.py" graph-relocate --name "<GRAPH_NAME>" --path "<NEW_GRAPH_DIR>" --trial --json
```

- Preserves `graph_id`, knowledge, and manual corrections without deleting history.
- On `identity_mismatch` or `confirmation_required` (e.g., original directory still exists), **do not blindly add `--force`**—verify it is truly the same graph first.

### Scenarios 6–7: Migrate the Knowledge Store to a New Machine

```powershell
# Old machine: export a WAL-consistent archive (excludes config.json & USER_TOOLS.md by default)
# Optional flags: --include-query-aliases --include-user-tools (runs sensitive-pattern checks)
python "<SKILL_DIR>/run_lindy.py" backup-export --out "<BACKUP_DIR>\lindy-backup.zip" --json

# New machine: verify archive integrity and schema compatibility offline
python "<NEW_LAUNCHER>" backup-verify --archive "<BACKUP_DIR>\lindy-backup.zip" --json

# New machine: restore into a brand-new empty directory (never overwrites non-empty dirs; legacy --force is ignored)
python "<NEW_LAUNCHER>" backup-restore --archive "<BACKUP_DIR>\lindy-backup.zip" --target-data-root "<NEW_EMPTY_DATA_ROOT>" --json

# New machine: re-verify and re-bind each graph (restored graphs default to binding_verified: false)
python "<NEW_LAUNCHER>" graph-relocate --name "<GRAPH_NAME>" --path "<NEW_GRAPH_DIR>" --data-root "<NEW_DATA_ROOT>" --json

# New machine: jointly verify text and tracked image integrity
python "<NEW_LAUNCHER>" scan --recheck-images --data-root "<NEW_DATA_ROOT>" --json

# New machine: confirm data_root, instance_id, graph_id, and binding_verified
python "<NEW_LAUNCHER>" status --data-root "<NEW_DATA_ROOT>" --json
python "<NEW_LAUNCHER>" graph-list --data-root "<NEW_DATA_ROOT>" --json
```

- Reconfigure external tools with `tool-set` and check with `doctor --deep`.
- If exported, `USER_TOOLS.md` is staged as `USER_TOOLS.imported.md` (inactive until you review paths and rename it). Maintain a single authoritative `USER_TOOLS.md` to avoid drift.

### Scenarios 8–10: Upgrades, Failed Restores, and Version Drift

- **Upgrades**: Run `backup-export` before updating. `open_store` creates `.bak-v<N>` before schema upgrades and refuses to open newer unknown schemas.
- **Failed restore**: Because restores target empty directories only, failures never corrupt existing data. Inspect with `backup-verify` and retry into a new empty directory.
- **Version drift**: Keep one physical repo checkout; never copy divergent `LindyAssistant/` folders across clients. Align versions before writing.

## 3. Cross-Agent Checkpoint Handoff & Concurrency

```powershell
# 1. Inspect checkpoints and source freshness (excluded page names are hidden)
python "<SKILL_DIR>/run_lindy.py" task-list --trial --json
python "<SKILL_DIR>/run_lindy.py" task-show --task-id "<TASK_ID>" --trial --json

# 2. Update checkpoint (always pass --expected-rev to prevent silent overwrites)
python "<SKILL_DIR>/run_lindy.py" task-save --task-id "<TASK_ID>" --goal "<GOAL>" --topic "<TOPIC>" `
  --completed "<P1>" --pending "<P2>" --next-step "<NEXT>" --expected-rev 1 --agent "<CLIENT>" --trial --json
```

- **Contributor tag**: `--agent` (or `LINDY_AGENT`) records origin only—it is not a credential or trust marker.
- **Revision safety**: Before revising knowledge or manual corrections, fetch the full 36-char `knowledge_id` and latest `revision` via `recall --id`, then pass `--revise-id <FULL_ID> --expected-rev <N>`. Omitted evidence/conditions/exceptions keep existing values and re-verify scope.
- **Concurrency, snapshots, and revocation**:
  - SQLite WAL + `busy_timeout=5000` + atomic writes + cooperative file locks (retry briefly on `status: "busy"`).
  - `backup-export` checks cross-file snapshot consistency (retries up to 3 times on concurrent edits, aborting rather than writing a torn archive) and stores `db_schema_version` and `rules_digests` in `manifest.json`.
  - `backup-restore` rejects newer schemas and blocks unredacted derived Markdown rendering if persisted rules are corrupt or unexpectedly missing (`rules_persisted:<gid>`).
  - `rules-set` revocations immediately isolate items and redact derived Markdown; persisted rules act as the authorization ceiling (`merge_rules` never lets stale temp rules re-allow removed/downgraded pages). `task-list` opens SQLite `mode=ro`, and both `task-list` and `task-show` hide checkpoint free text when any referenced page or knowledge ID loses authorization (without rewriting disk JSON). `isolated` items never auto-revive.

## 4. Not Supported

- Automatic offline two-way merging across machines.
- Cloud sync servers or always-on background daemons.
- Automated semantic deduplication or unbounded multi-agent review loops.
