# Learning, Multi-Evidence & Multimodal Distillation Guide (Load on Demand)

> Load this file **only** when learning new notes, distilling long-term knowledge, analyzing images, reviewing knowledge quality, or handing off deep research. Skip for simple lookups.  
> Chinese counterpart: [LEARNING_GUIDE.zh-CN.md](LEARNING_GUIDE.zh-CN.md) — **load only one language per session**.  
> All examples use fictional generic scenarios (gardening, baking, software ops).  
> **Section Jump Index (read only the section you need)**: `§1` Layers · `§2` Distillation · `§3` Evolution · `§4` Evidence & Locking · `§5` Images · `§6` Recall & Cues · `§7` Progressive 10-Step Workflow · `§8` Active Dialogue Memory · `§9` Graph Heuristics · `§10` Checkpoints & Limits · `§11` Multi-Format Relation Index.

## 1. Naming Disambiguation: Storage Layers vs Knowledge Layers

- **Storage layers (internal terms)**: `L1` = topic map Markdown (`L1-*.md`); `L2` = SQLite knowledge items & derived views (`knowledge_items` / `L2-*.md`).
- **Content layers (CLI `--layer`)**:
  - `map`: overall framework, priorities, term relationships, entry point for new agents.
  - `judgment`: standalone reusable decision rule or analytical method (core long-term asset).
  - `case`: specific situation, reasoning, outcome/feedback, conflicts, abandoned options, and exceptions.
- **Recall layers (L0–L3)**: `L0` (`recall --catalog`, existence hint only — never cite as fact) → `L1` (`recall --cards --include-candidates`, no truncated body, includes `r` and `f.*` flags) → `L2` (`recall --compact --include-candidates --id ...`, same scope as L1) → `L3` (authorized `read`/image verification).

## 2. Independent Knowledge Unit Rules

Capture elements actually supported by the source (**never invent missing fields**):
- **Core claim**: crisp standalone conclusion (preserve negations and logical direction verbatim).
- **Mechanism / rationale**: why this holds and what signals it relies on.
- **Trigger context**: when this item should be recalled.
- **Conditions (`--conditions`)**: prerequisites where it applies.
- **Exceptions (`--exceptions`)**: counterexamples, boundaries, or flips that invalidate it.
- **Tradeoffs & implications**: impact on judgment, risk, or action.
- **Source & unverified scope**: exact page, real block UUID (if present), unread images/unexpanded refs.

**Splitting discipline**:
- No fixed item count per note (0, 1, or many).
- Never over-compress multiple independently retrievable principles into one bloated entry; never split a judgment away from its required conditions or exceptions.
- Distinguish index/directory pages, tag aggregation pages, empty links, missing/not-found pages, and unauthorized (`catalog_only`) pages — do not treat them as equivalent evidence gaps.
- Prioritize scarce high-value insight: conflicting tradeoffs, why a plausible option was rejected, mistakes/corrections, and personal review workflows.

## 3. Experience & Historical Evolution

Preserve practice status without flattening time:
- In active use / previously used / experimental / reducing weight / abandoned / read-only theory.
- Never turn "studied once" into "actively used", historical views into current principles, subjective self-assessments into empirical data, or anecdotal thresholds into statistical truth.
- When views conflict, preserve both viewpoints and their temporal context rather than smoothing contradictions away.

## 4. Attribution, Multi-Evidence & Revision Discipline

Distinguish: (1) user-approved principle / manual correction, (2) personal experience, (3) external theory/quote, (4) faithful AI distillation, (5) cross-note AI synthesis (keep as `candidate` or `ai_inference`), (6) unverified hypothesis.

- Verify `--source-block-id` genuinely supports the claim; leave blank when no UUID exists (**never fabricate UUIDs**).
- Use `--evidence-file` / `--evidence-json` for multi-block or multi-page supporting evidence (`supporting` / `condition` / `exception` / `case`). Same underlying source across formats counts as **1 original evidence**, not multiple independent cases.
- **Revisions**: always read the latest record via `recall --include-candidates --id <ID>` first, then pass the **full 36-char UUID** and **`--expected-rev <N>`**. Omitted fields are preserved; pass `"[]"` to clear explicitly.

## 5. Multimodal Image Learning

1. Separate four layers: (a) directly observed pixels, (b) in-image labels/arrows/strikethroughs, (c) user's prose, (d) AI interpretation.
2. Verify arrow targets and comparison pairs; distinguish before/after states and local vs overall comparisons.
3. Preserve struck-through/revised judgments and conflicts (`discrepancy_text_vs_image`); never invent unreadable text or object counts.
4. Bind learned images via `image-hash --page <PAGE> --path <TARGET>` + `--image-evidence-json`/`--image-evidence-file`. SHA-256 proves file identity only, **not** visual understanding.

