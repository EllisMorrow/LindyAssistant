[English](OPEN-SOURCE-READINESS.md) · [简体中文](OPEN-SOURCE-READINESS.zh-CN.md)

# Open-Source Readiness Checklist

> Generic, redacted release checklist—contains no private details or personal data.  
> Release strategy: single repository `EllisMorrow/LindyAssistant` under **`GPL-3.0-only`**, with model weights and user data strictly excluded from Git.

## 1. Privacy & Git History

- [x] Tracked files audited (no real names, usernames, emails, local paths, private notes, attachments, IDs, or credentials).
- [x] `.gitignore` and `scripts/privacy_check.py` exclude DBs, backups, logs, caches, real configs, model weights (`*.onnx`/`*.gguf`/`*.safetensors`/`*.part`), `.venv/`, and `.worker_*`.
- [x] Reachable Git history, author/committer emails, branches, tags, and assets reviewed.
- [x] No private experiment reports or screenshots in repository assets.

## 2. Licensing & Compliance

- [x] License explicitly set to **`GPL-3.0-only`** (not `or-later`) with verbatim [../LICENSE](../LICENSE).
- [x] Core runtime confirmed zero third-party dependencies (Python 3.10+ stdlib + built-in SQLite).
- [x] Optional offline models, isolated venv deps, and external tools (Tine, Caelune, QuickKV, etc.) stay outside the repo under their own licenses (see [../THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md)).

## 3. Configs, Examples & Bilingual Docs

- [x] Templates such as `config.example.json` use placeholders and fictional examples only.
- [x] `README.md` / `README.zh-CN.md` clearly state positioning, boundaries, no built-in LLM/vision, and data ownership.
- [x] `docs/AGENT-ONBOARDING.md`, `docs/CLI-REFERENCE.md`, and `docs/INSTALLATION.md` onboard new users and third-party agents.
- [x] Paired `.md` / `.zh-CN.md` language switches, relative links, images, and Mermaid fences checked via `scripts/check_i18n_docs.py`.
- [x] Known limits stated honestly (no native MCP server, no offline two-way cloud sync, image hashes prove file identity not visual understanding, one role per evidence block).

## 4. Reproducible Setup & Testing

- [ ] Re-verify `scripts/setup_check.py` and `LindyAssistant/run_lindy.py` on a fresh machine with no chat history.
- [ ] Verify paths containing spaces and non-ASCII characters across target OS shells.
- [ ] Pass all `50` synthetic test suites (`tests/test_*.py`) in isolated temp directories.
- [ ] Label untested platforms (e.g., Linux/macOS) honestly until tested.

## 5. Community & Release Hygiene

- [x] English `CONTRIBUTING.md`, `SECURITY.md`, and bilingual doc-sync workflow in place.
- [ ] Document version release cadence and SQLite schema backward-compatibility policy (auto-backup & rollback).
- [ ] Run a zero-context third-party read-only review before major public milestones.
