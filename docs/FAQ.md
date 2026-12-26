[English](FAQ.md) · [简体中文](FAQ.zh-CN.md)

# Frequently Asked Questions (FAQ)

**Q: Do I need an API key, account, or cloud service?**  
No. Lindy Assistant runs 100% locally with the Python 3.10+ standard library and built-in SQLite. You bring whichever AI agent you already use (Codex, Gemini, Claude Code, etc.).

**Q: Is the semantic model required?**  
No. Basic mode uses SQLite FTS5 + sparse retrieval cues with zero ML packages. `Xenova/bge-m3` INT8 ONNX (~586 MB / 558 MiB + ~150 MiB isolated deps) is purely optional, never auto-downloaded, and auto-releases memory after 30 minutes idle.

**Q: Why shouldn't I copy just `SKILL.md` (or rely on `npx skills add` alone)?**  
`SKILL.md` tells the AI how to behave, while `run_lindy.py` and `lindy_assistant/` provide the actual storage, permission checks, search, revisions, and backups. Use `scripts/install.py` to link the full repository cleanly.

**Q: Does GPL-3.0-only open-source my personal notes or knowledge database?**  
No. GPL-3.0-only applies only to the program code you redistribute. Your notes, images, SQLite database, configs, and checkpoints remain strictly private and outside the repository.

**Q: Can Lindy Assistant work with non-trading / everyday notes?**  
Yes. It is domain-agnostic — software engineering postmortems, research notes, reading lists, gardening, cooking, hardware maintenance, and more.

**Q: Does it automatically read my whole vault or chat history?**  
No. Reading requires explicit scope rules (`core` / `progressive` / `reference` / `catalog_only` / `exclude`). There is no background chat listener or filesystem watcher.

**Q: Does high semantic similarity mean two notes agree logically?**  
No. Dense embeddings score negated opposites highly (~0.73 on `bge-m3`). Semantic search only retrieves candidates; always verify negations, conditions, exceptions, and manual corrections.

**Q: Can Lindy Assistant run in ChatGPT Instant mode or plain web chat?**  
Full operation requires an AI environment that can run local Python commands. Installing a plugin or seeing a Skill option does not guarantee local execution—permissions can differ across modes inside the same desktop app. In our `2026-12-26` Windows desktop test (ChatGPT/Codex unified client `26.1218.6710.0`, personal Plus plan), **Codex mode** and tested **local non-Instant ChatGPT workflows** ran local Skills, whereas **Instant mode** did not expose local execution or MCP tools (not all non-Instant models or future versions were tested). Use a mode verified to execute local Skills; see `DECISIONS.md` (`D-026`).

**Q: Does it support macOS and Linux?**  
Yes for the Python core (`v0.7.1+`): Ubuntu Linux (`3.10`, `3.13`) and macOS Apple Silicon (`3.12`) pass `56/56` automated GitHub Actions CI suites using native XDG / `~/Library/` paths and symlink installers. Windows 10/11 desktop integration is fully verified on the maintainer's host; macOS/Linux desktop agent clients, Intel Mac, and real `bge-m3` model runs on macOS/Linux remain untested.