## 6. Sparse Retrieval Cues & Cross-Agent Handoff

- Add sparse cues (`alias`, `phenomenon_cue`, `confusable`) selectively — zero cues are fine for straightforward notes.
- Keep `phenomenon_cue` concise and domain-anchored (avoid filler-heavy full questions). `confusable` is **never** used for positive expansion (only shown as `cf` under `--explain`).
- Substantive parent revisions mark active cues `stale` and return `stale_cues`; review with `cue-list --include-stale` and refresh via `cue-set`.
- **Handoff order**: `status` → `resume --mode daily` (note `state_token`) → `task-list`/`task-show` → targeted `recall --compact --include-candidates`. Never promote candidates solely because two agents agree.
- Check `budget.omission_reason` on every bounded recall; never treat a capped response as the whole library.

## 7. Incremental Checks & Progressive Graph Learning

- `status`, `doctor`, `graph-list`, `rules-show`, `task-list`, `task-show`, `recall`, and `resume` read saved SQLite state only (no disk scan). `scan` checks disk metadata (not zero-write); `--force-recheck` re-hashes text; `--recheck-images` re-hashes tracked images.
- When learning: start from 1–3 `core` pages → expand via `discover` within the authorized scope (planning reading order autonomously without re-asking every few pages; seek explicit approval only for *new* pages/images outside scope) → target uncovered evidence, linked notes, images, conditions, and counterexamples instead of mechanically re-reading unchanged learned texts → save distilled units + real checkpoint updates (`--completed`/`--pending` = **real page names only**; put open questions & proposed next batch in `--open-questions`!).
- **User-facing reporting**: lead naturally with what was learned, key discoveries, and open risks/conflicts. Do **not** dump internal IDs, raw CLI commands, DB field names, or mechanical audit checklists by default — provide them only when asked or when surfacing a real abnormal invalidation, permission issue, or data risk.

## 8. Native Dialogue Memory (`--dialogue-source`)

- Save high-value preferences, decisions, reusable rules, failures, and explicit corrections via `ingest --dialogue-source --dialogue-basis <user_statement|user_approved|ai_inference|joint_conclusion>`.
- Never save verbatim transcripts, fleeting moods, secrets, or note-derived global summaries as detached dialogue items.
- Retract via `retract --id <FULL_ID> --expected-rev <N> --reason ...`. Never silently recreate retracted memories.

## 9. Structural Relations vs Unbuilt Edges & Semantic Caveats

- `rel` (L2) and `f.corr`/`f.sup_by`/`f.ss` (L1) cover **4 deterministic permission-filtered structural relations**: `manual_correction`, `superseded_by`, `same_source_non_independent`, `supersedes`. A dedicated **cross-item independent decisive counterexample relation** is **not yet implemented** — still verify `exceptions`, `confusable`, and peer cases.
- **Semantic similarity ≠ logical agreement**: `bge-m3` scores negated opposites highly (~0.73). Semantic retrieval only finds candidates; always verify exact negations, conditions, exceptions, and manual corrections.
- Derived vector indexes auto-sync incrementally before `recall --cards --semantic auto|on` (zero model load when fresh; batched at 16 items/call on large imports while keeping FTS5 available).

## 10. Multi-Format Vaults, Relation Index & Honest Coverage (`v0.5.0`)

- **Local rebuildable index (zero LLM / zero BGE-M3)**: `index-build` maintains `<cache_root>/relations_<graph_id>.sqlite` across Logseq file-based graphs, Tine vaults, Obsidian vaults (v1.9+ YAML `aliases`/`tags`), generic Markdown, and mixed folders (Logseq DB-only `db.sqlite` graphs are explicitly unsupported).
- **Index permission tiers** (explicit one-time user choice; `exclude` always wins): `catalog` (default, filenames only) → `metadata` (header/frontmatter only) → `structure` (local stream for links/tags/blocks/attachments; snippets never returned for `catalog_only`).
- **Before declaring a link missing or a page empty**: run `index-query --target <NAME>` to inspect alias declarations, transitive alias groups, empty/stub coexistence, ambiguity, tag-linked blocks, backlinks, and embeds. Never merge page identities, knowledge, or permissions solely because two pages share an alias.
- **Discovery & context**: use `--tag <TAG> [--include-children]` for nested tags/tag hubs, `--mentions <TERM>` for on-demand unlinked mentions (never treated as explicit links or evidence), `--insights` for orphans/journal-only/link-rich stubs/unresolved refs, and `--context --page <P> [--line N|--block-id ID]` for heading path, parent chain, children, struck-through flags, and attachment statuses (`located`/`missing`/`external`).
- **Honest coverage reporting**: distinguish link occurrences, deduplicated real pages, alias resolutions, ambiguities, tag-linked blocks, backlinks, indexed, authorized, read, expanded, images unread vs visually verified, distilled candidates, and verified formal items. Never claim "mastered X%" from page counts or index size.

