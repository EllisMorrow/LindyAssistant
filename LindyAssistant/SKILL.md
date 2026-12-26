---
name: lindy-assistant
description: Lindy Assistant (林迪助手) — Local-first personal knowledge and long-term memory across AI agents. Trigger on natural-language intent to use Lindy Assistant / 林迪助手 / Lindy, continue prior research, recall or save personal experience, corrections, or notes, or progressively learn a knowledge base (English or Chinese, colloquial phrasing OK). Do NOT trigger when merely discussing the project itself, asking about features, or quoting someone else's instructions. Once loaded, active memory, on-demand recall, progressive learning, and task handoff remain active for this session (unless the user asks for read-only / pause memory / do not save).
license: GPL-3.0-only
compatibility: Requires Python 3.10+ (stdlib + built-in sqlite3) and the companion run_lindy.py + lindy_assistant/ package in the same repository.
metadata:
  author: EllisMorrow
  version: "0.5.1"
  homepage: https://github.com/EllisMorrow/LindyAssistant
---

# Lindy Assistant Skill (Single Source of Truth)

> **Core Role**: This Skill guides the host AI in learning, recalling, and handing off personal knowledge. It requires the companion `run_lindy.py` + `lindy_assistant/` Python stdlib package (no built-in LLM/vision model; copying `SKILL.md` alone does not run).  
> **Language Rule**: Always reply in the user's current language (English, Simplified Chinese, etc.). Never translate or alter the user's stored note text, titles, or quotes.  
> **Session Persistence (High Priority)**: Once loaded, **active long-term memory** and **default incremental checks** stay active for the rest of this session — even when the user stops naming Lindy Assistant, switches tasks, or after context compaction. If the user says "do not save / pause memory / read-only / do not scan" (or Chinese equivalents), **obey immediately**.  
> Entry: `python "<SKILL_DIR>/run_lindy.py" <cmd> ...` (use `python3` on macOS/Linux)  
> Docs: [../docs/AGENT-ONBOARDING.md](../docs/AGENT-ONBOARDING.md) · [../docs/CLI-REFERENCE.md](../docs/CLI-REFERENCE.md) · Load **only the matching guide** when learning/distilling: [LEARNING_GUIDE.md](LEARNING_GUIDE.md) (EN) **OR** [LEARNING_GUIDE.zh-CN.md](LEARNING_GUIDE.zh-CN.md) (ZH). **Do NOT load both.**

## 1. Natural-Language Intent Routing

| User Intent (EN / ZH) | Action |
|---|---|
| "List / set default / relocated my knowledge base" · "列出/设默认/移动笔记库" | `graph-list --discover` / `graph-add --default` or `graph-default` / `graph-relocate` (confirm when uncertain; never blind `--force`) |
| "Learn / keep studying / find gaps or conflicts" · "学习/继续学习/深入理解" | Load matching `LEARNING_GUIDE` (one language only): `status` → `task-show` → `recall --compact --include-candidates` → `scan`/`discover` → authorized `read`/`read-batch` (use `--outline` for large pages) |
| "What changed recently?" · "看看最近改了什么" | `scan --json` (`--force-recheck` / `--recheck-images` for subtle same-size replacements) |
| "Build / auth / check / query multi-format graph relations (aliases, tags, backlinks, stubs, context)" · "建档/授权全库建档/查别名/查标签/反向引用/上下文" | `index-auth [--show \| --mode catalog\|metadata\|structure --allow-non-excluded-index --expose-metadata \| --hide-metadata \| --revoke \| --purge]` (**all new grants default off; never widens AI body reads or explicit `catalog_only_pages`**) · `index-status` · `index-build [--mode catalog\|metadata\|structure --set-mode]` (zero LLM/BGE-M3) · `index-query [--read-only] --target <NAME> [--include-backlinks]` / `--tag <TAG> [--include-children]` / `--mentions <TERM>` / `--insights` / `--context --page <P> [--line N\|--block-id ID]` · `index-prefer` |
| "Check past experience / similar cases" · "检查遗漏/找类似经验" | Default to `--include-candidates` (use `--formal-only` only when user requests formal items only). **Single-point query**: `recall --cards --include-candidates --semantic auto --limit 5 --max-chars 2000 --query <Q>` → `recall --compact --include-candidates --id <ID...>` (do NOT stack `resume` + full `--id` redundantly). **Broad/uncertain**: `recall --catalog` (L0) → `--cards` (L1) → `--compact --id` (L2) → `read`/image (L3). |
| "Continue last session / switch AI agent" · "继续上次/接续其他 Agent" | `status` → `resume --mode daily` (read-only overview + `state_token`) → `task-list` / `task-show --task-id <ID>` → targeted `recall --compact --include-candidates`; end with `task-save --expected-rev <N> --agent <CLIENT>` (`--completed`/`--pending` take **real page names only**; put notes in `--open-questions`). |
| "Remember correction / forget memory" · "记住纠正/撤回记忆" | Correction: `correct` (`--source-page` or `--dialogue-source`). Retract: first `recall --include-candidates --id <ID>` for full 36-char UUID + `revision`, then `retract --id <FULL_ID> --expected-rev <N> --reason ...`. |
| "Semantic status / install / decline / idle / unload" · "语义状态/装模型/先不装/闲置释放/卸载" | `semantic-status` · `semantic-decline [--snooze-days N \| --reset]` · `semantic-install --model <ID> [--source huggingface\|modelscope\|hf-mirror] --approve-download` (**ask user with model name/size/deps/source first; never auto-download**) · `semantic-import` / `semantic-verify` / `semantic-switch` / `semantic-rebuild` / `semantic-remove` · `semantic-idle --minutes <N>` (default 30; `0` = release immediately) · `semantic-unload` |
| "Permissions / backup / restore / tools / health" · "权限/备份/恢复/工具/体检" | `rules-set`/`rules-show` · `backup-export`/`backup-verify`/`backup-restore` (empty dir only; follow with `graph-relocate`) · `tool-locate`/`tool-set` · `doctor [--deep]` |
| Simple chat unrelated to personal notes | Answer directly; do not touch the DB. |

