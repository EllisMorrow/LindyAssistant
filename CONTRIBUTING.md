# Contributing to Lindy Assistant

Thank you for contributing to Lindy Assistant (`v0.4.0`, schema `v11`).

## 1. Core Principles

- **Minimal, sufficient changes**: Solve real problems clearly and maintainably; avoid speculative abstractions.
- **Stdlib-first core**: The core runtime depends only on the Python 3.10+ standard library and built-in SQLite—no third-party runtime dependencies or always-on background services.
- **Strict privacy isolation**: Never commit real notes, personal cases, usernames, local absolute paths, graph/instance IDs, credentials, local databases, or model weights (`*.onnx`, `*.gguf`, `*.safetensors`, `*.part`). Always use placeholders (`<PROJECT_ROOT>`, `<GRAPH_DIR>`, etc.) and fictional examples (gardening, baking, equipment maintenance).

## 2. Pre-Commit Checks

```powershell
# Environment & link check
python scripts/setup_check.py

# Bilingual docs check (pairs, top language switches, relative links, Mermaid fences)
python scripts/check_i18n_docs.py

# Privacy & model-weight guard on staged changes
python scripts/privacy_check.py --staged --check-identity

# Run all 50 isolated synthetic test suites (temp dirs only)
Get-ChildItem tests\test_*.py | ForEach-Object { python $_.FullName }
```

Enable the optional local pre-commit hook: `git config --local core.hooksPath .githooks`. Never bypass `scripts/privacy_check.py` with `--no-verify`.

## 3. Bilingual Doc-Sync Checklist

When changing CLI flags, config fields, scope rules, defaults, or behavior boundaries:

- [ ] Update **both** the English primary `<FILE>.md` and Simplified Chinese `<FILE>.zh-CN.md` in the same commit/PR (see [docs/GLOSSARY-AND-I18N.md](docs/GLOSSARY-AND-I18N.md)).
- [ ] Preserve the single-line top language switch (`English · 简体中文` linking to the paired `.md` and `.zh-CN.md` files) on both files.
- [ ] Check `docs/CLI-REFERENCE.md`, `docs/CHANGELOG.md`, `PROGRESS.md`, and `LindyAssistant/SKILL.md` if behavior or flags changed.
- [ ] Never translate JSON machine keys, enum values, `LICENSE` verbatim text, or stored user content.
- [ ] Run `python scripts/check_i18n_docs.py` and confirm 0 issues.

## 4. License

Lindy Assistant is licensed under **`GNU General Public License v3.0 only` (`SPDX-License-Identifier: GPL-3.0-only`)**—see [LICENSE](LICENSE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). By submitting a contribution, you agree to distribute it under the same license.