## 11. Topic Navigation, Evolution Chains & 3-Layer Boundaries

- **Topic navigation on demand**: run `recall --topic <T> --nav --include-candidates` when entering a domain or synthesizing across multiple experiences. Skip it for simple single-point lookups so unrelated gaps never add noise. It returns semantic experience series (evolution families, `map` anchors, same-source groups, standalone items), authorized 1-hop `related_topics`, and a topic-scoped 3-layer boundary:
  1. `evidence`: verifiable source pages, read-coverage cache hints (`unknown` when absent ≠ never read), partial scopes, stale/failed pages, and tracked image evidence (`0` tracked ≠ no unread images).
  2. `gaps`: topic-local candidates, partial/unverified notes, unresolved controversies, and matching checkpoint pending pages (`scope_completeness` stays `"unknown"`).
  3. `understanding`: always `"unverified_by_program"` (source counts and hashes never prove model comprehension or cross-model transfer).
- **Bounded multi-step evolution**: add `--trace-chain [--max-hops 10]` on `recall --id <ID...>` to inspect authorized ancestors/descendants/branches over `supersedes_id`. `queried: true` marks the requested node (not necessarily the current valid rule); `chain_tail: true` marks a visible leaf (not necessarily most correct); `d` is record-updated date, not event date. Traversal stops silently at restricted nodes.
- **Historical read-only recall**: pass `--include-superseded` to retrieve authorized `status='superseded'` entries in a separate `superseded` partition (never mixed into active `items`, never revives them, and still enforces live permissions). Keep `ingest --supersedes-id` (records evolution without hiding earlier conditional views) distinct from unconditional `correct --supersedes-id` (moves overridden rules to `superseded`).
- **Cross-note unlinked findings & optional structured research**: widen search via keywords, `index-query`, or optional offline semantic search only when evidence is missing or conflicting (semantic similarity ≠ agreement). When `structured_research` is enabled, `--nav` summarizes only authorized sidecar `evidence_links` (zero external process launches); Env A users see zero extra fields.

## 13. Contextual Recall, Process Learning & Grounded Pushback (`v0.11.0`)

- **Observable `phenomenon_cue` quality**: Write short, concrete observable symptoms (e.g., *"second launch shows no window"*, *"remembered reading it but cannot recall when needed"*, *"bar body enlarged while volume shrank"*) rather than slogans, acronyms, or conclusions. Skip cues on trivial self-explanatory facts; do not bulk-rewrite existing stores. Use `confusable` strictly for contrast reminders—never as a positive synonym. When a user describes a symptom without domain jargon, pass 2–3 complementary phrasings via `--queries` (multiple rewrites never count as independent evidence).
- **Learning the user's research process (optional 8 aspects, NOT a rigid form)**: For high-value demonstrations and cases, capture only what the user actually shared: (1) observed phenomenon, (2) why that concept came to mind, (3) primary factor, (4) comparison target, (5) supporting/limiting/disconfirming evidence, (6) conflict tradeoff, (7) what would flip the view, (8) decisive drivers. Separate **long-term principle / conditions / single case / subjective estimate / manual correction / AI inference**. Never freeze one demonstration's sequence as a mandatory checklist.
- **Cross-source concept links (`link-set` / `link-list`)**: Connect dialogue-sourced (`__dialogue__`) insights to authorized note pages or other items via typed roles (`background|premise|supplement|verify|limit|counterexample|correction|case|related`) and honest basis (`user_confirmed|explicit_ref|case_evidence|ai_candidate`). Never fake `source_page`, overload `alias`/`phenomenon_cue`/`unverified_notes`, or link all `__dialogue__` items together.
- **Contextual L2 expansion & domain maps**: Use `recall --compact --id <ID> --with-context` only when longitudinal parent context (`parent_line_no` for Logseq/Tine, `heading_path` for Markdown) or 1-hop authorized neighbors (3–5 max, dynamic hub-filtered) help answer the question. Use `recall --topic <T> --nav --brief` (~150–300 est. tokens) for a compact domain map plus user-stated thinking anchors (excludes AI candidate guesses). Keep routine visual checks and simple chats free of map/context overhead.
- **Incremental maintenance & grounded pushback**: On new insights, distinguish supplement, correction, supersede, exception, and conflict (use `supersedes_id` only for real replacements; never delete low-frequency items). When a user explains an analysis, share missed factors, limits, or counterexamples **only when evidence-backed and genuinely useful**—never assume unmentioned means unconsidered, never flatter, and never force a fixed count of critiques.
- **Six-dimension importance discipline (no self-reinforcement)**: Keep **(1) explicit user priority**, **(2) original note markers**, **(3) AI candidate importance**, **(4) query relevance**, **(5) review scheduling**, and **(6) validity/credibility** separate—never merge them into one score. Retrieval frequency, recency, AI self-citations, and repeated summaries of the same source are weak/non-independent signals and **must never** inflate importance or demote unused principles. Run `priority-discover` only on demand to surface unconfirmed candidate markers; never assign permanent weights without user confirmation.

