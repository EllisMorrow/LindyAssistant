[English](KNOWLEDGE.md) · [简体中文](KNOWLEDGE.zh-CN.md)

# Knowledge Model, Scope Rules, Corrections & Backup

## 1. Five Scope Levels

| Scope | Catalog | Read Body | Persist Long-Term Knowledge | Notes |
|---|---|---|---|---|
| `core` | Yes | Yes | Yes | Core primary notes |
| `progressive` | Yes | Yes | Yes | Gradually expanded learning notes |
| `reference` | Yes | Yes | **No** | Temporary reference only |
| `catalog_only` (default) | Yes | **No** | **No** | Location metadata only; body never enters model |
| `exclude` | **No** | **No** | **No** | Invisible: never read, stored, sent to model, or echoed |

- **Granularity note**: `exclude_pages` matches logical page names (exact/substring); `exclude_prefixes` matches logical page-name prefixes (`startswith`)—not arbitrary filesystem directory paths.
- **Enforcement layer**: All scope rules are **application-layer** boundaries. They do not replace OS file permissions or agent sandboxes, and local storage does not imply offline cloud-model inference.

## 2. Conservative Indirect Dependency Boundary

- Even with `--primary-only`, if a page transitively expands any restricted (`reference` / `catalog_only` / `exclude`) or missing/stale/failed dependency (`((uuid))`, `{{embed ...}}`), persisting long-term knowledge is **blocked**.
- Unexpanded `[[Page]]` links do not block independent learning of the main page.

## 3. Source Attribution & Honesty Hierarchy

Always distinguish:
1. **Manual correction** (highest priority, protected)
2. **Formal principle**
3. **Personal experience**
4. **Historical view**
5. **External reference**
6. **AI inference**

When recall returns nothing, state "no evidence". Never confuse context truncation (`truncated`) with missing knowledge (`not_found`).

## 4. Incremental Updates, Backups & Upgrades

- **Fingerprinting**: `scan` recomputes hashes only when metadata changed, stale, or `--force-recheck` is passed.
- **Dependency invalidation**: Edits, downgrades, or read failures mark reverse-dependent pages `stale` and invalidate linked knowledge.
- **Auto-backup before upgrade**: `open_store` runs a WAL-safe `sqlite3.Connection.backup()` to `.bak-v<N>` before schema upgrades and refuses to open newer unknown schemas.
- **Back up regularly**: `<data_root>/state.db`, `graphs.json`, `config.json`, and `knowledge/` (or use `backup-export`).

## 5. Content Layers, Compact Recall & Sparse Retrieval Cues

- **Sparse retrieval cues (schema `v11`)**: Stored in `knowledge_cues` with a monotonic `cue_rev` in `knowledge_cue_meta` (clearing cues never resets `cue_rev`; missing/corrupt metadata in an initialized `v11` store blocks cue writes instead of fabricating a revision). Types: `alias` (synonyms/acronyms), `phenomenon_cue` (natural symptoms/questions, low-weight candidate hint), and `confusable` (never used as positive synonym expansion; surfaced only under `--explain` as `cf`). All cue APIs enforce live visibility and persisted rules (`withdrawn`/`isolated`/revoked items are rejected; `--include-stale` never bypasses revocation). Substantive fact revisions mark old cues `stale`.
- **Layered proactive recall (L0–L3)**:
  - **L0** `recall --catalog`: pure SQL aggregate, zero body, existence hint only (`budget.returned_chars` matches exact CLI JSON length).
  - **L1** `recall --cards`: compact index cards with `r` (revision), minimal signals (`cond`/`exc`/`img`/`src`/`sup`), and exact omission counts (`omitted_corrections`, `omitted_with_exceptions`, `omitted_with_conditions`).
  - **L2** `recall --compact --include-candidates --id ...`: batch expand using the same candidate flag as L1.
  - **L3** `read` / image verification: controlled source verification.
