# Glossary & Bilingual Documentation Maintenance

[English README](../README.md) · [简体中文 README](../README.zh-CN.md)

## 1. Official Terminology Table

| English | 简体中文 | Notes |
|---|---|---|
| Lindy Assistant | 林迪助手 | Product name |
| Knowledge store | 长期知识库 | Out-of-repo SQLite WAL (`state.db`) + derived Markdown |
| Scope rules | 权限规则 | `core` / `progressive` / `reference` / `catalog_only` / `exclude` |
| Candidate knowledge | 候选知识 | Unapproved distilled knowledge (`status='candidate'`) |
| Manual correction | 人工纠正 | User-explicit correction (`kind='manual_correction'`), protected |
| Formal principle | 正式原则 | User-approved principle (`kind='user_principle'`) |
| Dialogue memory | 对话记忆 | Native `__dialogue__` source without fake note binding |
| Task checkpoint | 任务检查点 | Cross-agent handoff state (`task-save`/`task-show`) |
| Dynamic overview | 动态认知概览 | Read-only `resume --mode daily\|deep` |
| Sparse retrieval cue | 稀疏检索线索 | `alias` / `phenomenon_cue` / `confusable` |
| Decisive difference check | 决定性差异核对 | Six-point check before reusing past experience |
| On-demand resident worker | 按需驻留编码进程 | Stateless `AF_PIPE`/`AF_UNIX` encoder, 30m idle release |
| State token | 状态指纹 | 16-hex SHA-256 of visible authorized state |

## 2. Canonical Document Pairs

Every user/developer guide maintains an English primary (`*.md`) and Simplified Chinese counterpart (`*.zh-CN.md`):
- `README.md` ↔ `README.zh-CN.md`
- `LindyAssistant/LEARNING_GUIDE.md` ↔ `LindyAssistant/LEARNING_GUIDE.zh-CN.md` (load **only one** per session!)
- `docs/<NAME>.md` ↔ `docs/<NAME>.zh-CN.md`

`LICENSE` (official GNU GPL v3.0 text) is kept **English-only verbatim** (never translated).  
`LindyAssistant/SKILL.md` is a **single canonical English-core file** with bilingual EN/ZH trigger descriptions.  
Internal historical logs (`DECISIONS.md`) stay concise without duplicating full prose.

## 3. Sync Rules for Contributors

1. Whenever adding or changing a CLI flag, behavior boundary, or default, update **both** `.md` and `.zh-CN.md` in the same PR/commit.
2. Run `python3 scripts/check_i18n_docs.py` before committing to verify paired files, top language switches, and relative links.
3. Never alter JSON machine keys, enum strings, or stored user content for translation purposes.