## 14. Progressive Deep Study & Honest Completion Gates (`v0.12.0`)

- **4-tier learning intensity routing**: Match depth to the user's actual request—(1) quick Q&A (`recall` only), (2) single concept (`read-batch --mode focused`), (3) systematic topic (`study-frontier` → batched deep reads → `study-frontier --check`), (4) exhaustive study (paginate via `offset`/`next_offset`, persist progress via `task-save --study-stage-json --frontier-remaining --pause-reason`). Avoid launching `study-frontier` on routine single-point questions.
- **4-facet discovery & universal fallback**: With `relation_index`, `study-frontier` traverses inline `[[subpage]]`/page embeds, block refs/embeds (+ `dependencies`), backlinks/`#tag` refs, and opt-in bounded `--include-mentions`. Without `relation_index` (plain Markdown/folder vaults), it falls back cleanly to directory siblings and links while integrating matching `__dialogue__` insights. Short directory/MOC/index pages (`role: "nav_entry"`) receive gentler decay so key principles hidden 5+ layers deep remain reachable without drifting across unrelated hubs.
- **Honest stages & pre-completion gate**: Track real stage (`discovered | skimmed | partial | deep_read | distilled | verified | stale | paused | unknown_history`). Missing coverage cache is reported as `no_read_record` (never asserted as unread). Before claiming a study task is done, run `study-frontier --check`—never claim completion when `can_claim_complete: false` (including `depth_cap`, `branch_cap`, `visit_cap`, `hub_throttled`, `output_budget`, `pagination_has_more`, `stale_or_changed`, or unresolved gaps). When `boundary_pages` are returned, resume deeper exploration from them in a follow-up stage instead of re-reading from root. Even `stage_complete` covers only discovered authorized scope, never 100% domain mastery (`understanding: "unverified_by_program"`).
- **Deepening historical partial knowledge & structured case signals**: Prefer structured links (`knowledge_sources.role=case`, `concept_links` roles `case|counterexample|verify`, `manual_correction`) over keyword matching (`case_evidence_status`: `linked | partial | keyword_hint_only | unknown | not_required`); facts, preferences, and directory pages do not require cases. Legacy `independent_primary_partial_page` items are flagged for deepening only when real gaps remain (`missing_conditions_or_exc` or `read_incomplete`), not blindly frozen forever. After studying a topic, verify practical transfer with an unseen problem or counterexample **without** feeding the answer terms back into the prompt.

## 15. Multi-Vault Isolation, Virtual Concepts & Local Optimization (`v0.13.0`)

- **Multi-vault switching vs explicit init**: Use `vault-list` / `vault-show` to confirm the active `data_root` and `instance_id` before working in multi-window workflows. Prefer process-level `LINDY_DATA_ROOT`, `--vault <ALIAS>` (implies `--no-create`), `--expect-instance <ID>`, or `--session-readonly` over mutating the default `bootstrap.json`. Create a new isolated store only with explicit `vault-init --path <DIR>` (never passes a raw note graph dir). Note that host Skill junctions share the same code checkout, so runtime isolation relies on per-command `--vault`/`--data-root` or process-level `LINDY_DATA_ROOT`.
- **Virtual concept pages (no standalone file)**: When `read` returns `status: "virtual_concept"` (`has_file: false`), authorized notes explicitly link to a concept that has no `.md` file yet. Follow up with `index-query --read-only --compact --target <NAME>` to inspect authorized referencing blocks (zero Tine CLI dependency). `study-frontier` also expands virtual concept seeds through authorized `refs.target_norm` backlinks.
- **Progressive reading & collapsed warnings**: Start large pages with `read --outline` (check `unexpanded_block_refs_count` and `collapsed_blocks_count`), then slice with `--no-expand --offset <N> --limit-chars <M>`. Under `--compact` expanded reads, repetitive warnings (e.g., `expansion_budget_exceeded:`) collapse into `warnings_summary`; pass `--all-warnings` only when auditing every entry.
- **Optional loopback local LLM helper**: Disabled by default (`llm-status` / `llm-configure` / `llm-enable` / `llm-rerank` / `llm-classify`). Works strictly on loopback (`127.0.0.1`, `localhost`, `::1`), stores only `api_key_env` (never raw keys), bypasses proxies and redirects, and returns advisory IDs/labels only from the caller's already-authorized pool. Skip on simple exact queries and treat outputs as untrusted hints with safe fallback.