- **Storage vs. content layers**: Storage terms `L1`/`L2` refer to derived topic-map Markdown and SQLite rows; retrieval content layers are `map` (topic map), `judgment` (standalone judgment), and `case` (case/evidence).
- **Compact recall limits**: `--compact` shrinks wrapper overhead via shared `sources`/`notes` dicts and unique short `id` prefixes. It preserves core fields, conditions, exceptions, and unverified notes for returned items, **not** completeness across the whole store—always check `budget.omission_reason`, `omitted_due_to_budget`, and `omitted_due_to_limit`. Full rules live in `LindyAssistant/LEARNING_GUIDE.md`.
- **Multi-evidence & revisions**: Keep one `primary` locator and attach supplementary blocks via `--evidence-file`/`--evidence-json` (`supporting`, `condition`, `exception`, `case`; cannot mix with `embedded`/`referenced`). Any revoked, changed, or conflicting required evidence isolates/blocks the whole item. Revisions require full 36-char `knowledge_id` + `--expected-rev <N>`; omitted evidence/conditions/exceptions persist and re-verify scope (`--evidence-json "[]"` clears supplements).

## 6. Knowledge Lifecycle & Trust Boundaries

```mermaid
flowchart LR
    R["Source Notes<br/>(strictly read-only)"] -->|Controlled read & distill| C["candidate<br/>Candidate knowledge"]
    R -->|Complete source + user approval| F["active<br/>Formal (e.g. user_principle)"]
    U["Explicit user correction"] -->|correct| M["manual_correction<br/>Protected correction"]
    C -->|Source changed / missing image| S["stale<br/>Needs re-verification"]
    F -->|Source changed / missing image| S
    S -->|Unchanged file restored & rescanned| C
    S -->|Unchanged file restored & rescanned| F
    C -->|Explicit --supersedes-id| P["superseded<br/>Historical judgment"]
    F -->|Explicit --supersedes-id| P
    C -->|Scope revoked| X["isolated<br/>Isolated (no revival)"]
    F -->|Scope revoked| X
    M -->|Scope revoked| X
```

| State / Concept | Meaning & Trust Boundary |
|---|---|
| **Source notes** | Strictly read-only notes & attachments; never read or stored without permission |
| **`candidate`** | AI-distilled item awaiting review (excluded from default formal recall). A production store can hold many candidates |
| **`active`** | Formal knowledge verified against complete sources (e.g., `user_principle`, `experience`, `case`) |
| **`manual_correction`** | User-explicit corrections only—AI must never fabricate these. Protected and prioritized on recall |
| **`stale`** | Source edited, image changed/missing, or temporarily absent. Unchanged restored files return to their prior state (`active` or `candidate`, never auto-promoted) |
| **`superseded`** | Replaced via explicit `--supersedes-id` (allowed only on `active`/`candidate`, never `isolated`) |
| **`isolated`** | Immediately hidden on scope revocation; relaxing rules, revising, or superseding never auto-revives it |
| **`withdrawn`** | Non-destructively retracted via `retract --id <FULL_ID> --expected-rev <N>`; completely hidden from recall and Markdown (only SQLite keeps an audit stub). Revision returns `revise_target_withdrawn` and exact re-ingest returns `previously_withdrawn_do_not_auto_recreate:<ID>`. *Note: older backup archives may still hold pre-retraction copies* |
| **Dialogue memory (`__dialogue__`)** | Pure dialogue experience/preferences/corrections via `--dialogue-source` (no fake note binding). `evidence_scope` distinguishes `dialogue_user_statement`, `dialogue_user_approved`, `dialogue_ai_inference`, and `dialogue_joint_conclusion`. Secret patterns are blocked; excluded only if `exclude_pages` explicitly contains `__dialogue__` |

**Five distinct concepts**: Active chat context ≠ platform built-in memory ≠ **Lindy Assistant long-term store (`state.db`)** ≠ task checkpoints (`checkpoints/*.json`) ≠ original note vault.

**Eight non-negotiable rules**:
1. Production store ≠ everything is formally approved (`candidate` and `active` coexist).
2. Empty default formal recall ≠ no candidates exist (pass `--include-candidates` when appropriate).
3. User approval ≠ independent objective verification.
4. No one-click candidate promotion shortcut (`--independent-primary-evidence` stays `candidate` + `--primary-only`; `--user-approved` cannot bypass source integrity or revision checks).
5. AI must never impersonate `manual_correction`.
6. Keep historical views distinct from current adopted views (`--supersedes-id`, timestamps, status).
7. Multiple agents repeating one conclusion ≠ extra independent evidence; same-source notes count once.
8. A budgeted recall call ≠ the entire store—always inspect `budget.omission_reason` and omission counts.
