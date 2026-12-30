# AGENTS.md — Agent Entry & Routing Guide

> **Positioning**: Lindy Assistant (`v0.8.0`, schema `v11`, `REL_INDEX_VERSION=1`, `GPL-3.0-only`) is an **AI Skill paired with a lightweight local Python runtime** for personal long-term knowledge and memory (CLI works standalone; no built-in LLM; copying `SKILL.md` alone does not run).  
> Keep this file short. Identify your role and load **only** the docs you need.  
> **Bilingual docs**: English primary `*.md` · Simplified Chinese `*.zh-CN.md` (load only one language of `LEARNING_GUIDE` per session; glossary: [docs/GLOSSARY-AND-I18N.md](docs/GLOSSARY-AND-I18N.md)).

## 1. Choose Your Role

| Role | Read first | Skip by default |
|---|---|---|
| **User / Runtime Agent** (recall, learn, resume tasks, research notes) | 1. [docs/AGENT-SETUP.md](docs/AGENT-SETUP.md) (first setup)<br>2. [docs/AGENT-ONBOARDING.md](docs/AGENT-ONBOARDING.md)<br>3. [LindyAssistant/SKILL.md](LindyAssistant/SKILL.md)<br>4. As needed: [LindyAssistant/LEARNING_GUIDE.md](LindyAssistant/LEARNING_GUIDE.md) (or `.zh-CN.md`) · [docs/CLI-REFERENCE.md](docs/CLI-REFERENCE.md) · [docs/EXTERNAL-TOOLS.md](docs/EXTERNAL-TOOLS.md) · [docs/EXTENDING-TOOLS.md](docs/EXTENDING-TOOLS.md) | `PROGRESS.md`, `DECISIONS.md`, source code & tests |
| **Maintainer / Contributor / Reviewer Agent** | 1. [PROGRESS.md](PROGRESS.md)<br>2. [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)<br>3. [DECISIONS.md](DECISIONS.md) *(read **D-026** before Instant/MCP/Plugin work; **D-027** before structured-research work)*<br>4. [docs/CLI-REFERENCE.md](docs/CLI-REFERENCE.md) · [docs/STRUCTURED-RESEARCH.md](docs/STRUCTURED-RESEARCH.md)<br>5. For docs/releases: [CONTRIBUTING.md](CONTRIBUTING.md) · [docs/GLOSSARY-AND-I18N.md](docs/GLOSSARY-AND-I18N.md) · [docs/OPEN-SOURCE-READINESS.md](docs/OPEN-SOURCE-READINESS.md) | Private notes & out-of-repo user data dirs |

## 2. Unified Launcher

- **Zero-`PYTHONPATH` Skill entry**: `python "<SKILL_DIR>/run_lindy.py" <cmd> ...`
- **Direct repo entry**: `python "<PROJECT_ROOT>/LindyAssistant/run_lindy.py" <cmd> ...`
- **Environment isolation**: Use `--trial` for trials or `--data-root <DIR>` for custom stores. **Never** touch production stores without authorization.

## 3. Hard Constraints

1. **Zero private data in repo**: Never include real notes, personal cases, usernames, real paths, graph/instance IDs, credentials, DBs, or model weights. Use placeholders (`<PROJECT_ROOT>`, `<GRAPH_DIR>`, `<APPDATA>`, `<LOCALAPPDATA>`, `<SKILL_DIR>`).
2. **`exclude` always wins**: Never read, store, send to a model, or echo `exclude` content; never send `catalog_only` bodies to a model; never bypass via refs, embeds, counts, or derived files.
3. **Read-only originals & external tools**: Never modify source notes, attachments, or external tools (Tine, Caelune, QuickKV, custom CLIs/MCPs).
4. **Honest writes & authorization**: `status`, `doctor`, `graph-list`, `rules-show`, `task-list`, `task-show`, and `recall` are read-only and never initialize uninitialized dirs/DBs (see [docs/AGENT-ONBOARDING.md](docs/AGENT-ONBOARDING.md)). Never register graphs, switch production stores, relax rules, write knowledge, or pass `--force` without authorization.
5. **Evidence honesty**: Separate verified/measured facts, synthetic tests, source/doc facts, untested claims, and hypotheses; separate formal knowledge, candidates, and manual corrections; report images unread without vision.
6. **Optimistic-lock revisions**: Before revising knowledge or manual corrections, fetch the full 36-char `knowledge_id` and latest `revision` via `recall --id` and pass `--revise-id <FULL_ID> --expected-rev <N>`. Short IDs are query-only.
7. **Bilingual doc sync**: Update both `.md` and `.zh-CN.md` when changing CLI flags, config formats, or behavior boundaries, and verify with `scripts/check_i18n_docs.py`.

## 4. Verification Commands (Synthetic & Isolated)

- Setup & links: `python scripts/setup_check.py`
- Bilingual docs check: `python scripts/check_i18n_docs.py`
- Privacy & model-weight check: `python scripts/privacy_check.py --staged --check-identity` (hook: `git config --local core.hooksPath .githooks`; never use `--no-verify`)
- Core regression spot-checks: `python tests/test_p0_loop.py` · `python tests/test_p3_3.py` · `python tests/test_p3_3_4.py`
- Full suite: run all `60` synthetic test suites (`tests/test_*.py`, isolated temp dirs; automated across Ubuntu `3.10`/`3.13`, Windows `3.10`/`3.13`, and macOS `3.12` via `.github/workflows/ci.yml`)
