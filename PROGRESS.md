# PROGRESS.md — Current Project Baseline

> Baseline: **`v0.5.1`** (SQLite schema **`v11`**, `FTS_INDEX_VERSION="4"`, `REL_INDEX_VERSION=1`, license **`GPL-3.0-only`**) — Decoupled opt-in relation-index authorization (`index-auth`), proactive `read` relation hints, 59× faster `os.scandir` incremental maintenance (`299 ms` no-op on 13k pages), and safe cooldown-aware auto-refresh.

## Current Status

- **Core architecture**: AI Skill entry + lightweight local Python 3.10+ stdlib runtime + SQLite (WAL) + derived Markdown (**zero third-party core dependencies**). Optional isolated `.venv` runs an out-of-repo offline semantic model (default `Xenova/bge-m3` INT8 ONNX; weights never committed; on-demand `AF_PIPE`/`AF_UNIX` resident worker, 30-minute idle auto-release, no network ports or background daemons).
- **Ready capabilities**: Five-class scope rules with authorization ceiling, decoupled opt-in relation-index authorization (`index-auth`, `48` CLI subcommands), instant revocation isolation, multi-evidence and image SHA-256 tracking, dialogue memory (`__dialogue__`) with explicit promotion gate, optimistic-lock revisions and non-destructive retraction, FTS5 with stable `fts_rowid_map` + Stage-C negation/modifier safeguards + sparse retrieval cues + `stale_cues` notices, layered proactive recall (L0–L3) + read-only dynamic `resume`/`state_token` + single-hop `rel` / `f.corr` / `f.sup_by` / `f.ss` hints, auto-incremental offline hybrid semantic RRF retrieval (verified official & mirror download sources, 7-day prompt snooze), checkpoint free-text redaction, cross-file snapshot-consistent backups & migration, and pre-commit privacy + model-weight checks (`scripts/privacy_check.py` + `.githooks/pre-commit`).
- **Internationalization (EN/ZH)**: English-primary documentation (`*.md`) paired with Simplified Chinese counterparts (`*.zh-CN.md`), single-line top language switches, official glossary ([docs/GLOSSARY-AND-I18N.md](docs/GLOSSARY-AND-I18N.md)), and stdlib checker (`scripts/check_i18n_docs.py`). `SKILL.md` stays a single canonical English-core file with bilingual triggers; `LICENSE` stays English-only verbatim.
- **Regression tests**: **`53` synthetic test suites** (`tests/test_*.py`), all running in isolated temp directories (including two 13,000-page relation-index benchmarks).
- **License**: **`GNU General Public License v3.0 only` (`SPDX-License-Identifier: GPL-3.0-only`)** — see [LICENSE](LICENSE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Next Direction

- Driven by long-term real-world usage around the Level 1–6 capability framework (see [README.md](README.md) and [docs/ROADMAP.md](docs/ROADMAP.md)), evolving conservatively without piling on heavy infrastructure.
- **2026-12-26 client study (`D-026`)**: ChatGPT Instant integration (native Skill, Skill+CLI plugin, and local `stdio` MCP plugin) was tested and archived in [DECISIONS.md](DECISIONS.md#d-0262026-12-26chatgpt-instant-本地-skill-与-mcp-接入可行性研究及暂缓开发决策); formal MCP/plugin development stays deferred until platform triggers change.
