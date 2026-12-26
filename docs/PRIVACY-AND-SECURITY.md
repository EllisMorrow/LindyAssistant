[English](PRIVACY-AND-SECURITY.md) · [简体中文](PRIVACY-AND-SECURITY.zh-CN.md)

# Privacy & Security

Lindy Assistant is built to keep your personal knowledge, rules, and embeddings under your direct control on your own machine — while being honest about what an application-layer tool can and cannot guarantee.

---

## 1. Local-First Storage vs. Cloud Host AI

- **Stored locally**: All notes remain untouched and read-only inside `<GRAPH_DIR>`. The SQLite knowledge store (`state.db`), permission rules, checkpoints, FTS5 index, optional relation index (`relations_<graph_id>.sqlite`), and optional semantic vector index live outside the repository under `<DATA_ROOT>` and `<CACHE_ROOT>`.
- **Local storage ≠ offline inference**: Lindy Assistant itself has **no built-in LLM** and makes **no background network calls**. The optional relation index (`index-build`) is pure stdlib SQLite with zero LLM and zero semantic model loading. However, if your connected host AI client (Codex, Gemini CLI / Antigravity, Claude Code, etc.) uses a cloud model, **any note text, recall output, or image you authorize it to read is sent to that model provider** under their privacy policy.
- **Test safely first**: When evaluating a new AI client, start with the fictional `examples/demo_garden/` dataset via `python scripts/demo.py` or a dedicated `--trial` store.

---

## 2. Zero Telemetry, Zero Ports, Zero Background Services

- **No telemetry or analytics**: No usage pings, crash uploads, cloud accounts, or update checks.
- **No listening network ports**: Core commands operate purely on local files and SQLite (WAL). Even the optional offline semantic worker listens **only** on local OS IPC:
  - Windows: Named Pipe (`\\.\pipe\LindyAssistant-Sem-<key>`, `AF_PIPE`).
  - macOS / Linux: User-scoped Unix domain socket (`/tmp/lindy_sem_<uid>_<key>.sock`, `AF_UNIX`).
- **No OS services or autostart**: Nothing registers as a Windows service, launch daemon, scheduled task, or startup entry. The optional semantic worker starts only on demand and exits cleanly after 30 minutes of idle time (or immediately when `semantic-idle --minutes 0` is set).

---

## 3. Semantic Worker IPC & `authkey` Handling

- Each worker launch generates a fresh random 128-bit (`secrets.token_hex(16)`) `authkey`.
- The key is delivered **exclusively through `stdin`** (`--authkey-stdin`), which is closed immediately after handoff — it is **never** passed on the command line (`argv`), where other processes could inspect it.
- On POSIX systems, the worker state file is restricted to owner-only permissions (`0600`).
- The worker is a **strictly stateless text encoder**: it accepts text strings and returns normalized `float32` vectors. It never opens `state.db`, never caches note bodies, and never reads permission rules.

---

## 4. Model Weights & User Data Boundaries

- **Model weights are never committed to Git**: `resolve_model_root()` enforces `is_inside_repo()` and refuses to place downloaded or imported models inside `<PROJECT_ROOT>`.
- **No implicit downloads**: `status`, `doctor`, `resume`, `recall`, and `semantic-status` never access the network. Downloads happen only when the user explicitly approves `semantic-install --approve-download`. All files are verified against pinned SHA-256 digests before atomic installation.
- **Your data is never GPL-licensed**: The `GPL-3.0-only` license covers the **Lindy Assistant source code only**. Your notes, SQLite databases, backups, knowledge entries, manual corrections, and derived Markdown files remain solely yours under whatever terms you choose.

---

## 5. Secrets, Backups & Application-Layer Limits

- **Secret filtering**: Dialogue-memory ingestion and `backup-export --include-user-tools` scan for secret/credential patterns and refuse matches without echoing the secret value back. Still, never store plaintext API keys, tokens, or passwords in `config.json`, `USER_TOOLS.md`, or notes.
- **Backup safety**: `backup-export` ZIP archives contain your personal knowledge, manual corrections, and scope rules. Store them privately outside Git and avoid syncing a live WAL-mode `state.db` over cloud drive clients.
- **Application-layer boundary**: Scope rules (`core` / `progressive` / `reference` / `catalog_only` / `exclude`) govern **operations performed through Lindy Assistant**. They cannot sandbox an AI agent that holds direct OS-level filesystem permissions. See [PERMISSIONS.md](PERMISSIONS.md).
- **Reporting security issues**: Never attach private notes, real paths, databases, or credentials to bug reports. Use minimal synthetic reproduction steps. See [SECURITY.md](../SECURITY.md).
