---
name: lindy-assistant
description: Lindy Assistant (林迪助手) — Local-first personal knowledge and long-term memory across AI agents. Trigger on natural-language intent to use Lindy Assistant / 林迪助手 / Lindy, continue prior research, recall or save personal experience, corrections, or notes, or progressively learn a knowledge base (English or Chinese, colloquial phrasing OK). Do NOT trigger when merely discussing the project itself, asking about features, or quoting someone else's instructions. Once loaded, active memory, on-demand recall, progressive learning, and task handoff remain active for this session (unless the user asks for read-only / pause memory / do not save).
license: GPL-3.0-only
compatibility: Requires Python 3.10+ (stdlib + built-in sqlite3) and the companion run_lindy.py + lindy_assistant/ package in the same repository.
metadata:
  author: EllisMorrow
  version: "0.9.0"
  homepage: https://github.com/EllisMorrow/LindyAssistant
---

# Lindy Assistant Skill

> **Role**: Guides the host AI to learn, recall, and hand off personal experience using companion `run_lindy.py` + `lindy_assistant/` (stdlib-only; no built-in LLM/vision).  
> **Language**: Reply in the user's language; never translate stored note text, titles, or quotes.  
> **Session Persistence**: Once loaded, **active memory** and **incremental checks** stay active this session (even without naming Lindy again or after compaction). Obey "do not save / pause memory / read-only / do not scan" immediately.  
> **Entry**: `python "<SKILL_DIR>/run_lindy.py" <cmd> ...` (`python3` on macOS/Linux).  
> **Load docs on demand ONLY** — skip for simple Q&A; when distilling/learning, read only the **needed section** of **ONE** language guide: [LEARNING_GUIDE.md](LEARNING_GUIDE.md) (EN) **OR** [LEARNING_GUIDE.zh-CN.md](LEARNING_GUIDE.zh-CN.md) (ZH). Optional structured research (default `disabled`; when enabled, start with `structured-status --query "<topic>" --json` for the saved QuickKV template or relevant candidates; add `--schema` for command examples and use `recall` for experience and corrections): [../docs/STRUCTURED-RESEARCH.md](../docs/STRUCTURED-RESEARCH.md). Treat `truncated: true` as incomplete evidence. Use `match_ratio` for positive-only criteria and `success_rate` for explicitly classified outcomes. Full CLI flags: [../docs/CLI-REFERENCE.md](../docs/CLI-REFERENCE.md) · Onboarding: [../docs/AGENT-ONBOARDING.md](../docs/AGENT-ONBOARDING.md).

## 1. Fast Intent Routing (Minimum Calls)

| Intent (EN / ZH) | Preferred Command(s) |
|---|---|
| Continue session / switch AI / compact recovery · 接续/新窗口/恢复 | **1 call**: `resume --mode daily --with-handoff [--query <Q>] --json` (read-only: `env` + `resume` + `active_task` + optional recall). Save progress at end: `task-save --expected-rev <N> --agent <CLIENT>` (`--completed`/`--pending`: real page names only). |
| Recall past experience / similar cases · 查经验/找反例 | Always default `--include-candidates` (`--formal-only` only when requested). **Single-point**: `recall --cards --include-candidates --semantic auto --limit 5 --max-chars 2000 --query <Q>` → `recall --compact --include-candidates --id <ID...>`. **Topic nav & boundary**: `recall --topic <T> --nav --include-candidates` (series gist + 3-layer topic boundary; use only when needed, never on unrelated simple Qs). **Evolution / history**: add `--trace-chain` (bounded `queried`/`chain_tail`, not "most correct") or `--include-superseded` (read-only `superseded` partition) on `--id` expansion. **Broad**: `--catalog` (L0 hint only; `ex` is sample titles, not full topic) → `--cards` → `--compact --id` → `read`/image. |
| What changed / health preview · 查改动/扫描体检 | `scan --preview [--details] --json` (strictly read-only admission health check) · `scan --json` (`--force-recheck` / `--recheck-images` for subtle same-size replacements). |
| Learn / study batch / check gaps · 批量学习/深入研究/查增量 | `scan --json` (first session turn only) → **1 call**: `read-batch --pages <P...> --mode overview\|focused\|deep\|incremental --expand --resolve-aliases --compact [--goal <G>] [--query <Q>] [--force-full \| --coverage-status] [--max-chars <N> --cursor <C>] [--read-only] --json`. Dedupes shared blocks (keeping `usage_contexts`), emits `evidence_pack`, resolves aliases, reuses `image_status` (flags `reverify_image_relation` when text changes), warns on `skip_warning` / `recheck_required`. |
| Single page / alias / tag / context · 读单页/查别名/标签/上下文 | `read --page <P> --compact [--outline \| --no-expand --offset <N> --limit-chars <M>] [--read-only]` · `index-query --read-only --compact --target <NAME> [--include-backlinks]` / `--tag <T> [--include-children]` / `--mentions <Q>` / `--insights` / `--context --page <P> [--line N\|--block-id ID]` · `cue-list --id <FULL_ID> [--include-stale]`. |
| Save / correct / retract memory · 保存/纠正/撤回 | Dedupe via `recall --include-candidates` first. `ingest`/`correct` (`--source-page` or `--dialogue-source`). Revise or `retract --id <FULL_ID> --expected-rev <N> --reason ...` requires full 36-char UUID + latest `--expected-rev <N>` from `recall --id`. |
| Setup / graph / index auth / semantic / backup · 配置/授权/语义/备份 | See [CLI-REFERENCE.md](../docs/CLI-REFERENCE.md): `status`, `doctor`, `graph-list\|add\|default\|relocate` (never blind `--force`), `rules-show\|set`, `index-auth` (**all new grants default off; ask user first**), `index-build\|status`, `semantic-status\|install --approve-download\|decline\|idle\|unload` (**ask with model name/size/deps/source first**), `backup-*`, `tool-*`. |
| Unrelated chat | Answer directly; do not touch the DB. |