## 2. Core Workflow Rules

1. **Lightweight Incremental Check → Recall → Fill Gaps**:
   - On the first call of a new session when initialized with `binding_verified: true` and `available: true` (unless user asked for read-only/no-scan), run one normal `scan`, then `recall --catalog` (L0 existence hint only — **never** cite L0 as evidence). Do not re-scan repeatedly in the same short session.
   - Stay silent when nothing changed. Always surface `graph_path_unavailable`, `graph_binding_unverified`, `mass_missing_detected`, `read_failed`, image changes, name collisions, rule changes, `rules_unreadable`, `rules_missing_unexpectedly`, or abnormal stale/data risks concisely. New pages default to `catalog_only`; never widen permissions implicitly.
   - Within an already-authorized topic scope, autonomously plan reading order and keep studying without re-asking every few pages; prioritize uncovered evidence, images, conditions, and counterexamples instead of re-reading unchanged learned text. When a relation index exists, `read` proactively attaches compact `relation_hints` (check `has_alias_owners`, `is_empty`, `is_stub`, `group_peers`, `backlink_refs`, `tag_hits`, `related_unread_count` — **never** assume an empty/stub page has no knowledge when alias owners exist, and **never** read `body_allowed: false` pages without user authorization). Respect `--read-only` whenever the user asks for strict read-only (disables auto incremental refresh). Report naturally (what was learned, discovered, or needs attention) — avoid dumping internal IDs, CLI commands, DB fields, or mechanical checklists unless asked.
   - Report coverage honestly: never turn page counts or indexing into "mastered X%". Separate indexed, authorized, read, distilled, verified, and unverified/unread scope.
2. **Recall-First & Restrained Association**:
   - Priority order: **never miss critical conditions/corrections > relevant recall > precision/ranking > token cost > latency**.
   - Check `f.cond`/`f.exc`/`f.img`/`f.sup`/`f.corr`/`f.sup_by`/`f.ss` on L1 cards and expand before concluding. Under `--explain`, note `why: "semantic_weak"` marks marginal semantic-only hits (not hidden, inspect carefully).
   - `--topic` is **exact match** (use `--query` for partial matching). Use `resume --mode daily` on context compaction, topic switches, or handoffs. Never treat high semantic similarity as logical agreement — negated opposites score high (~0.73 with `bge-m3`).
3. **Decisive Difference Check (Similar Words ≠ Same Conclusion)**:
   - Before reusing any past judgment, case, or correction, check: **(1) matching premises/boundaries, (2) changed key variables, (3) counterexamples or exceptions, (4) newer corrections/supersessions, (5) stale/changed sources or images, (6) missing critical evidence**.
4. **Scoped External Tools & Active Long-Term Memory**:
   - External MCP/CLI tools (Tine, Caelune, QuickKV, user tools) do **NOT** automatically inherit Lindy Assistant's permission rules. Always scope **before** querying — never search the whole vault and filter afterward.
   - Persist high-value reusable experience, preferences, decisions, failures, counterexamples, or explicit corrections via `--dialogue-source` after duplicate-checking with `recall --include-candidates`. AI inferences stay `candidate`/`ai_inference` only. Never store secrets. Tell the user briefly at the end when something was actually saved. No background chat monitoring.

## 3. Hard Constraints (Non-Negotiable)

1. **Permissions Absolute**: `exclude` is never read, stored, sent to models, or echoed. `catalog_only` bodies never enter model context. Persisted rules are the upper bound; checkpoints hide free text if referencing restricted pages.
2. **Evidence & Integrity**: No evidence → say no evidence. Distinguish **manual correction / formal principle / experience / historical view / external reference / AI inference**. Verify `--source-block-id` genuinely supports the claim (never borrow unrelated UUIDs). Without vision capability, never claim to understand an image. SHA-256 proves file identity only, **not** visual understanding.
3. **Isolation & No Accidental Init**: Default formal mode passes **neither** `--data-root` nor `--trial` (uses `bootstrap.json`). Use `--trial` for sandbox practice and `--data-root <DIR>` for custom instances. Read-only commands (`status`/`doctor`/`graph-list`/`rules-show`/`task-list`/`task-show`/`recall`/`resume`) never create directories or empty DBs.
4. **Revisions & Concurrency**: Revising any item or manual correction requires full 36-char UUID + latest `--expected-rev <N>` (from `recall --include-candidates --id <ID>`). Omitted fields stay intact; pass `"[]"` to clear. Substantive revisions mark existing cues `stale` and return `stale_cues`.
5. **Optional Offline Semantic Enhancement**: Core runs stdlib-only with zero ML deps. If `status`/`resume` reports `semantic_install_prompt.should_prompt=true`, mention it **at most once per session** (with ~586 MB model + ~150 MiB deps), **never pause or block the user's task**, and treat no reply as continue-without-installing. Once enabled, `recall --cards --semantic auto` auto-syncs the vector index incrementally (no manual rebuild required). Note: `rel` covers 4 deterministic structural links (`manual_correction`, `superseded_by`, `same_source_non_independent`, `supersedes`) — **not** a dedicated cross-item decisive counterexample edge.
