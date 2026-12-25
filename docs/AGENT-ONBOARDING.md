[English](AGENT-ONBOARDING.md) · [简体中文](AGENT-ONBOARDING.zh-CN.md)

# Agent Onboarding Guide

> **Positioning**: A local-first personal knowledge and long-term memory assistant combining an **AI Skill** with a lightweight **Python runtime** (no built-in LLM; copying `SKILL.md` alone does not run; CLI works standalone). For first-time setup, see [AGENT-SETUP.md](AGENT-SETUP.md).  
> Written for **new AI agents with zero prior chat history**.

## 0. Not Installed Yet?

Follow [AGENT-SETUP.md](AGENT-SETUP.md) to probe and deploy. Verify with `python scripts/demo.py --json`—never touch real notes or production directories.

## 1. Confirm Client Capabilities

| Client Type | Status | Usage & Limits |
|---|---|---|
| **Skill + CLI** | **Supported** | Link the single `LindyAssistant/` source directory and run `run_lindy.py` per the Skill spec |
| **CLI only** (terminal, no native Skill) | **Supported** | Call `python "<PROJECT_ROOT>/LindyAssistant/run_lindy.py"` from any directory |
| **MCP only (no CLI)** | **Not natively supported** | No Lindy Assistant MCP Server is provided (orchestrating the user's own external MCPs from the Skill is different—see [EXTENDING-TOOLS.md](EXTENDING-TOOLS.md)) |
| **File read / chat only** | Docs only | Cannot run the CLI or SQLite; provide manual commands and ask the user to paste output |

> [!IMPORTANT]
> **Privacy & security boundary**: Lindy Assistant enforces **application-layer** scope rules; it cannot replace OS permissions or agent sandboxes. An agent with direct filesystem access could bypass it. Local storage does **not** mean offline cloud-model inference. Confirm data policies before exposing real notes, and validate with synthetic data first. Without vision support, always report images as unread.

## 2. Locate the Entry Point

### Option A: Skill-Capable Clients (e.g., Codex / Antigravity)

1. Confirm the client Skill link points to `<PROJECT_ROOT>/LindyAssistant` (never keep drifting copies):
   ```powershell
   python "<PROJECT_ROOT>\scripts\setup_check.py"
   ```
2. When `points_to_repo: true`, run:
   ```powershell
   python "<SKILL_DIR>\run_lindy.py" <cmd> ... --json
   ```

### Option B: Direct CLI Invocation (No Skill Support)

Run from any working directory with no `PYTHONPATH` needed (quote paths containing spaces or non-ASCII characters):

| Shell | Example |
|---|---|
| **Windows PowerShell** | `python "<PROJECT_ROOT>\LindyAssistant\run_lindy.py" status --data-root "$env:APPDATA\LindyAssistant-Trial" --json` |
| **Windows CMD** | `python "<PROJECT_ROOT>\LindyAssistant\run_lindy.py" status --data-root "%APPDATA%\LindyAssistant-Trial" --json` |
| **POSIX (Linux/macOS)** | `python3 "<PROJECT_ROOT>/LindyAssistant/run_lindy.py" status --data-root "$HOME/.local/share/lindy-assistant-trial" --json` |

> In PowerShell, `%APPDATA%` does not expand—use `$env:APPDATA`. In CMD, use `%APPDATA%`. On POSIX, use `$HOME` or an explicit path.

## 3. Side-Effect Semantics: What Is Truly Zero-Write?

| Level | Commands | Local Side Effects |
|---|---|---|
| **Read-only** (no dir/DB creation; note: writable `recall` may refresh derived `knowledge_fts` if dirty/missing) | `scripts/setup_check.py`, `status`, `doctor`, `graph-list`, `tool-status`, `rules-show`, `task-list`, `task-show` (skip SQLite if uninitialized), `recall` (skips SQLite if uninitialized; never alters facts; strict zero-write requires `mode=ro`), `cue-list`, `tool-locate`, `qkv-search`, `tine-doctor`, `backup-verify` | Never calls `ensure_dirs`; returns `initialized: false` and `env_state` (`missing_dir` / `empty_dir` / `config_only_no_db` / `db_corrupt` / `unverified_restore` / `initialized`) |
| **Cache on demand** | `read-batch`, `read`, `image-hash` | May populate `<cache_root>` on miss; never writes formal knowledge or modifies source notes |
| **May create/migrate SQLite** | `discover`, `scan` | Calls `open_store(state.db)`; auto-creates `.bak-v<N>` before schema upgrades; never edits source notes |
| **Explicit writes** | `graph-add`/`default`/`remove`/`relocate`, `tool-set`, `rules-set`, `scan`, `ingest`, `correct`, `task-save`, `backup-export`, `backup-restore` | Writes JSON / SQLite / derived Markdown / archives in `data_root` (`graph-add` also creates `instance.json`) |

> **Hard rule**: Never run `graph-add`, switch production stores, relax `rules-set`, `ingest`/`correct`, `task-save`, or pass `--force` without explicit user approval.

## 4. Shortest Safe Flow to Take Over an Existing Instance

Given `<DATA_ROOT>` (or `--trial`) and optional `<TASK_ID>`:

1. **Check environment, version, and instance identity**:
   - `python "<LAUNCHER>" status --data-root "<DATA_ROOT>" --json`
   - Verify `version` (expected `0.4.0`), `schema_version` (`11`), `initialized`, `env_state`, `env_mode`, `data_root`, and `instance_id`.
2. **Check graphs and binding verification**:
   - `python "<LAUNCHER>" graph-list --data-root "<DATA_ROOT>" --json`
   - Check `graph_id`, `available`, and **`binding_verified`**. If `false`, stop and prompt for `graph-relocate`—never bypass.
3. **Check persistent scope rules**:
   - `python "<LAUNCHER>" rules-show --data-root "<DATA_ROOT>" --json`
   - Read bodies only from `core_pages` / `progressive_pages` (`reference` is temporary reference only; never read `catalog_only` or `exclude` bodies).
4. **Run a lightweight incremental `scan` when appropriate (not zero-write)**:
   - `status`, `graph-list`, `rules-show`, `task-show`, and `recall` only reflect the last `scan`.
   - If initialized with `binding_verified: true` and `available: true`, and the user did not ask for strict read-only mode, run one `scan` on first research call in a new session. Do not repeat on rapid back-to-back turns.
   - Surface anomalies immediately (`graph_path_unavailable`, `graph_binding_unverified`, `mass_missing_detected`, `read_failed`, image issues, ambiguous pages, failed/partial scans).
5. **Resume task checkpoint**:
   - `python "<LAUNCHER>" task-list --data-root "<DATA_ROOT>" --json`
   - `python "<LAUNCHER>" task-show --task-id "<TASK_ID>" --data-root "<DATA_ROOT>" --json`
   - Review completed items, pending items, linked `knowledge_id`s, open questions, and `stale_sources`.
6. **Recall formal and candidate knowledge separately**:
   - Default formal knowledge: `recall --compact --data-root "<DATA_ROOT>" --json`
   - Broad exploration: start with L0 `recall --catalog --data-root "<DATA_ROOT>" --json` (existence hint only, not factual evidence), screen with L1 `recall --cards --include-candidates --data-root "<DATA_ROOT>" --json`, then expand selected IDs with **`recall --compact --include-candidates --id <ID...> --data-root "<DATA_ROOT>" --json`** (keep the same `--include-candidates` scope as L1 unless the user wants formal only).
   - Partitioned recall including candidates: `recall --include-candidates --compact --max-chars 8000 --data-root "<DATA_ROOT>" --json`
   - For exceptions, conflicts, or precedents: query `--layer judgment` and `--layer case` together (or split by topic with `--exclude-ids`) so the 8,000-char default budget does not clip cases.
   - Always check `budget.omission_reason` (`budget` / `limit` / `budget_too_small`)—batch or raise limits and never hide omissions.

## 5. Multi-Agent Sharing & Safe Collaboration Rules

- **Verify store identity**: Check `data_root`, `cache_root`, `instance_id`, `graph_id`, `version`, and `binding_verified` (copied stores can share an `instance_id`). Always pass `--graph <NAME_OR_ID>` in multi-graph setups.
- **Tag provenance**: Pass `--agent <CLIENT_NAME>` (or set `LINDY_AGENT`) on writes. It tracks origin only—it is **not** a permission credential or trust level.
- **Avoid duplicates and contamination**: Pass `--exclude-ids` across multi-turn queries. Never treat AI inference or `candidate` items as user-authored facts; two agents agreeing does not create independent evidence.
- **Concurrency & optimistic locking**:
  - Retry briefly on `status: "busy"`.
  - `task-save` on an existing checkpoint requires `--expected-rev <N>`.
  - Revising existing knowledge or manual corrections requires reading the full 36-char `knowledge_id` and latest `revision` via `recall --include-candidates --id <SHORT_OR_FULL_ID>`, then passing `--revise-id <FULL_ID> --expected-rev <N>` (short IDs are read-only).
  - Omitted `--evidence-*` / `--conditions` / `--exceptions` / `--unverified-notes` keep existing values and re-verify scope (changing the primary source requires explicit evidence); pass `--evidence-json "[]"` to clear supplementary evidence.
- **Revocation & staleness**: `rules-set` revocations immediately isolate restricted items and redact derived Markdown. On `source_changed_on_disk_rescan_required`, re-`scan` and re-`read` before writing. `isolated` items can never be revived via revision or `--supersedes-id`.
- **Four distinct write modes**: Create (`ingest` without `--revise-id`) · Revise (`ingest --revise-id <FULL_ID> --expected-rev <N>`) · Supersede (`--supersedes-id`) · Manual correction (`correct`, user-explicit corrections only).

## 6. Copy-Paste Prompt Templates

Replace `<...>` with real values locally; never paste private paths or sensitive content in public places.

### Template 1: First-Time Agent Onboarding

```text
As a newly connected AI agent, read docs/AGENT-ONBOARDING.md and AGENTS.md first.
Launcher: python "<PROJECT_ROOT>/LindyAssistant/run_lindy.py" <cmd> --data-root "<DATA_ROOT>" --json
Run status, graph-list, rules-show, and task-list only (no writes, no graph registration, no rule changes).
Report version, instance_id, graph state, scope rules, and existing tasks.
```

### Template 2: Read-Only Task Handoff

```text
Use Lindy Assistant read-only to inspect task "<TASK_ID>" in "<DATA_ROOT>".
Run task-show and recall --include-candidates --compact, then summarize completed work, pending items,
formal vs. candidate boundaries, and any omission/staleness warnings. Do not write knowledge, update checkpoints, or read unauthorized pages/images.
```

### Template 3: Grounded Q&A from Stored Knowledge

```text
Search "<DATA_ROOT>" for "<QUESTION>" using Lindy Assistant (start with recall --compact --include-candidates;
use --exclude-ids to deduplicate and recall --include-candidates --id to verify full evidence).
Separate manual corrections, formal knowledge, candidates, and AI inference. Cite sources, conditions, exceptions, and unverified limits. If unsupported, say so directly.
```

### Template 4: Authorized Learning & Candidate Distillation

```text
With user authorization, read "<PAGE_LIST>" within allowed scope in "<DATA_ROOT>" after reviewing LindyAssistant/LEARNING_GUIDE.md.
Using --agent "<CLIENT_NAME>", store reusable map / judgment / case items as --kind candidate with conditions, exceptions, block IDs, and unverified scope.
For images, separate direct observation, in-image labels, user notes, and inference (state unread if you lack vision). Update checkpoint "<TASK_ID>" with the latest --expected-rev.
```

### Template 5: Independent Multi-Agent Review

```text
Act as an independent reviewer with no prior chat context. Inspect task "<TASK_ID>" and linked candidates in "<DATA_ROOT>".
First give your independent reading from recall alone, then verify authorized originals with read-batch --no-expand, checking accuracy, omissions, conditions/exceptions, and granularity.
Before any authorized revision, fetch the full UUID and latest revision via recall --include-candidates --id and pass --revise-id and --expected-rev.
```

### Template 6: Post-Migration Verification on a New Machine

```text
I restored a Lindy Assistant backup into "<NEW_DATA_ROOT>". Verify it per docs/MULTI-AGENT-AND-MIGRATION.md:
1. Run status, graph-list, and rules-show to check instance_id and binding_verified.
2. If graphs are unverified, ask me to confirm "<GRAPH_DIR>" before running graph-relocate (if signatures diverge, stop and ask—never pass --force blindly).
3. Verify task-list, recall --include-candidates --compact, and doctor --deep; list any external tools or query_aliases needing reconfiguration.
```