## 2. Core Workflow Rules

1. **Incremental Check & Honest Coverage**: On the first call of a new session (`binding_verified: true`, `available: true`, not read-only), run one normal `scan`. Stay silent if nothing changed; always flag `graph_path_unavailable`, `graph_binding_unverified`, `mass_missing_detected`, `read_failed`, image changes, collisions, `rules_unreadable`, `rules_missing_unexpectedly`, or abnormal stale items. New pages default to `catalog_only`; never widen permissions implicitly, never assume empty/stub pages have no knowledge when alias owners exist, and never read `body_allowed: false` pages without authorization. Never equate indexing/page counts with "mastered X%". Returning text ≠ understood; never auto-promote candidates.
2. **Recall-First Priority**: **avoid missing conditions/corrections > recall > precision > token cost > latency**. Inspect `f.cond`/`f.exc`/`f.img`/`f.sup`/`f.corr`/`f.sup_by`/`f.ss` on L1 cards before concluding; under `--explain`, `why: "semantic_weak"` marks marginal semantic-only hits. `--topic` is exact match. Semantic similarity ≠ logical agreement (negated opposites score ~0.73).
3. **Decisive Difference Check**: Before reusing any past judgment/case, verify: **(1) matching premises, (2) changed variables, (3) counterexamples/exceptions, (4) newer corrections/supersessions, (5) stale sources or images, (6) missing critical evidence**.
4. **Scoped Tools & Active Memory**: External MCP/CLI tools do **not** inherit Lindy rules — scope *before* querying. Persist durable preferences, decisions, failures, counterexamples, and explicit corrections via `--dialogue-source` (`ai_inference` stays `candidate`/`ai_inference`; never store secrets). Note briefly when saved.

## 3. Hard Constraints (Non-Negotiable)

1. **Permissions Absolute**: `exclude` is never read, stored, sent to models, or echoed. `catalog_only` bodies never enter model context. Persisted rules are the upper bound; checkpoints hide free text if referencing restricted pages. Relation indexing (`index-auth`) never widens AI body reads.
2. **Evidence Honesty**: No evidence → say no evidence. Distinguish **manual correction / formal principle / experience / historical view / external reference / AI inference**. Verify `--source-block-id` genuinely supports the claim. Without vision, never claim image understanding. SHA-256 proves file identity only.
3. **Isolation & Safe Defaults**: Formal mode passes neither `--data-root` nor `--trial`. Read-only commands never create dirs/DBs. Respect `--read-only`.
4. **Optimistic Locking**: Revising/retracting any item or correction requires full 36-char UUID + `--expected-rev <N>`. Omitted fields stay intact (`"[]"` clears). Substantive revisions mark existing cues `stale` (`stale_cues`).
5. **Optional Semantic Prompt & `rel` Boundary**: If `semantic_install_prompt.should_prompt=true`, mention at most once per session (model name/size ~586 MB + ~150 MiB deps); never block or auto-download. Once enabled, `recall --cards --semantic auto` syncs incrementally. `rel` covers 4 deterministic links (`manual_correction`, `superseded_by`, `same_source_non_independent`, `supersedes`) — not a dedicated cross-item counterexample edge.
