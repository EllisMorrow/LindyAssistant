[English](INSTALLATION.md) · [简体中文](INSTALLATION.zh-CN.md)

# Installation, Deployment, Upgrade & Removal

The core installation requires Python and the full repository. Structured research requires separate opt-in and authorization. Use QuickKV v2.1.3 and Lindy Engine v0.3.10 for the full integration. [Structured research guide](STRUCTURED-RESEARCH.md)

> **What Lindy Assistant is**: An **AI Skill** paired with a lightweight local **Python 3.10+ package** in the same repository. Copying `SKILL.md` alone does not work — the CLI has no built-in LLM and relies on the sibling `run_lindy.py` and parent `lindy_assistant/` package.  
> **Related docs**: [AGENT-SETUP.md](AGENT-SETUP.md) (AI-guided setup) · [EXTERNAL-TOOLS.md](EXTERNAL-TOOLS.md) (optional external tools) · [EXTENDING-TOOLS.md](EXTENDING-TOOLS.md) (custom MCP/CLI adapters) · [SEMANTIC-MODELS.md](SEMANTIC-MODELS.md) (optional offline embeddings).  
> **License**: `GPL-3.0-only` ([github.com/EllisMorrow/LindyAssistant](https://github.com/EllisMorrow/LindyAssistant)). Model weights and personal data are never committed to Git. **Basic mode uses zero third-party Python dependencies** (stdlib only).

---

## 1. Requirements

- **Python 3.10+** (3.11–3.13 recommended; verify with `python --version` or `python3 --version`). Built-in `sqlite3` is included.
- **Git** *(optional)* — only needed to clone or pull updates; a downloaded ZIP archive works directly.
- **Platform support status**:
  - **Windows 10/11 (x64)**: Fully verified on maintainer host + CI automated (`Python 3.10`, `3.13`, `56/56` suites).
  - **Linux (Ubuntu x64)**: CI automated (`Python 3.10`, `3.13`, `56/56` suites, XDG dirs, symlink installer tested). Desktop client apps and real `bge-m3` model remain untested in CI.
  - **macOS (Apple Silicon `arm64`)**: CI automated (`Python 3.12`, `56/56` suites, `~/Library/` dirs, symlink installer tested). Desktop client apps and real `bge-m3` model remain untested in CI.
  - **macOS (Intel `x86_64`)**: Theoretically compatible, untested.
  - **Default directories (`v0.7.1+`)**: No need to pass `--data-root` on macOS/Linux anymore! Lindy automatically resolves Windows `%APPDATA%`/`%LOCALAPPDATA%`, macOS `~/Library/Application Support`/`~/Library/Caches`, and Linux `$XDG_DATA_HOME`/`$XDG_CACHE_HOME`/`$XDG_CONFIG_HOME` (keeping any existing legacy `APPDATA` store untouched on upgrade).
- **Note folder layout**: The scanner recursively indexes `.md` files inside `<GRAPH_DIR>/pages/` and `<GRAPH_DIR>/journals/` only (loose root `.md` files and arbitrary folder names are ignored). For `v0.5.0` multi-format relation indexing (`index-build`), Logseq file-based, Tine, Obsidian (v1.9+ YAML), generic Markdown, and mixed vaults are supported natively; **Logseq DB-only (`db.sqlite`) vaults are explicitly rejected (`logseq_db_unsupported`)**. Tine is optional — see [EXTERNAL-TOOLS.md](EXTERNAL-TOOLS.md).

---

## 2. Quick Install (Recommended)

Keep a **single physical copy** of the repository at `<PROJECT_ROOT>` and link `<PROJECT_ROOT>/LindyAssistant` into each AI client's Skill folder. Never copy multiple standalone versions of `LindyAssistant/`.

```powershell
# Windows (PowerShell) — auto-detects Codex, Antigravity, Gemini CLI, Claude Code
.\install.ps1
# Or preview / target a specific client:
python scripts/install.py --client auto --dry-run
python scripts/install.py --client codex
```

```sh
# macOS / Linux (POSIX shell; stdlib-compatible, desktop link behavior unverified on host)
./install.sh --client auto
# Or invoke Python directly:
python3 scripts/install.py --client claude --dry-run
```

Supported `--client` values: `auto` (default — detects existing `~/.codex`, `~/.gemini/config`, `~/.gemini`, `~/.claude` roots), `all`, `codex`, `antigravity`, `gemini`, `claude`, or pass `--target-dir <DIR>` for a custom skills directory.

> **Important note on `npx skills add`**: Generic skill installers copy only the `LindyAssistant/` skill subfolder and **do not** include the parent `lindy_assistant/` Python package. Because `SKILL.md` requires the local Python backend to store, permission-check, and recall knowledge, **do not rely on `npx skills add` alone**. Clone/extract the full repository and run `scripts/install.py` (or `install.ps1` / `install.sh`).

### Verify your setup

```sh
cd "<PROJECT_ROOT>"

# 1. Read-only environment and link check (modifies nothing)
python scripts/setup_check.py

# 2. Zero-config synthetic demo using fictional gardening notes (auto-cleaned temp dir)
python scripts/demo.py

# 3. Optional core self-checks
python tests/test_p0_loop.py
python tests/test_p3_3_4.py
```

Confirm `points_to_repo: true` in `setup_check.py`, then restart your AI client or open a new session.

---

## 3. Manual Skill Linking (Windows Junctions / POSIX Symlinks)

If you prefer creating links manually instead of running `scripts/install.py`:

```powershell
# Windows (Codex / Antigravity / Claude Code)
cmd /c mklink /J "%USERPROFILE%\.codex\skills\LindyAssistant" "<PROJECT_ROOT>\LindyAssistant"
cmd /c mklink /J "%USERPROFILE%\.gemini\config\skills\LindyAssistant" "<PROJECT_ROOT>\LindyAssistant"
cmd /c mklink /J "%USERPROFILE%\.claude\skills\LindyAssistant" "<PROJECT_ROOT>\LindyAssistant"
```

```bash
# macOS / Linux (POSIX symlinks)
ln -s "<PROJECT_ROOT>/LindyAssistant" "$HOME/.codex/skills/LindyAssistant"
ln -s "<PROJECT_ROOT>/LindyAssistant" "$HOME/.claude/skills/LindyAssistant"
```

> **Naming note**: The folder remains `LindyAssistant/` while `SKILL.md` declares `name: lindy-assistant` to keep existing Windows client junctions intact without breaking installed users.

Clients without native Skill support can call the CLI directly:

```sh
python "<PROJECT_ROOT>/LindyAssistant/run_lindy.py" status --json
```

> **Shell syntax reminder**: PowerShell uses `$env:APPDATA`, CMD uses `%APPDATA%`, and POSIX shells use `$HOME`.

---

## 4. Data & Config Locations (Outside the Repo)

| Environment | `data_root` | `cache_root` |
|---|---|---|
| Trial (`--trial`) | `<APPDATA>/LindyAssistant-Trial` | `<LOCALAPPDATA>/LindyAssistant-Trial` |
| Custom (`--data-root <DIR>`) | `<DIR>` | `<DIR>/cache` (unless overridden in `config.json`) |
| Production (default) | `<APPDATA>/LindyAssistant` | `<LOCALAPPDATA>/LindyAssistant` |

Copy `config.example.json` to `<DATA_ROOT>/config.json` to configure optional external tools or `query_aliases`. **Never** commit real paths, configs, or databases into Git.

---

## 5. Upgrading & Multi-Client Consistency

1. Back up long-term assets first with `backup-export`.
2. Pull or replace the code under `<PROJECT_ROOT>` (because every Skill client links to the same physical directory, relinking is usually unnecessary).
3. Run `status --json` from each client and confirm matching `version` (`0.5.0`) and `schema_version` (`11`). When a schema migration occurs, `open_store` creates a WAL-safe `state.db.bak-v<N>` backup automatically and refuses to open a newer schema with an older binary.

---

## 6. Recovering After Moving the Repository

If moving `<PROJECT_ROOT>` breaks client links:

```sh
python "<NEW_PROJECT_ROOT>/scripts/setup_check.py"
```

Remove the stale link(s) and re-run `scripts/install.py` from `<NEW_PROJECT_ROOT>` (or recreate the junctions manually). If you moved only your **notes folder** or knowledge store, see [MULTI-AGENT-AND-MIGRATION.md](MULTI-AGENT-AND-MIGRATION.md).

---

## 7. Uninstalling & Cleanup

```sh
# Remove ONLY the Skill link(s) — keeps the repository and all user data intact
python scripts/install.py --uninstall --client all
```

Or manually on Windows (**removes only the junction, never recursively deletes the target**):

```powershell
rmdir "%USERPROFILE%\.codex\skills\LindyAssistant"
rmdir "%USERPROFILE%\.gemini\config\skills\LindyAssistant"
```

Then delete `<APPDATA>/LindyAssistant-Trial` and `<LOCALAPPDATA>/LindyAssistant-Trial` if no longer needed. Only delete your production `<DATA_ROOT>` after confirming you have backed up any knowledge and manual corrections you want to keep.

---

## 8. Optional Offline Semantic Search

Semantic search is **strictly optional** — never installed, enabled, or downloaded automatically, and model weights are never stored in Git. Basic mode works entirely on Python stdlib + SQLite FTS5.

- **Default model**: `Xenova/bge-m3` INT8 ONNX (~585.5 MB / 558.4 MiB, 1024-dim, pinned 64-char SHA-256 hashes), plus ~150 MiB of runtime dependencies (`onnxruntime`, `tokenizers`, `numpy`) installed in a separate out-of-repo `.venv`.
- **Verified sources**: `huggingface` (official), `modelscope` (China mirror, exact SHA-256 match), and `hf-mirror` (China mirror, exact byte/Range match — mainland China download latency was not directly measured from the dev network).
- **Full guide**: See [SEMANTIC-MODELS.md](SEMANTIC-MODELS.md) for checksums, offline import, auto incremental sync, idle worker behavior (30-min default, `0` = immediate release), and the negation similarity caveat.
