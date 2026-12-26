[English](AGENT-SETUP.md) · [简体中文](AGENT-SETUP.zh-CN.md)

# Agent Setup Guide

> **Positioning**: Lindy Assistant is an **AI Skill paired with a lightweight local Python runtime** (copying `SKILL.md` alone does not run).  
> **Safety Rules**: Never auto-download or install unknown software, modify global `PATH`, overwrite existing configs, scan the whole disk, or touch private notes or production data directories.

## 1. Detect Client Capabilities and Environment

| Client Type | Support Status | Recommended Integration |
|---|---|---|
| **Skill + CLI** (e.g., Codex, Antigravity, verified local non-Instant desktop modes) | **Supported** | Create a directory link/junction to `<PROJECT_ROOT>/LindyAssistant` and call `run_lindy.py` via the Skill |
| **ChatGPT Instant mode** (desktop app) | **Not verified (`2026-12-26`)** | Installing/selecting a plugin does not guarantee local tool access; use Codex or a verified local non-Instant mode instead (see `DECISIONS.md` `D-026`) |
| **CLI only** (terminal access, no native Skill) | **Supported** | Run `python "<PROJECT_ROOT>/LindyAssistant/run_lindy.py" <cmd> --json` directly |
| **MCP only (no CLI)** | **Not natively supported** | Lindy Assistant does **not** ship an MCP Server; report this limit clearly instead of claiming support |
| **File read / web chat only** | Docs only | Cannot execute the CLI or access SQLite; give step-by-step manual commands and ask the user to paste output |

Also check:
- **Network / downloads**: If offline, use a user-provided archive or local directory.
- **Symlinks / junctions**: If disallowed, never copy `SKILL.md` alone—use direct CLI mode.
- **Vision**: If unsupported, honestly report images as unread.
- **OS & shell**: PowerShell `$env:APPDATA` · CMD `%APPDATA%` · POSIX `$HOME` (**on Linux/macOS or any environment without `APPDATA`, always pass `--data-root <DIR>`**; default mode and `--trial` rely on `APPDATA`).
- **Note directory layout**: Confirm the target contains `pages/` or `journals/` (flat arbitrary folders are not scanned; Tine is optional—see [EXTERNAL-TOOLS.md](EXTERNAL-TOOLS.md)).
- **Admin privileges**: Never elevate permissions; stick to user-level and temporary directories.

## 2. Check for an Existing Installation (Reuse First)

1. Verify `<PROJECT_ROOT>` contains `LindyAssistant/SKILL.md`, `LindyAssistant/run_lindy.py`, and `lindy_assistant/__main__.py`.
2. If present, run the **read-only** setup check (does not create or modify links):
   ```powershell
   python "<PROJECT_ROOT>/scripts/setup_check.py"
   ```
3. If `points_to_repo: true` and `python_supported: true`, **reuse it** and jump to step 6.
4. For an existing shared data instance, check `instance_id`, `version`, and `schema_version` via `status --json` to avoid mixing stores.

## 3. Check Python and `sqlite3`

- **Windows**: `python` → `py -3` → `python3` · **Linux / macOS**: `python3` → `python`.
- Verify: `<PY_BIN> -c "import sys, sqlite3; print(sys.version_info[:3], sqlite3.sqlite_version)"`
- If missing or older than 3.10, direct the user to [python.org/downloads](https://www.python.org/downloads/) (do not auto-install or edit global `PATH`). If `sqlite3` is missing, prompt them to install the system's standard library package.

## 4. Obtain the Full Repository

- **With Git**: Clone into the user-specified parent directory: `git clone "<REPO_URL>" "<PROJECT_ROOT>"`.
- **Without Git**: Extract a user-provided ZIP/archive (Git downloads: [git-scm.com](https://git-scm.com/)).
- Confirm `LindyAssistant/`, `lindy_assistant/`, `scripts/`, and `examples/` are all present.

## 5. Wire the Skill Entry or Use CLI Mode

- **Skill-capable clients** (Codex / Antigravity paths and link commands are in [INSTALLATION.md](INSTALLATION.md)): Link to the single physical source of truth instead of copying files.
- **No Skill / no link support**: Record `<PROJECT_ROOT>/LindyAssistant/run_lindy.py` as the CLI launcher (see [AGENT-ONBOARDING.md](AGENT-ONBOARDING.md)).
- **Unknown clients**: Do not guess Skill paths—check official docs first, or fall back to CLI mode.
- **External tools**: Strictly optional; core mode returns `ok: true` without them. See [EXTERNAL-TOOLS.md](EXTERNAL-TOOLS.md).

## 6. Run the One-Command Synthetic Verification

From any directory:

```powershell
python "<PROJECT_ROOT>/scripts/demo.py" --json
```

Using only the stdlib and the fictional `examples/demo_garden/` sample, it creates a unique temp dir, runs environment checks, registration, scoping, scanning, authorized read, excluded-page blocking, candidate ingest, cross-process recall, and checkpoint save/resume via the real CLI, then cleans up only that temp dir. `"ok": true` means pass (full command list: [CLI-REFERENCE.md](CLI-REFERENCE.md)).

## 7. Report, Uninstall, or Reconnect After Moving

Summarize: OS/shell, Python & `sqlite3` status, repo path and integration mode (Skill or CLI), optional tools missing, synthetic test result, and confirm **no private notes or production stores were touched without authorization**.

**After uninstalling or moving the repo (preserving long-term data):**
1. Remove only the broken client Skill link (never recursively delete the repo or `<APPDATA>\LindyAssistant`).
2. Run the **read-only** check to spot broken entries (`setup_check.py` does **not** recreate links):
   ```powershell
   python "<NEW_PROJECT_ROOT>/scripts/setup_check.py"
   ```
3. Using `client_links`, **manually recreate** the link to `<NEW_PROJECT_ROOT>/LindyAssistant` per [INSTALLATION.md](INSTALLATION.md) (or switch CLI calls to the new path).
4. **Re-run** `setup_check.py` and confirm `points_to_repo: true`.
5. Run `status --data-root "<DATA_ROOT>" --json` to verify `instance_id` and existing data. For cross-machine migration, see [MULTI-AGENT-AND-MIGRATION.md](MULTI-AGENT-AND-MIGRATION.md).
