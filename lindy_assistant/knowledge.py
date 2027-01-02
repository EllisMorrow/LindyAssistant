"""P2.4 authoritative L1/L2 knowledge store backed by SQLite (Markdown is derived view only).

Root-cause fixes over P2.3:
1. **Multi-source / indirect dependency tracking**:
   - `ingest_l2_item` automatically records ALL transitive embedded dependencies of
     `source_page` from SQLite `dependencies` into `knowledge_sources` with `role='embedded'`.
   - Any embedded dependency whose scope is NOT in `core`/`progressive` (e.g. `reference`,
     `catalog_only`, `exclude`) blocks active non-candidate persistence unless the caller
     explicitly passes `primary_only=True` (asserting the claim relies solely on `source_page`
     and NOT on embedded external/restricted text).
   - When an embedded dependency `B` is later excluded/downgraded/modified/read_failed,
     `invalidate_knowledge_for_pages` AND `recall_active_knowledge` BOTH catch it via the
     multi-row `knowledge_sources` join — and `render_l2_markdown` hides its body completely!
2. **True identity-based manual corrections**:
   - NEVER identifies a `manual_correction` by `(topic, title)` alone!
   - Each correction gets its own independent `knowledge_id` (unless `revise_id` is explicitly
     passed). A correction bound to restricted page `B` can NEVER hijack or isolate an active
     correction bound to allowed page `A`, even when topic and title are identical.
   - `manual_correction` protection in `ingest_l2_item` only blocks overwriting an active
     correction for the SAME `(graph_id, topic, title, source_page)` (or same `knowledge_id`).
3. **Strict Token/char budget enforcement**:
   - `recall_active_knowledge_with_budget` enforces `max_chars` strictly on EVERY item,
     including item #1! Oversized items are NEVER silently sliced (which would distort
     conditions/exceptions); instead they are either omitted or reported via explicit
     `omitted_over_budget` locator stubs when `include_locators=True`.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from .cues import (
    batch_fetch_active_cues,
    compute_fact_hash,
    mark_cues_stale_if_fact_changed,
    resolve_scoped_aliases,
)
from .fsutil import atomic_write_text, file_lock
from .images import ImageEvidence, list_item_image_evidence
from .scope import (
    DISTILL_ALLOWED_STATES,
    RulesUnavailableError,
    ScopeRules,
    classify_page,
    load_persisted_rules_checked,
    merge_rules,
)
from .search_index import (
    _STAGE_C_MODIFIER_BIGRAMS,
    build_fts_match_expressions,
    ensure_fts_synced,
    iter_fts_search_chunks,
    sync_fts_for_id,
)
from .store import collect_forward_content_deps

KnowledgeKind = Literal[
    "user_principle",
    "experience",
    "historical_view",
    "case",
    "external_reference",
    "ai_inference",
    "candidate",
    "manual_correction",
]

AUTO_INGEST_ALLOWED_KINDS = frozenset({
    "experience",
    "historical_view",
    "case",
    "external_reference",
    "ai_inference",
    "candidate",
})

# Explicit marker persisted ONLY when a caller supplies `user_approved=True` to store/promote
# an `ai_inference` item as `active`. Legacy `ai_inference` + `active` rows lacking this marker
# are treated conservatively as candidate-only at read time without mutating historical DB data.
USER_APPROVAL_NOTE_MARKER = "approval:user_approved"
LEGACY_UNAPPROVED_AI_NOTE = "legacy_unapproved_ai_inference_treated_as_candidate"


def _has_user_approval_marker(notes: list[str] | str | None) -> bool:
    if not notes:
        return False
    if isinstance(notes, str):
        try:
            parsed = json.loads(notes)
            if isinstance(parsed, list):
                return USER_APPROVAL_NOTE_MARKER in [str(x) for x in parsed]
        except json.JSONDecodeError:
            return USER_APPROVAL_NOTE_MARKER in notes
        return False
    return USER_APPROVAL_NOTE_MARKER in [str(x) for x in notes]


def _is_legacy_unapproved_ai_active(kind: str, status: str, notes: list[str] | str | None) -> bool:
    return kind == "ai_inference" and status == "active" and not _has_user_approval_marker(notes)


def _has_legacy_unapproved_ai_rows(conn: sqlite3.Connection, graph_id: str) -> bool:
    row = conn.execute(
        """
        SELECT 1 FROM knowledge_items
        WHERE graph_id = ? AND kind = 'ai_inference' AND status = 'active'
          AND COALESCE(unverified_notes_json, '') NOT LIKE ?
        LIMIT 1
        """,
        (graph_id, f"%{USER_APPROVAL_NOTE_MARKER}%"),
    ).fetchone()
    return row is not None

DISTILLABLE_SCOPES = frozenset({"core", "progressive"})

KIND_PRIORITY: dict[str, int] = {
    "manual_correction": 0,
    "user_principle": 1,
    "experience": 2,
    "historical_view": 3,
    "case": 4,
    "external_reference": 5,
    "ai_inference": 6,
    "candidate": 7,
}

_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
_QUERY_SPLIT_RE = re.compile(r"[\s、，,。；;：:/\\|！？?!（）()\[\]【】]+")
_SYM_PRESERVE_SPLIT_RE = re.compile(r"[\s、，,。；;！？?!（）()\[\]【】]+")
_HAS_SYM_TOKEN_RE = re.compile(r"[^A-Za-z0-9\u4e00-\u9fff]")

VALID_LAYERS = ("map", "judgment", "case")
EVIDENCE_ROLES = ("supporting", "condition", "exception", "case")
EXPLICIT_SOURCE_ROLES = ("primary", *EVIDENCE_ROLES)
_COMPACT_EV_ROLE: dict[str, str] = {
    "supporting": "sup",
    "condition": "cond",
    "exception": "exc",
    "case": "case",
}

_COMPACT_KIND: dict[str, str] = {
    "manual_correction": "corr",
    "user_principle": "prin",
    "experience": "exp",
    "historical_view": "hist",
    "case": "case",
    "external_reference": "ext",
    "ai_inference": "ai",
    "candidate": "cand",
}

DIALOGUE_SOURCE_PAGE = "__dialogue__"
DIALOGUE_BASIS_VALUES = ("user_statement", "user_approved", "ai_inference", "joint_conclusion")


def is_dialogue_source(page_name: str) -> bool:
    return page_name == DIALOGUE_SOURCE_PAGE


def _source_allowed_by_rules(page_name: str, rules: ScopeRules | None) -> bool:
    if rules is None:
        return True
    if is_dialogue_source(page_name):
        return classify_page(page_name, rules) != "exclude"
    return classify_page(page_name, rules) in DISTILL_ALLOWED_STATES


_COMPACT_EV: dict[str, str] = {
    "full": "",
    "independent_primary_partial_page": "pri_part",
    "dialogue_user_statement": "dlg_user",
    "dialogue_user_approved": "dlg_ok",
    "dialogue_ai_inference": "dlg_ai",
    "dialogue_joint_conclusion": "dlg_joint",
}

_CASE_INTENT_MARKERS = ("案例", "例子", "实证", "反例", "实例", "example", "case")
_MAP_INTENT_MARKERS = ("体系", "整体", "框架", "全局", "地图", "总览", "overview", "map")

_LAYER_TAG_MAP: dict[str, str] = {
    "map": "map",
    "system_map": "map",
    "l1_system_map": "map",
    "体系地图": "map",
    "judgment": "judgment",
    "l2_judgment": "judgment",
    "method": "judgment",
    "独立判断": "judgment",
    "case": "case",
    "l3_case": "case",
    "案例": "case",
    "案例与实证": "case",
}

_LAYER_BROWSE_RANK: dict[str, int] = {"map": 0, "judgment": 1, "case": 2, "": 3}


def infer_knowledge_layer(topic: str, unverified_notes: list[str], kind: str, title: str = "") -> str:
    """Infer generic content layer (`map` / `judgment` / `case`) without domain hardcoding."""
    for note in unverified_notes:
        low = note.strip().lower()
        if low.startswith("layer:"):
            raw = low.split(":", 1)[1].strip()
            mapped = _LAYER_TAG_MAP.get(raw)
            if mapped:
                return mapped
    if kind == "case":
        return "case"
    t_low = (topic or "").lower()
    if any(m in t_low for m in ("体系地图", "系统地图", "system_map", "system-map")):
        return "map"
    if any(m in t_low for m in ("案例", "实证", "case")):
        return "case"
    if any(m in t_low for m in ("独立判断", "judgment", "判断方法")):
        return "judgment"
    ti_low = (title or "").lower()
    if ti_low.startswith(("案例：", "案例:", "case:", "case：")):
        return "case"
    return ""


def _strip_redundant_layer_note(unverified_notes: list[str], layer: str) -> list[str]:
    """Omit `layer:*` tag from compact `lim` ONLY when already preserved in `l`."""
    if not layer:
        return list(unverified_notes)
    out: list[str] = []
    for note in unverified_notes:
        low = note.strip().lower()
        if low.startswith("layer:"):
            raw = low.split(":", 1)[1].strip()
            if _LAYER_TAG_MAP.get(raw) == layer:
                continue
        out.append(note)
    return out


def _lcp_len(a: str, b: str) -> int:
    limit = min(len(a), len(b))
    i = 0
    while i < limit and a[i] == b[i]:
        i += 1
    return i


def _compute_short_id_map(ids: list[str], min_len: int = 8) -> dict[str, str]:
    """Assign shortest unambiguous prefix (len >= min_len) across `ids` in O(N log N)."""
    unique_ids = sorted(set(ids))
    n = len(unique_ids)
    if n == 0:
        return {}
    if n == 1:
        kid = unique_ids[0]
        return {kid: kid[:min(min_len, len(kid))]}
    mapping: dict[str, str] = {}
    for i, kid in enumerate(unique_ids):
        lcp_prev = _lcp_len(kid, unique_ids[i - 1]) if i > 0 else 0
        lcp_next = _lcp_len(kid, unique_ids[i + 1]) if i + 1 < n else 0
        plen = max(min_len, lcp_prev + 1, lcp_next + 1)
        mapping[kid] = kid[:min(plen, len(kid))]
    return mapping


def _compute_short_ids_for_subset(
    target_ids: list[str],
    all_allowed_ids: list[str],
    min_len: int = 8,
) -> dict[str, str]:
    """Compute exact shortest unambiguous prefixes across `all_allowed_ids` ONLY for `target_ids`."""
    if not target_ids:
        return {}
    buckets: dict[str, list[str]] = {}
    need_prefixes = {tid[:min_len] for tid in target_ids}
    for kid in all_allowed_ids:
        p = kid[:min_len]
        if p in need_prefixes:
            buckets.setdefault(p, []).append(kid)
    out: dict[str, str] = {}
    for group in buckets.values():
        if len(group) == 1:
            kid = group[0]
            out[kid] = kid[:min(min_len, len(kid))]
        else:
            out.update(_compute_short_id_map(group, min_len=min_len))
    return out


def _prefix_range_upper(prefix: str) -> str | None:
    """Return exclusive upper bound for a lowercase ASCII hex/hyphen prefix range scan."""
    if not prefix or not all(c in "0123456789abcdef-" for c in prefix):
        return None
    for i in range(len(prefix) - 1, -1, -1):
        ch = prefix[i]
        if ord(ch) < 127:
            return prefix[:i] + chr(ord(ch) + 1)
    return None


def _batch_fetch_sources(
    conn: sqlite3.Connection,
    graph_id: str,
    target_kids: set[str] | None = None,
) -> dict[str, list[dict[str, str]]]:
    """Fetch knowledge_sources in 1 (or few chunked) SQL queries instead of N+1."""
    out: dict[str, list[dict[str, str]]] = {}
    order_sql = """
        ORDER BY knowledge_id,
                 CASE WHEN role='primary' THEN 0
                      WHEN role IN ('supporting','condition','exception','case') THEN 1
                      ELSE 2 END,
                 role, source_page, source_block_id
    """
    if target_kids is not None:
        kid_list = sorted(target_kids)
        for i in range(0, len(kid_list), 500):
            chunk = kid_list[i : i + 500]
            ph = ",".join("?" for _ in chunk)
            rows = conn.execute(
                f"SELECT knowledge_id, source_page, source_block_id, source_fingerprint, role FROM knowledge_sources WHERE graph_id = ? AND knowledge_id IN ({ph}) {order_sql}",
                (graph_id, *chunk),
            ).fetchall()
            for kid, sp, blk, fp, role in rows:
                out.setdefault(kid, []).append({"source_page": sp, "source_block_id": blk, "source_fingerprint": fp, "role": role})
    else:
        rows = conn.execute(
            f"SELECT knowledge_id, source_page, source_block_id, source_fingerprint, role FROM knowledge_sources WHERE graph_id = ? {order_sql}",
            (graph_id,),
        ).fetchall()
        for kid, sp, blk, fp, role in rows:
            out.setdefault(kid, []).append({"source_page": sp, "source_block_id": blk, "source_fingerprint": fp, "role": role})
    return out


def _batch_fetch_images(
    conn: sqlite3.Connection,
    graph_id: str,
    target_kids: set[str] | None = None,
) -> dict[str, list[dict[str, object]]]:
    """Fetch image_evidence in 1 (or few chunked) SQL queries instead of N+1."""
    out: dict[str, list[dict[str, object]]] = {}
    if target_kids is not None:
        kid_list = sorted(target_kids)
        for i in range(0, len(kid_list), 500):
            chunk = kid_list[i : i + 500]
            ph = ",".join("?" for _ in chunk)
            rows = conn.execute(
                f"""SELECT knowledge_id, source_page, source_block_id, relative_path,
                           size_bytes, mtime_ns, content_hash, verified_at, evidence_status
                    FROM image_evidence WHERE graph_id = ? AND knowledge_id IN ({ph})
                    ORDER BY knowledge_id, relative_path""",
                (graph_id, *chunk),
            ).fetchall()
            for kid, sp, blk, rel, sz, mt, h, ver, est in rows:
                out.setdefault(kid, []).append({
                    "source_page": sp, "source_block_id": blk, "relative_path": rel,
                    "size_bytes": sz, "mtime_ns": mt, "content_hash": h,
                    "verified_at": ver, "evidence_status": est,
                })
    else:
        rows = conn.execute(
            """SELECT knowledge_id, source_page, source_block_id, relative_path,
                      size_bytes, mtime_ns, content_hash, verified_at, evidence_status
               FROM image_evidence WHERE graph_id = ?
               ORDER BY knowledge_id, relative_path""",
            (graph_id,),
        ).fetchall()
        for kid, sp, blk, rel, sz, mt, h, ver, est in rows:
            out.setdefault(kid, []).append({
                "source_page": sp, "source_block_id": blk, "relative_path": rel,
                "size_bytes": sz, "mtime_ns": mt, "content_hash": h,
                "verified_at": ver, "evidence_status": est,
            })
    return out


def _select_with_budget_and_reservation(
    scored: list[tuple[tuple[float, int, int, str, str], dict[str, object]]],
    *,
    limit: int,
    max_chars: int,
    measure_fn,
    has_explicit_layer: bool,
    has_query: bool,
    allow_reservation: bool,
) -> tuple[list[dict[str, object]], list[dict[str, object]], int, int, int | None]:
    """Select items in strict original relevance order, with minimal budget-aware tail backfill.

    Guarantees:
    - Never demotes a naturally high-ranked `case` (or `map`).
    - Counts naturally included cases/maps toward the soft quota; no reordering when met.
    - Respects BOTH `limit` and `max_chars` (1-for-1 tail replacement only when candidate fits).
    - Never displaces `manual_correction`.
    - In query mode, never forces in weak matches (`cand_score < 0.5 * victim_score`).
    - Re-sorts final selected indices back into original relevance order.
    """
    if limit <= 0 or not scored:
        return [], [it for _, it in scored], 0, len(scored), None

    sel_idx: list[int] = []
    sel_set: set[int] = set()
    reason_by_idx: dict[int, str] = {}
    budget_skip_lens: dict[int, int] = {}

    # Pass 1: greedy selection in strict original order.
    for idx, (_, item) in enumerate(scored):
        if len(sel_idx) >= limit:
            for rem_i in range(idx, len(scored)):
                reason_by_idx[rem_i] = "limit"
            break
        trial_len = measure_fn([*(scored[i][1] for i in sel_idx), item])
        if trial_len > max_chars:
            reason_by_idx[idx] = "budget"
            budget_skip_lens[idx] = trial_len
            continue
        sel_idx.append(idx)
        sel_set.add(idx)

    # Pass 2: minimal tail backfill only when actually starving an important category.
    if allow_reservation and not has_explicit_layer and len(sel_idx) >= 4 and len(sel_idx) < len(scored):
        non_corr_selected = [i for i in sel_idx if str(scored[i][1]["kind"]) != "manual_correction"]
        eligible_slots = len(non_corr_selected)
        if eligible_slots >= 4:
            def _score_of(i: int) -> float:
                return float(scored[i][1].get("match_score") or 0.0)

            def _is_backfill_eligible(cand_i: int, victim_i: int) -> bool:
                if not has_query:
                    return True
                v_score = _score_of(victim_i)
                if v_score <= 0:
                    return True
                return _score_of(cand_i) >= 0.5 * v_score

            def _try_backfill(target_layer: str, quota: int, protected_layers: dict[str, int]) -> None:
                nonlocal sel_idx
                present = sum(
                    1
                    for i in sel_idx
                    if str(scored[i][1]["kind"]) != "manual_correction"
                    and str(scored[i][1].get("layer") or "") == target_layer
                )
                deficit = quota - present
                if deficit <= 0:
                    return
                omitted_cands = [
                    i
                    for i in range(len(scored))
                    if i not in sel_set
                    and str(scored[i][1]["kind"]) != "manual_correction"
                    and str(scored[i][1].get("layer") or "") == target_layer
                ]
                # Protect rank #1 and the entire top half of naturally selected items from eviction;
                # backfill may only swap genuine tail items, and abandons backfill if they can't fit.
                tail_start = max(1, len(sel_idx) // 2)
                max_trials = max(12, quota * 6)
                trials = 0
                for cand_i in omitted_cands:
                    if deficit <= 0 or trials >= max_trials:
                        break
                    cand_item = scored[cand_i][1]
                    # Cheap lower-bound rejection for obviously oversized items (zero payload rebuilds).
                    raw_cand_len = len(str(cand_item.get("title") or "")) + len(str(cand_item.get("content") or ""))
                    if raw_cand_len > max_chars:
                        continue
                    # Try replacing the lowest-ranked non-correction, non-protected safe-tail item.
                    layer_counts: dict[str, int] = {}
                    for si in sel_idx:
                        if str(scored[si][1]["kind"]) != "manual_correction":
                            ly = str(scored[si][1].get("layer") or "")
                            layer_counts[ly] = layer_counts.get(ly, 0) + 1
                    replaced = False
                    for pos in range(len(sel_idx) - 1, tail_start - 1, -1):
                        if trials >= max_trials:
                            break
                        vic_i = sel_idx[pos]
                        vic_kind = str(scored[vic_i][1]["kind"])
                        if vic_kind == "manual_correction":
                            continue
                        if str(cand_item["status"]) == "candidate" and str(scored[vic_i][1]["status"]) != "candidate":
                            continue
                        vic_lyr = str(scored[vic_i][1].get("layer") or "")
                        if vic_lyr == target_layer:
                            continue
                        min_keep = protected_layers.get(vic_lyr, 0)
                        if min_keep > 0 and layer_counts.get(vic_lyr, 0) <= min_keep:
                            continue
                        if not _is_backfill_eligible(cand_i, vic_i):
                            continue
                        trials += 1
                        trial_items = [scored[i][1] for i in sel_idx if i != vic_i] + [cand_item]
                        if measure_fn(trial_items) <= max_chars:
                            cand_reason = reason_by_idx.pop(cand_i, "limit")
                            reason_by_idx[vic_i] = cand_reason
                            sel_set.remove(vic_i)
                            sel_set.add(cand_i)
                            sel_idx[pos] = cand_i
                            deficit -= 1
                            replaced = True
                            break
                    if not replaced:
                        # Safe tail swap couldn't fit or wasn't eligible; skip cleanly.
                        continue

            all_cases_cnt = sum(
                1
                for _, it in scored
                if str(it["kind"]) != "manual_correction" and str(it.get("layer") or "") == "case"
            )
            all_maps_cnt = sum(
                1
                for _, it in scored
                if str(it["kind"]) != "manual_correction" and str(it.get("layer") or "") == "map"
            )
            case_quota = (
                min(all_cases_cnt, max(2, eligible_slots // 4))
                if eligible_slots >= 6
                else min(all_cases_cnt, 1)
            )
            map_quota = 1 if (not has_query and all_maps_cnt > 0) else 0

            # Protect at least 1 map when browsing, and protect reserved case slots.
            if map_quota > 0:
                _try_backfill("map", map_quota, {"case": case_quota, "judgment": 1})
            if case_quota > 0:
                _try_backfill("case", case_quota, {"map": map_quota})

            sel_idx.sort()

    selected = [scored[i][1] for i in sel_idx]
    omitted_items: list[dict[str, object]] = []
    omitted_due_to_budget = 0
    omitted_due_to_limit = 0
    min_budget_for_next: int | None = None
    for idx in range(len(scored)):
        if idx in sel_set:
            continue
        it = scored[idx][1]
        omitted_items.append(it)
        rsn = reason_by_idx.get(idx, "limit")
        if rsn == "budget":
            omitted_due_to_budget += 1
            blen = budget_skip_lens.get(idx)
            if blen is None:
                blen = measure_fn([*selected, it])
            if min_budget_for_next is None or blen < min_budget_for_next:
                min_budget_for_next = blen
        else:
            omitted_due_to_limit += 1

    return selected, omitted_items, omitted_due_to_budget, omitted_due_to_limit, min_budget_for_next


def _compute_omission_diagnostics(omitted_items: list[dict[str, object]]) -> dict[str, object]:
    """Compute low-cost omission hints across omitted valid items only (zero side-channel)."""
    if not omitted_items:
        return {
            "omitted_by_layer": {},
            "omitted_critical": 0,
            "omitted_corrections": 0,
            "omitted_with_exceptions": 0,
            "omitted_with_conditions": 0,
            "suggest_expand": False,
        }
    by_layer: dict[str, int] = {}
    critical = 0
    corrections = 0
    with_exceptions = 0
    with_conditions = 0
    for it in omitted_items:
        lyr = str(it.get("layer") or "unknown")
        by_layer[lyr] = by_layer.get(lyr, 0) + 1
        kind = str(it.get("kind") or "")
        excs = it.get("exceptions") or []
        conds = it.get("conditions") or []
        if excs:
            with_exceptions += 1
        if conds:
            with_conditions += 1
        if kind == "manual_correction":
            corrections += 1
        if kind in ("manual_correction", "user_principle") or (lyr == "case" and bool(excs)):
            critical += 1
    return {
        "omitted_by_layer": by_layer,
        "omitted_critical": critical,
        "omitted_corrections": corrections,
        "omitted_with_exceptions": with_exceptions,
        "omitted_with_conditions": with_conditions,
        "suggest_expand": bool(critical > 0 or by_layer.get("case", 0) > 0),
    }


def _extract_query_spec(
    queries: list[str],
    aliases: dict[str, list[str]] | None = None,
) -> tuple[list[str], list[tuple[str, float, str]]]:
    """Extract cleaned phrases and weighted (term, weight, group) tuples.

    Groups tie aliases back to the caller's original query concept so matching
    both a term and its alias doesn't double-count multi-concept coverage.
    """
    phrases: list[str] = []
    seen_phrases: set[str] = set()
    terms: list[tuple[str, float, str]] = []
    seen_terms: dict[str, float] = {}

    def _add_term(tok: str, weight: float, group: str) -> None:
        t = tok.strip().lower()
        if not t or len(t) < 2:
            return
        if t in seen_terms:
            if weight > seen_terms[t]:
                seen_terms[t] = weight
                for i, (et, _ew, eg) in enumerate(terms):
                    if et == t:
                        terms[i] = (t, weight, eg)
                        break
            return
        seen_terms[t] = weight
        terms.append((t, weight, group))

    alias_lookup: dict[str, list[str]] = {}
    if aliases:
        for k, vals in aliases.items():
            kl = str(k).strip().lower()
            if not kl:
                continue
            vlist = [str(v).strip().lower() for v in vals if str(v).strip()]
            if vlist:
                alias_lookup[kl] = vlist

    for raw_q in queries:
        q_clean = raw_q.strip().lower()
        if not q_clean:
            continue
        if len(q_clean) >= 2 and q_clean not in seen_phrases:
            seen_phrases.add(q_clean)
            phrases.append(q_clean)
        # Preserve symbol-bearing terms like `P/E`, `R:R`, `C++`, `C#`, `>=50%`, `v0.3.21`
        for sym_part in _SYM_PRESERVE_SPLIT_RE.split(q_clean):
            sp = sym_part.strip(".,;:!?")
            if sp and len(sp) >= 2 and _HAS_SYM_TOKEN_RE.search(sp) and not _CJK_RUN_RE.search(sp):
                _add_term(sp, 1.0, sp)
                for a_val in alias_lookup.get(sp, ()):
                    _add_term(a_val, 0.7, sp)
        for part in _QUERY_SPLIT_RE.split(q_clean):
            p = part.strip()
            if not p:
                continue
            if len(p) >= 2:
                _add_term(p, 1.0, p)
                for a_val in alias_lookup.get(p, ()):
                    _add_term(a_val, 0.7, p)
            if len(p) >= 4:
                for run in _CJK_RUN_RE.findall(p):
                    if len(run) >= 4:
                        for i in range(len(run) - 1):
                            sub = run[i : i + 2]
                            _add_term(sub, 0.35, p)
                            for a_val in alias_lookup.get(sub, ()):
                                _add_term(a_val, 0.25, p)
        # Also allow whole-phrase alias expansion
        for a_val in alias_lookup.get(q_clean, ()):
            _add_term(a_val, 0.7, q_clean)
    return phrases, terms


def _detect_query_intent_layer(phrases: list[str], raw_queries: list[str]) -> str:
    joined = " ".join(phrases + [q.lower() for q in raw_queries])
    if any(m in joined for m in _CASE_INTENT_MARKERS):
        return "case"
    if any(m in joined for m in _MAP_INTENT_MARKERS):
        return "map"
    return ""


_ASCII_WORD_RE = re.compile(r"^[a-z0-9]+$")
_ASCII_BOUNDARY_CACHE: dict[str, re.Pattern[str]] = {}


def _ascii_term_pattern(tok: str) -> re.Pattern[str] | None:
    pat = _ASCII_BOUNDARY_CACHE.get(tok)
    if pat is not None:
        return pat
    if _ASCII_WORD_RE.match(tok):
        pat = re.compile(rf"(?<![a-z0-9]){re.escape(tok)}(?![a-z0-9])")
    elif tok.isascii() and any(ch in tok for ch in "+#/.:_-"):
        lead = r"(?<![a-z0-9])" if tok[0].isalnum() else ""
        trail = r"(?![a-z0-9])" if tok[-1].isalnum() else r"(?![a-z0-9+#])"
        pat = re.compile(rf"{lead}{re.escape(tok)}{trail}")
    else:
        return None
    if len(_ASCII_BOUNDARY_CACHE) < 512:
        _ASCII_BOUNDARY_CACHE[tok] = pat
    return pat


def _term_in_text(tok: str, text_l: str) -> bool:
    """Unicode/CJK-safe boundary matcher preventing short ASCII acronym false positives
    (e.g. `MA` vs `market`, `PE` vs `open`/`type`, `AI` vs `email`) while matching `MA均线`,
    `PE估值`, `C++`, `C#`, `.NET`, `P/E`, `R:R`, `T+1`, and `EMA20` accurately."""
    if not tok or not text_l or tok not in text_l:
        return False
    pat = _ascii_term_pattern(tok)
    if pat is not None:
        return pat.search(text_l) is not None
    return True


def _term_count(tok: str, text_l: str) -> int:
    if not tok or not text_l or tok not in text_l:
        return 0
    pat = _ascii_term_pattern(tok)
    if pat is not None:
        return len(pat.findall(text_l))
    return text_l.count(tok)


def _score_single_query_fields(
    phrases: list[str],
    weighted_terms: list[tuple[str, float, str]],
    *,
    title_l: str,
    topic_l: str,
    cond_l: str,
    exc_l: str,
    content_l: str,
    src_l: str,
    alias_l: str,
    phen_l: str,
) -> tuple[float, set[str], str]:
    """Score one query expression against direct fields + alias/phenomenon cues.

    `confusable` cues are NEVER passed here (0.0 positive boost).
    Returns `(raw_score, matched_terms, match_tier)`.
    """
    score = 0.0
    matched_terms: set[str] = set()
    matched_primary_groups: set[str] = set()
    matched_sub_groups: set[str] = set()
    hit_direct = False
    hit_alias = False
    hit_phen = False

    for ph in phrases:
        if _term_in_text(ph, title_l):
            score += 6.0
            hit_direct = True
        if _term_in_text(ph, content_l):
            score += 3.0
            hit_direct = True
        if _term_in_text(ph, cond_l) or _term_in_text(ph, exc_l):
            score += 2.0
            hit_direct = True
        if alias_l and _term_in_text(ph, alias_l):
            score += 3.5
            hit_alias = True
        if phen_l and _term_in_text(ph, phen_l):
            score += 1.8
            hit_phen = True

    for tok, w, grp in weighted_terms:
        hit_any = False
        if _term_in_text(tok, title_l):
            score += 5.0 * w
            hit_any = True
            hit_direct = True
        if _term_in_text(tok, topic_l):
            score += 2.5 * w
            hit_any = True
            hit_direct = True
        if _term_in_text(tok, cond_l):
            score += 2.5 * w
            hit_any = True
            hit_direct = True
        if _term_in_text(tok, exc_l):
            score += 2.5 * w
            hit_any = True
            hit_direct = True
        cnt_c = _term_count(tok, content_l)
        if cnt_c:
            score += (1.5 + min(cnt_c - 1, 2) * 0.4) * w
            hit_any = True
            hit_direct = True
        if _term_in_text(tok, src_l):
            score += 1.0 * w
            hit_any = True
            hit_direct = True
        if alias_l and _term_in_text(tok, alias_l):
            score += 2.5 * w
            hit_any = True
            hit_alias = True
        if phen_l and _term_in_text(tok, phen_l):
            score += 1.2 * w
            hit_any = True
            hit_phen = True
        if hit_any:
            matched_terms.add(tok)
            if w >= 0.7:
                matched_primary_groups.add(grp)
            else:
                matched_sub_groups.add(grp)

    if not matched_terms:
        return 0.0, matched_terms, "none"

    covered_groups = matched_primary_groups | matched_sub_groups
    if len(covered_groups) > 1:
        score += 2.0 * (len(covered_groups) - 1)
    if matched_primary_groups:
        score += 1.5 * len(matched_primary_groups)
    tier = "direct" if hit_direct else ("alias" if hit_alias else ("phenomenon" if hit_phen else "none"))
    return score, matched_terms, tier


def _score_item_fields(
    phrases: list[str],
    weighted_terms: list[tuple[str, float, str]],
    *,
    topic: str,
    title: str,
    content: str,
    conditions: list[str],
    exceptions: list[str],
    source_page: str,
    all_source_names: str,
    kind: str,
    layer: str,
    prefer_layer: str | None,
    intent_layer: str,
    alias_cues: list[str] | None = None,
    phenomenon_cues: list[str] | None = None,
    per_query_specs: list[tuple[list[str], list[tuple[str, float, str]]]] | None = None,
) -> tuple[float, int]:
    """Return deterministic (score, distinct_term_hits)."""
    score, hits, _tier = _score_item_fields_ex(
        phrases,
        weighted_terms,
        topic=topic,
        title=title,
        content=content,
        conditions=conditions,
        exceptions=exceptions,
        source_page=source_page,
        all_source_names=all_source_names,
        kind=kind,
        layer=layer,
        prefer_layer=prefer_layer,
        intent_layer=intent_layer,
        alias_cues=alias_cues,
        phenomenon_cues=phenomenon_cues,
        per_query_specs=per_query_specs,
    )
    return score, hits


def _score_item_fields_ex(
    phrases: list[str],
    weighted_terms: list[tuple[str, float, str]],
    *,
    topic: str,
    title: str,
    content: str,
    conditions: list[str],
    exceptions: list[str],
    source_page: str,
    all_source_names: str,
    kind: str,
    layer: str,
    prefer_layer: str | None,
    intent_layer: str,
    alias_cues: list[str] | None = None,
    phenomenon_cues: list[str] | None = None,
    per_query_specs: list[tuple[list[str], list[tuple[str, float, str]]]] | None = None,
) -> tuple[float, int, str]:
    """Return deterministic `(score, distinct_term_hits, match_tier)`.

    When `per_query_specs` has >= 2 queries (host AI semantic bridge), scores each query
    independently and fuses via `max_score + min(1.5, 0.5 * (matched_q_cnt - 1))` so
    synonymous rewrites never inflate a score into fake multi-evidence strength.
    """
    if not weighted_terms and not phrases:
        return 1.0, 1, "direct"

    title_l = title.lower()
    topic_l = topic.lower()
    cond_l = " ".join(conditions).lower()
    exc_l = " ".join(exceptions).lower()
    content_l = content.lower()
    src_l = f"{source_page} {all_source_names}".lower()
    alias_l = " ".join(alias_cues).lower() if alias_cues else ""
    phen_l = " ".join(phenomenon_cues).lower() if phenomenon_cues else ""

    tier_rank = {"direct": 3, "alias": 2, "phenomenon": 1, "none": 0}
    if per_query_specs and len(per_query_specs) >= 2:
        best_score = 0.0
        best_tier = "none"
        matched_q_cnt = 0
        union_terms: set[str] = set()
        for q_ph, q_wt in per_query_specs:
            qs, qt, qtier = _score_single_query_fields(
                q_ph, q_wt,
                title_l=title_l, topic_l=topic_l, cond_l=cond_l,
                exc_l=exc_l, content_l=content_l, src_l=src_l,
                alias_l=alias_l, phen_l=phen_l,
            )
            if qt:
                matched_q_cnt += 1
                union_terms.update(qt)
                if qs > best_score:
                    best_score = qs
                if tier_rank[qtier] > tier_rank[best_tier]:
                    best_tier = qtier
        if not union_terms:
            return 0.0, 0, "none"
        score = best_score + min(1.5, 0.5 * max(0, matched_q_cnt - 1))
        matched_terms = union_terms
        tier = best_tier
    else:
        score, matched_terms, tier = _score_single_query_fields(
            phrases, weighted_terms,
            title_l=title_l, topic_l=topic_l, cond_l=cond_l,
            exc_l=exc_l, content_l=content_l, src_l=src_l,
            alias_l=alias_l, phen_l=phen_l,
        )
        if not matched_terms:
            return 0.0, 0, "none"

    # Layer prioritization: explicit caller preference > detected generic intent > gentle default
    target_layer = prefer_layer or intent_layer
    if target_layer:
        if layer == target_layer:
            score += 4.0 if prefer_layer else (4.0 if intent_layer == "case" else 3.0)
    else:
        if layer == "judgment":
            score += 0.5
        elif layer == "map":
            score += 0.25

    if kind == "manual_correction":
        score += 1.0

    return round(score, 4), len(matched_terms), tier


def _build_compact_payload(
    entries: list[dict[str, object]],
    *,
    short_ids: dict[str, str],
    include_candidates: bool,
    candidates_only: bool,
) -> dict[str, object]:
    """Build expression-layer compact JSON payload without losing core semantics or boundaries."""
    src_counts: dict[str, int] = {}
    note_counts: dict[str, int] = {}
    prepared: list[tuple[dict[str, object], list[str]]] = []

    for e in entries:
        sp = str(e["source_page"])
        src_counts[sp] = src_counts.get(sp, 0) + 1
        for dep in (e["embedded_sources"] or []):  # type: ignore[union-attr]
            src_counts[dep] = src_counts.get(dep, 0) + 1
        for dep in (e["referenced_sources"] or []):  # type: ignore[union-attr]
            src_counts[dep] = src_counts.get(dep, 0) + 1
        for ev_row in (e.get("evidence") or []):  # type: ignore[union-attr]
            src_counts[str(ev_row["source_page"])] = src_counts.get(str(ev_row["source_page"]), 0) + 1
        layer = str(e.get("layer") or "")
        trimmed_notes = _strip_redundant_layer_note(list(e["unverified_notes"]), layer)  # type: ignore[arg-type]
        for n in trimmed_notes:
            if len(n) > 5:
                note_counts[n] = note_counts.get(n, 0) + 1
        prepared.append((e, trimmed_notes))

    # Build source dictionary (stable ordering by frequency then name)
    src_map: dict[str, str] = {}
    src_inv: dict[str, str] = {}
    for idx, (sp, _cnt) in enumerate(sorted(src_counts.items(), key=lambda x: (-x[1], x[0])), 1):
        sk = f"S{idx}"
        src_map[sk] = sp
        src_inv[sp] = sk

    # Factor out ONLY notes repeated >= 2 times across the included set
    note_map: dict[str, str] = {}
    note_inv: dict[str, str] = {}
    n_idx = 1
    for note, cnt in sorted(note_counts.items(), key=lambda x: (-x[1], -len(x[0]), x[0])):
        if cnt >= 2:
            nk = f"N{n_idx}"
            note_map[nk] = note
            note_inv[note] = nk
            n_idx += 1

    formal_out: list[dict[str, object]] = []
    cand_out: list[dict[str, object]] = []
    for e, trimmed_notes in prepared:
        kid = str(e["knowledge_id"])
        kind = str(e["kind"])
        status = str(e["status"])
        layer = str(e.get("layer") or "")
        ev_scope = str(e.get("evidence_scope") or "full")
        c_item: dict[str, object] = {
            "id": short_ids.get(kid, kid[:8]),
            "t": e["title"],
            "c": e["content"],
            "k": _COMPACT_KIND.get(kind, kind),
        }
        expected_default_status = "candidate" if kind in ("candidate", "ai_inference") else "active"
        if e.get("legacy_unapproved_ai"):
            c_item["st"] = "legacy_ai"
        elif status != expected_default_status:
            c_item["st"] = status
        if layer:
            c_item["l"] = layer
        c_item["s"] = src_inv[str(e["source_page"])]
        blk = str(e.get("source_block_id") or "")
        if blk:
            c_item["b"] = blk[:8]
        emb = [src_inv[p] for p in (e.get("embedded_sources") or [])]  # type: ignore[union-attr]
        if emb:
            c_item["emb"] = emb
        ref = [src_inv[p] for p in (e.get("referenced_sources") or [])]  # type: ignore[union-attr]
        if ref:
            c_item["ref"] = ref
        ev_rows = list(e.get("evidence") or [])  # type: ignore[arg-type]
        if ev_rows:
            compact_ev: list[list[str]] = []
            for ev_row in ev_rows:
                rc = _COMPACT_EV_ROLE.get(str(ev_row["role"]), str(ev_row["role"]))
                sk = src_inv[str(ev_row["source_page"])]
                eblk = str(ev_row.get("source_block_id") or "")
                compact_ev.append([rc, sk, eblk[:8]] if eblk else [rc, sk])
            c_item["ev_src"] = compact_ev
        conds = list(e.get("conditions") or [])  # type: ignore[arg-type]
        if conds:
            c_item["cond"] = conds
        excs = list(e.get("exceptions") or [])  # type: ignore[arg-type]
        if excs:
            c_item["exc"] = excs
        ev_code = _COMPACT_EV.get(ev_scope, ev_scope)
        if ev_code:
            c_item["ev"] = ev_code
        lim_list = [note_inv.get(n, n) for n in trimmed_notes]
        if lim_list:
            c_item["lim"] = lim_list
        img_ev = list(e.get("image_evidence") or [])  # type: ignore[arg-type]
        if img_ev:
            c_item["img"] = [
                [str(im["relative_path"]), str(im["evidence_status"]), str(im["content_hash"])[:8]]
                for im in img_ev
            ]
        # Only emitted when caller explicitly requested `--explain` (zero overhead by default).
        tier_val = e.get("match_tier")
        if tier_val:
            c_item["why"] = {"d": "dir", "a": "alias", "p": "phen"}.get(str(tier_val)[0], str(tier_val))
        cf_cues = e.get("confusable_cues")
        if cf_cues:
            c_item["cf"] = cf_cues

        is_cand_entry = (status == "candidate" or bool(e.get("legacy_unapproved_ai")))
        if is_cand_entry:
            cand_out.append(c_item)
        else:
            formal_out.append(c_item)

    payload: dict[str, object] = {}
    if src_map:
        payload["sources"] = src_map
    if note_map:
        payload["notes"] = note_map
    if candidates_only:
        payload["candidates"] = cand_out
    elif include_candidates:
        payload["items"] = formal_out
        payload["candidates"] = cand_out
    else:
        payload["items"] = formal_out
    return payload


def _compact_json_len(payload: dict[str, object]) -> int:
    return len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))


@dataclass(frozen=True)
class EvidenceSource:
    page: str
    fingerprint: str = ""
    block_id: str = ""
    role: str = "supporting"
    graph_id: str = ""


@dataclass
class KnowledgeItem:
    topic: str
    title: str
    content: str
    kind: KnowledgeKind
    source_graph_id: str
    source_page: str
    source_fingerprint: str
    source_block_id: str = ""
    conditions: list[str] | None = None
    exceptions: list[str] | None = None
    status: str = ""
    knowledge_id: str = ""
    supersedes_id: str = ""
    evidence_scope: str = "full"
    unverified_notes: list[str] | None = None
    evidence: list[EvidenceSource] | None = None
    expected_rev: int | None = None


def normalize_evidence_list(
    graph_id: str,
    primary_page: str,
    primary_block_id: str,
    primary_fp: str,
    raw_evidence: list[EvidenceSource] | None,
) -> tuple[bool, list[EvidenceSource], str]:
    """Validate and canonically sort supplemental evidence sources under schema v8 PK.

    Enforces:
    - Same graph_id only (no cross-graph evidence binding)
    - Allowed supplemental roles only (`supporting`/`condition`/`exception`/`case`)
    - Order-independent deduplication of identical entries
    - Explicit conflict rejection when same (page, block_id) carries conflicting role or fp
      (prevents silent role overwrite under v8 PK `(knowledge_id, graph_id, source_page, source_block_id)`)
    """
    if not raw_evidence:
        return True, [], "ok"
    seen: dict[tuple[str, str], tuple[str, str]] = {
        (primary_page, primary_block_id or ""): ("primary", primary_fp or "")
    }
    normalized: list[EvidenceSource] = []
    for ev in raw_evidence:
        page = (ev.page or "").strip()
        blk = (ev.block_id or "").strip()
        fp = (ev.fingerprint or "").strip()
        role = (ev.role or "supporting").strip().lower()
        ev_gid = (ev.graph_id or "").strip()
        if not page:
            return False, [], "evidence_page_empty"
        if ev_gid and ev_gid != graph_id:
            return False, [], f"cross_graph_evidence_forbidden:{page}"
        if role == "primary":
            return False, [], "evidence_role_primary_reserved_for_main_source"
        if role in ("embedded", "referenced"):
            return False, [], f"evidence_role_auto_managed:{role}"
        if role not in EVIDENCE_ROLES:
            return False, [], f"invalid_evidence_role:{role}"
        key = (page, blk)
        if key in seen:
            prev_role, prev_fp = seen[key]
            if prev_role != role:
                return False, [], f"duplicate_evidence_source_role_conflict:{page}:{blk or 'page'}:{prev_role}!={role}"
            if prev_fp and fp and prev_fp != fp:
                return False, [], f"duplicate_evidence_source_fp_conflict:{page}:{blk or 'page'}"
            continue
        seen[key] = (role, fp)
        normalized.append(EvidenceSource(page=page, fingerprint=fp, block_id=blk, role=role, graph_id=graph_id))
    normalized.sort(key=lambda e: (e.role, e.page, e.block_id, e.fingerprint))
    return True, normalized, "ok"


def _canonical_evidence_signature(sources: list[dict[str, str]]) -> tuple[tuple[str, str, str, str], ...]:
    """Order-independent signature of explicit evidence rows (excludes auto dep rows)."""
    return tuple(
        sorted(
            (s["source_page"], s["source_block_id"], s["source_fingerprint"], s["role"])
            for s in sources
            if s["role"] in EXPLICIT_SOURCE_ROLES
        )
    )


def _canonical_image_signature(img_rows: list[dict[str, object]] | list[ImageEvidence]) -> tuple[tuple[str, str, str, str], ...]:
    """Order-independent semantic signature of image evidence (excludes volatile mtime/size/verified_at/status)."""
    norm: list[tuple[str, str, str, str]] = []
    for im in img_rows:
        if isinstance(im, ImageEvidence):
            sp = im.source_page
            blk = im.source_block_id or ""
            rel = im.relative_path.replace("\\", "/")
            h = im.content_hash.strip().lower()
        else:
            sp = str(im.get("source_page") or "")
            blk = str(im.get("source_block_id") or "")
            rel = str(im.get("relative_path") or "").replace("\\", "/")
            h = str(im.get("content_hash") or "").strip().lower()
        norm.append((sp, blk, rel, h))
    return tuple(sorted(set(norm)))


def _safe_topic_filename(graph_id: str, topic: str) -> str:
    h = hashlib.sha256(topic.encode("utf-8")).hexdigest()[:8]
    return f"L2-{graph_id}-{h}.md"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _extract_query_terms(queries: list[str]) -> list[str]:
    terms: list[str] = []
    seen: set[str] = set()

    def _add(tok: str) -> None:
        tok = tok.strip().lower()
        if tok and tok not in seen:
            seen.add(tok)
            terms.append(tok)

    for q in queries:
        for part in q.split():
            p = part.strip()
            if not p:
                continue
            if len(p) <= 6:
                _add(p)
            else:
                cjk_runs = _CJK_RUN_RE.findall(p)
                if cjk_runs:
                    for run in cjk_runs:
                        if len(run) <= 4:
                            _add(run)
                        else:
                            for i in range(len(run) - 1):
                                _add(run[i : i + 2])
                else:
                    _add(p)
    return terms


def _item_sources(conn: sqlite3.Connection, knowledge_id: str) -> list[dict[str, str]]:
    rows = conn.execute(
        """
        SELECT source_page, source_block_id, source_fingerprint, role
        FROM knowledge_sources
        WHERE knowledge_id = ?
        ORDER BY CASE WHEN role='primary' THEN 0
                      WHEN role IN ('supporting','condition','exception','case') THEN 1
                      ELSE 2 END,
                 role, source_page, source_block_id
        """,
        (knowledge_id,),
    ).fetchall()
    return [
        {"source_page": r[0], "source_block_id": r[1], "source_fingerprint": r[2], "role": r[3]}
        for r in rows
    ]


def _resolve_effective_rules_for_render(
    knowledge_dir: Path,
    graph_id: str,
    explicit_rules: ScopeRules | None,
) -> ScopeRules | None:
    persisted, p_status = load_persisted_rules_checked(knowledge_dir.parent, graph_id)
    if p_status == "rules_unreadable":
        raise RulesUnavailableError("rules_unreadable")
    if persisted is not None and explicit_rules is not None:
        return merge_rules(persisted, explicit_rules)
    return persisted if persisted is not None else explicit_rules


def render_l2_markdown(
    conn: sqlite3.Connection,
    knowledge_dir: Path,
    graph_id: str,
    topic: str,
    effective_rules: ScopeRules | None = None,
) -> Path:
    knowledge_dir.mkdir(parents=True, exist_ok=True)
    eff_rules = _resolve_effective_rules_for_render(knowledge_dir, graph_id, effective_rules)
    md_path = knowledge_dir / _safe_topic_filename(graph_id, topic)

    with file_lock(md_path.with_suffix(".lock")):
        # Re-read authoritative rows & persisted rules inside the file lock so concurrent writers
        # always converge to the latest committed DB state and never re-emit revoked content.
        eff_rules = _resolve_effective_rules_for_render(knowledge_dir, graph_id, effective_rules)
        rows_full = conn.execute(
            """
            SELECT knowledge_id, title, content, kind, status, conditions_json, exceptions_json,
                   evidence_scope, unverified_notes_json
            FROM knowledge_items
            WHERE graph_id = ? AND topic = ?
            ORDER BY created_at, knowledge_id
            """,
            (graph_id, topic),
        ).fetchall()
        # Batch-fetch sources, image_evidence, and catalog_state in 3 SQL queries instead of 3*N!
        active_kids = {str(r[0]) for r in rows_full if r[4] not in ("withdrawn", "isolated")}
        sources_by_kid = _batch_fetch_sources(conn, graph_id, active_kids) if active_kids else {}
        images_by_kid = _batch_fetch_images(conn, graph_id, active_kids) if active_kids else {}
        needed_pages = {
            s["source_page"]
            for sl in sources_by_kid.values()
            for s in sl
            if not is_dialogue_source(s["source_page"])
        }
        cs_map: dict[str, tuple[str, str]] = {}
        if needed_pages:
            pl = sorted(needed_pages)
            for i in range(0, len(pl), 500):
                chunk = pl[i : i + 500]
                ph = ",".join("?" for _ in chunk)
                for pg, cst, lerr in conn.execute(
                    f"SELECT page, status, last_error FROM catalog_state WHERE graph_id = ? AND page IN ({ph})",
                    (graph_id, *chunk),
                ).fetchall():
                    cs_map[str(pg)] = (str(cst), str(lerr or "read_failed"))
        rules_cache: dict[str, str] = {}

        def _classify_r(pg: str) -> str:
            val = rules_cache.get(pg)
            if val is None:
                val = classify_page(pg, eff_rules)  # type: ignore[arg-type]
                rules_cache[pg] = val
            return val

        lines = [f"# L2 知识：{topic}", f"> graph_id: `{graph_id}`（派生视图，权威状态以 SQLite 为准）", ""]
        isolated_count = 0
        withdrawn_count = 0
        for kid, title, content, kind, status, cond_j, exc_j, ev_scope, unv_j in rows_full:
            if status == "withdrawn":
                withdrawn_count += 1
                continue
            if status == "isolated":
                isolated_count += 1
                continue
            sources = sources_by_kid.get(kid) or []
            img_ev = images_by_kid.get(kid) or []
            revoked_by_rules = (
                eff_rules is not None
                and (
                    any(not _source_allowed_by_rules(s["source_page"], eff_rules) for s in sources)
                    or any(_classify_r(str(im["source_page"])) not in DISTILL_ALLOWED_STATES for im in img_ev)
                )
            )
            if revoked_by_rules:
                isolated_count += 1
                continue
            primary = next((s for s in sources if s["role"] == "primary"), sources[0] if sources else {"source_page": "", "source_block_id": "", "source_fingerprint": ""})
            supp_evidence = [s for s in sources if s["role"] in EVIDENCE_ROLES]
            embedded = [s["source_page"] for s in sources if s["role"] == "embedded"]
            referenced = [s["source_page"] for s in sources if s["role"] == "referenced"]
            # Check live catalog_state for `read_failed` / `stale` so derived Markdown never displays
            # an unverifiable item as healthy active!
            source_warn_labels: list[str] = []
            for s in sources:
                sp = s["source_page"]
                if is_dialogue_source(sp):
                    continue
                cs_info = cs_map.get(sp)
                if cs_info is not None and cs_info[0] == "read_failed":
                    source_warn_labels.append(f"{sp}:{cs_info[1]}")
            img_warn_labels = [
                f"{im['relative_path']}:{im['evidence_status']}"
                for im in img_ev
                if im["evidence_status"] != "active"
            ]
            display_status = status
            if kind != "manual_correction" and status in ("active", "candidate") and (source_warn_labels or img_warn_labels):
                display_status = "read_failed" if source_warn_labels else "stale"
            lines.append(f"## {title} `[{kind}]` `({display_status})`")
            lines.append(f"- id: `{kid}`")
            if source_warn_labels:
                lines.append(f"- ⚠️ 来源暂不可核验（请勿直接作为有效知识使用）：{'；'.join(source_warn_labels)}")
            if img_warn_labels:
                lines.append(f"- ⚠️ 图片证据已变更或缺失：{'；'.join(img_warn_labels)}")
            lines.append(f"- 主来源：`{primary['source_page']}` (fp: `{primary['source_fingerprint']}`)")
            for im in img_ev:
                lines.append(f"- 图片证据：`{im['relative_path']}` (sha256: `{str(im['content_hash'])[:16]}`, 状态: `{im['evidence_status']}`)")
            for ev in supp_evidence:
                blk_part = f", blk: `{ev['source_block_id']}`" if ev["source_block_id"] else ""
                lines.append(f"- 补充证据 `[{ev['role']}]`：`{ev['source_page']}` (fp: `{ev['source_fingerprint']}`{blk_part})")
            if ev_scope and ev_scope != "full":
                lines.append(f"- 证据范围：`{ev_scope}`")
            unv = json.loads(unv_j or "[]")
            if unv:
                lines.append(f"- 未验证限制：{'；'.join(unv)}")
            if primary["source_block_id"]:
                lines.append(f"- 块定位：`{primary['source_block_id']}`")
            if embedded:
                lines.append(f"- 嵌入依赖：`{'`, `'.join(embedded)}`")
            if referenced:
                lines.append(f"- 引用依赖：`{'`, `'.join(referenced)}`")
            lines.append(f"- 内容：{content}")
            conds = json.loads(cond_j or "[]")
            excs = json.loads(exc_j or "[]")
            if conds:
                lines.append(f"- 适用条件：{'；'.join(conds)}")
            if excs:
                lines.append(f"- 例外情况：{'；'.join(excs)}")
            lines.append("")
        if isolated_count:
            lines.append(f"> （已隔离受限条目数：{isolated_count}，正文与来源已隐藏）")
            lines.append("")
        if withdrawn_count:
            lines.append(f"> （已撤回条目数：{withdrawn_count}，正文与来源已隐藏）")
            lines.append("")
        atomic_write_text(md_path, "\n".join(lines))
    return md_path


def sync_rules_revocation(
    conn: sqlite3.Connection,
    knowledge_dir: Path,
    graph_id: str,
    rules: ScopeRules,
) -> dict[str, int]:
    """Immediately isolate knowledge items & redact derived Markdown for revoked sources (no full scan).

    Preserves manual_correction rows as `isolated` (never deletes them) and never auto-resurrects
    previously excluded items even if rules are later relaxed.
    """
    rows = conn.execute(
        """
        SELECT DISTINCT k.knowledge_id, k.topic, s.source_page
        FROM knowledge_items k
        JOIN knowledge_sources s ON k.knowledge_id = s.knowledge_id
        WHERE k.graph_id = ? AND k.status NOT IN ('isolated', 'withdrawn')
        UNION
        SELECT DISTINCT k.knowledge_id, k.topic, ie.source_page
        FROM knowledge_items k
        JOIN image_evidence ie ON k.knowledge_id = ie.knowledge_id
        WHERE k.graph_id = ? AND k.status NOT IN ('isolated', 'withdrawn')
        """,
        (graph_id, graph_id),
    ).fetchall()

    to_isolate: dict[str, str] = {}
    revoked_pages: set[str] = set()
    for kid, topic, sp in rows:
        if not _source_allowed_by_rules(sp, rules):
            to_isolate[kid] = topic
            revoked_pages.add(sp)

    # Also find ALL topics whose existing L2 Markdown might have been affected
    affected_topics: set[str] = set(to_isolate.values())
    if to_isolate:
        conn.execute("BEGIN IMMEDIATE")
        try:
            for kid in to_isolate:
                conn.execute("UPDATE knowledge_items SET status = 'isolated' WHERE knowledge_id = ?", (kid,))
                sync_fts_for_id(conn, kid, commit=False)
            for sp in revoked_pages:
                if classify_page(sp, rules) == "exclude":
                    conn.execute("UPDATE manual_corrections SET isolated = 1 WHERE graph_id = ? AND page = ?", (graph_id, sp))
            conn.commit()
        except Exception:
            if conn.in_transaction:
                conn.rollback()
            raise

    for topic in sorted(affected_topics):
        render_l2_markdown(conn, knowledge_dir, graph_id, topic, effective_rules=rules)

    return {
        "isolated_items": len(to_isolate),
        "redacted_topics": len(affected_topics),
    }


def write_l1_topic_map(knowledge_dir: Path, graph_id: str, topic: str, core_pages: list[str], linked_pages: list[str]) -> Path:
    knowledge_dir.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha256(topic.encode("utf-8")).hexdigest()[:8]
    path = knowledge_dir / f"L1-{graph_id}-{h}.md"
    lines = [
        f"# 主题地图：{topic}",
        f"> graph_id: `{graph_id}`",
        "",
        "## 核心入口",
        *[f"- [[{p}]]" for p in core_pages],
        "",
        "## 已关联笔记",
        *[f"- [[{p}]]" for p in linked_pages],
        "",
    ]
    with file_lock(path.with_suffix(".lock")):
        atomic_write_text(path, "\n".join(lines))
    return path


def _validate_source(
    conn: sqlite3.Connection,
    graph_id: str,
    source_page: str,
    source_fingerprint: str,
    source_block_id: str,
    allow_incomplete_candidate: bool,
    primary_only: bool = False,
) -> tuple[bool, str]:
    if is_dialogue_source(source_page):
        if source_block_id:
            return False, "dialogue_source_forbids_block_id"
        if not source_fingerprint or not source_fingerprint.startswith("dlg:"):
            return False, "dialogue_source_fingerprint_invalid"
        return True, "ok"
    row = conn.execute(
        "SELECT scope_state, status, fingerprint, primary_fingerprint, completeness FROM catalog_state WHERE graph_id = ? AND page = ?",
        (graph_id, source_page),
    ).fetchone()
    if row is None:
        return False, "source_missing_or_excluded"
    scope_state, status, fp, primary_fp, completeness = row
    if scope_state not in DISTILLABLE_SCOPES:
        return False, f"source_scope_not_distillable:{scope_state}"
    if status in ("read_failed", "stale", "restricted", "catalog_only"):
        return False, f"source_status_invalid:{status}"
    if primary_only:
        # Strict evidence boundary: primary_only MUST present the unexpanded primary_fingerprint
        # produced by `read --no-expand` AND must STILL pass completeness & unresolved_refs checks!
        if not source_fingerprint or source_fingerprint != (primary_fp or ""):
            return False, "primary_only_requires_unexpanded_primary_fp"
    else:
        if not source_fingerprint or source_fingerprint != (fp or ""):
            return False, "source_fingerprint_mismatch"
    if completeness != "complete" and not allow_incomplete_candidate:
        return False, f"source_incomplete:{completeness}"
    if not allow_incomplete_candidate:
        unres = conn.execute(
            "SELECT 1 FROM unresolved_refs WHERE graph_id = ? AND src_page = ? LIMIT 1",
            (graph_id, source_page),
        ).fetchone()
        if unres is not None:
            return False, "source_has_unresolved_refs"
    if source_block_id:
        b_row = conn.execute(
            "SELECT 1 FROM block_index WHERE graph_id = ? AND block_id = ? AND page = ?",
            (graph_id, source_block_id, source_page),
        ).fetchone()
        if b_row is None:
            return False, "source_block_id_invalid"
    return True, "ok"


def _check_missing_revise_id(
    conn: sqlite3.Connection,
    graph_id: str,
    revise_id: str,
    live_rules: ScopeRules | None,
) -> str:
    """Classify a missing `--revise-id` without leaking excluded/cross-graph metadata."""
    rid_l = revise_id.strip().lower()
    if len(rid_l) >= 4:
        rows = conn.execute(
            "SELECT knowledge_id FROM knowledge_items WHERE graph_id = ? AND status IN ('active', 'candidate') AND lower(knowledge_id) LIKE ?",
            (graph_id, f"{rid_l}%"),
        ).fetchall()
        safe_hits = 0
        for (cand_id,) in rows:
            srcs = _item_sources(conn, cand_id)
            if not srcs:
                continue
            ok = True
            for s in srcs:
                sp = s["source_page"]
                if not _source_allowed_by_rules(sp, live_rules):
                    ok = False
                    break
                if is_dialogue_source(sp):
                    continue
                c_row = conn.execute(
                    "SELECT scope_state FROM catalog_state WHERE graph_id = ? AND page = ?",
                    (graph_id, sp),
                ).fetchone()
                if c_row is None or c_row[0] not in DISTILLABLE_SCOPES:
                    ok = False
                    break
            if ok:
                safe_hits += 1
        if safe_hits > 1:
            return "ambiguous_revise_id_use_full_id"
        if safe_hits == 1:
            return "revise_requires_full_id"
    return "revise_target_not_found"


def ingest_l2_item(
    conn: sqlite3.Connection,
    knowledge_dir: Path,
    item: KnowledgeItem,
    user_approved: bool = False,
    primary_only: bool = False,
    commit: bool = True,
    agent: str = "unknown",
    effective_rules: ScopeRules | None = None,
    independent_primary_evidence: bool = False,
    image_evidence: list[ImageEvidence] | None = None,
    graph_dir: Path | None = None,
) -> tuple[bool, str]:
    if item.kind == "manual_correction":
        return False, "forbidden_kind_for_auto_ingest"
    if item.kind == "user_principle" and not user_approved:
        return False, "user_principle_requires_explicit_approval"
    if item.evidence_scope == "dialogue_ai_inference" and item.kind not in ("candidate", "ai_inference"):
        return False, "dialogue_ai_inference_must_be_candidate_or_ai_inference"
    if item.kind not in AUTO_INGEST_ALLOWED_KINDS and not (item.kind == "user_principle" and user_approved):
        return False, "forbidden_kind_for_auto_ingest"
    req_status = (item.status or "").strip()
    if req_status and req_status not in ("active", "candidate"):
        return False, f"invalid_status:{req_status}"
    if item.kind == "ai_inference" and req_status == "active" and not user_approved:
        return False, "ai_inference_active_requires_explicit_approval"
    if independent_primary_evidence and (item.kind != "candidate" or not primary_only):
        return False, "independent_primary_evidence_requires_candidate_and_primary_only"
    if not _source_allowed_by_rules(item.source_page, effective_rules):
        return False, f"source_revoked_by_rules:{classify_page(item.source_page, effective_rules)}"
    if independent_primary_evidence and any(m in item.content for m in ("[REF from ", "[EMBED from ", "[PAGE_EMBED from ")):
        return False, "independent_primary_evidence_contains_expanded_markers"

    is_revision = bool((item.knowledge_id or "").strip())
    revise_target_id = (item.knowledge_id or "").strip()

    # For explicit revisions, validate target existence & mandatory expected_rev early (and re-check inside tx!)
    evidence_explicitly_provided = item.evidence is not None
    raw_evidence_in = item.evidence if evidence_explicitly_provided else []

    ok_ev_norm, norm_evidence, ev_norm_reason = normalize_evidence_list(
        item.source_graph_id,
        item.source_page,
        item.source_block_id,
        item.source_fingerprint,
        raw_evidence_in,
    )
    if not ok_ev_norm:
        return False, ev_norm_reason

    ok_src, src_reason = _validate_source(
        conn,
        item.source_graph_id,
        item.source_page,
        item.source_fingerprint,
        item.source_block_id,
        allow_incomplete_candidate=independent_primary_evidence,
        primary_only=primary_only,
    )
    if not ok_src:
        return False, src_reason

    if commit and not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")

    try:
        # Re-read latest persisted rules inside the write transaction to block racing revocations!
        live_rules = _resolve_effective_rules_for_render(knowledge_dir, item.source_graph_id, effective_rules)

        # Revision gate (strictly NEVER falls through to create a new record!)
        existing = None
        old_topic: str | None = None
        preserved_conditions: list[str] | None = None
        preserved_exceptions: list[str] | None = None
        preserved_unv_notes: list[str] | None = None
        if is_revision:
            existing = conn.execute(
                """
                SELECT kind, created_at, created_by, revision, graph_id, status,
                       conditions_json, exceptions_json, unverified_notes_json, topic
                FROM knowledge_items
                WHERE knowledge_id = ?
                """,
                (revise_target_id,),
            ).fetchone()
            if existing is None:
                err_code = _check_missing_revise_id(conn, item.source_graph_id, revise_target_id, live_rules)
                if commit:
                    conn.rollback()
                return False, err_code
            old_topic = str(existing[9])
            if existing[4] != item.source_graph_id:
                if commit:
                    conn.rollback()
                return False, "cross_graph_revision_forbidden"
            if existing[0] == "manual_correction":
                if commit:
                    conn.rollback()
                return False, "protected_by_manual_correction"
            if existing[5] == "isolated":
                if commit:
                    conn.rollback()
                return False, "revise_target_isolated"
            if existing[5] == "withdrawn":
                if commit:
                    conn.rollback()
                return False, "revise_target_withdrawn"
            if item.expected_rev is None:
                if commit:
                    conn.rollback()
                return False, "expected_rev_required_for_revision"
            if int(existing[3]) != int(item.expected_rev):
                if commit:
                    conn.rollback()
                return False, f"revision_conflict:expected={item.expected_rev}:actual={existing[3]}"

            preserved_conditions = json.loads(existing[6] or "[]")
            preserved_exceptions = json.loads(existing[7] or "[]")
            preserved_unv_notes = json.loads(existing[8] or "[]")

            # Preserve existing supplemental evidence when caller omitted --evidence-*
            if not evidence_explicitly_provided:
                old_srcs = _item_sources(conn, revise_target_id)
                old_primary = next((s for s in old_srcs if s["role"] == "primary"), None)
                old_supp = [s for s in old_srcs if s["role"] in EVIDENCE_ROLES]
                if old_supp and old_primary is not None:
                    if (old_primary["source_page"], old_primary["source_block_id"]) != (item.source_page, item.source_block_id or ""):
                        if commit:
                            conn.rollback()
                        return False, "primary_changed_explicit_evidence_required"
                preserved_ev = [
                    EvidenceSource(
                        page=s["source_page"],
                        fingerprint=s["source_fingerprint"],
                        block_id=s["source_block_id"],
                        role=s["role"],
                        graph_id=item.source_graph_id,
                    )
                    for s in old_supp
                ]
                ok_ev_norm, norm_evidence, ev_norm_reason = normalize_evidence_list(
                    item.source_graph_id,
                    item.source_page,
                    item.source_block_id,
                    item.source_fingerprint,
                    preserved_ev,
                )
                if not ok_ev_norm:
                    if commit:
                        conn.rollback()
                    return False, ev_norm_reason

        # Validate EVERY supplemental evidence source independently (atomic rejection on any failure!)
        auto_unverified_notes: list[str] = (
            list(item.unverified_notes)
            if item.unverified_notes is not None
            else (list(preserved_unv_notes) if preserved_unv_notes is not None else [])
        )
        for ev in norm_evidence:
            if live_rules is not None and classify_page(ev.page, live_rules) not in DISTILL_ALLOWED_STATES:
                if commit:
                    conn.rollback()
                return False, f"evidence_revoked_by_rules:{ev.page}:{classify_page(ev.page, live_rules)}"
            ok_ev, ev_reason = _validate_source(
                conn,
                item.source_graph_id,
                ev.page,
                ev.fingerprint,
                ev.block_id,
                allow_incomplete_candidate=independent_primary_evidence,
                primary_only=primary_only,
            )
            if not ok_ev:
                if commit:
                    conn.rollback()
                return False, f"evidence_invalid:{ev.page}:{ev_reason}"
            if independent_primary_evidence:
                ecs = conn.execute(
                    "SELECT completeness FROM catalog_state WHERE graph_id = ? AND page = ?",
                    (item.source_graph_id, ev.page),
                ).fetchone()
                e_unres = conn.execute(
                    "SELECT COUNT(*) FROM unresolved_refs WHERE graph_id = ? AND src_page = ?",
                    (item.source_graph_id, ev.page),
                ).fetchone()[0]
                if ecs and ecs[0] != "complete":
                    auto_unverified_notes.append(f"evidence_page_expansion_completeness:{ev.page}:{ecs[0]}")
                if e_unres:
                    auto_unverified_notes.append(f"evidence_unresolved_refs_not_used:{ev.page}:{e_unres}")

        evidence_scope = item.evidence_scope or "full"
        if independent_primary_evidence:
            evidence_scope = "independent_primary_partial_page"
            cs_row = conn.execute(
                "SELECT completeness FROM catalog_state WHERE graph_id = ? AND page = ?",
                (item.source_graph_id, item.source_page),
            ).fetchone()
            unres_cnt = conn.execute(
                "SELECT COUNT(*) FROM unresolved_refs WHERE graph_id = ? AND src_page = ?",
                (item.source_graph_id, item.source_page),
            ).fetchone()[0]
            if cs_row and cs_row[0] != "complete":
                auto_unverified_notes.append(f"page_expansion_completeness:{cs_row[0]}")
            if unres_cnt:
                auto_unverified_notes.append(f"unresolved_refs_not_used:{unres_cnt}")
            auto_unverified_notes = list(dict.fromkeys(auto_unverified_notes))
        elif primary_only and (not item.evidence_scope or item.evidence_scope == "full"):
            evidence_scope = "primary_only"

        # Resolve authorized graph_dir read-only (for exact block-subtree dep verification)
        eff_graph_dir = graph_dir
        if eff_graph_dir is None:
            gfile = knowledge_dir.parent / "graphs.json"
            if gfile.is_file():
                try:
                    gdoc = json.loads(gfile.read_text(encoding="utf-8"))
                    for g_ent in (gdoc.get("graphs") or []):
                        if (
                            isinstance(g_ent, dict)
                            and g_ent.get("graph_id") == item.source_graph_id
                            and g_ent.get("binding_verified") is not False
                            and g_ent.get("path")
                        ):
                            gp = Path(str(g_ent["path"]))
                            if gp.is_dir():
                                eff_graph_dir = gp
                            break
                except (OSError, json.JSONDecodeError):
                    eff_graph_dir = None

        # Multi-source / indirect content-contributing dependency validation (BOTH embedded AND referenced!).
        def _safe_dep_label(name: str, sc: str) -> str:
            return "[restricted]" if sc in ("exclude", "catalog_only", "missing") else name

        extra_source_rows: list[tuple[str, str, str]] = []
        checked_dep_pages: dict[str, str] = {}
        dep_check_pages = ([] if is_dialogue_source(item.source_page) else [item.source_page]) + [ev.page for ev in norm_evidence if not is_dialogue_source(ev.page)]
        seen_dep_pairs: set[tuple[str, str]] = set()
        for src_p in dict.fromkeys(dep_check_pages):
            for dst_page, role in sorted(
                collect_forward_content_deps(
                    conn,
                    item.source_graph_id,
                    src_p,
                    graph_dir=eff_graph_dir,
                    effective_rules=live_rules,
                )
            ):
                if (dst_page, role) in seen_dep_pairs:
                    continue
                seen_dep_pairs.add((dst_page, role))
                checked_dep_pages.setdefault(dst_page, role)
                d_live_scope = classify_page(dst_page, live_rules) if live_rules is not None else None
                d_row = conn.execute(
                    "SELECT scope_state, status, fingerprint FROM catalog_state WHERE graph_id = ? AND page = ?",
                    (item.source_graph_id, dst_page),
                ).fetchone()
                if d_row is None:
                    if independent_primary_evidence:
                        auto_unverified_notes.append("unverified_dep_skipped:[restricted]")
                        continue
                    if commit:
                        conn.rollback()
                    if primary_only:
                        return False, "primary_only_blocked_by_restricted_dep:[restricted]"
                    return False, f"{role}_source_missing_or_excluded:[restricted]"
                d_scope, d_status, d_fp = d_row
                eff_scope_for_lbl = str(d_scope)
                if d_live_scope in ("exclude", "catalog_only"):
                    eff_scope_for_lbl = str(d_live_scope)
                if d_scope not in DISTILLABLE_SCOPES:
                    if commit:
                        conn.rollback()
                    lbl = _safe_dep_label(dst_page, eff_scope_for_lbl)
                    if primary_only:
                        return False, f"primary_only_blocked_by_restricted_dep:{lbl}:{eff_scope_for_lbl}"
                    return False, f"{role}_source_scope_not_distillable:{lbl}:{eff_scope_for_lbl}"
                if d_status in ("read_failed", "stale"):
                    lbl_st = _safe_dep_label(dst_page, eff_scope_for_lbl)
                    if independent_primary_evidence:
                        auto_unverified_notes.append(f"invalid_dep_not_used:{lbl_st}:{d_status}")
                        continue
                    if commit:
                        conn.rollback()
                    if primary_only:
                        return False, f"primary_only_blocked_by_invalid_dep:{lbl_st}:{d_status}"
                    return False, f"{role}_source_status_invalid:{lbl_st}:{d_status}"
                if not primary_only:
                    extra_source_rows.append((dst_page, d_fp or "", role))
        if independent_primary_evidence:
            auto_unverified_notes = list(dict.fromkeys(auto_unverified_notes))

        if live_rules is not None:
            if not _source_allowed_by_rules(item.source_page, live_rules):
                if commit:
                    conn.rollback()
                return False, f"source_revoked_by_rules:{classify_page(item.source_page, live_rules)}"
            for ev in norm_evidence:
                if not _source_allowed_by_rules(ev.page, live_rules):
                    if commit:
                        conn.rollback()
                    return False, f"evidence_revoked_by_rules:{ev.page}:{classify_page(ev.page, live_rules)}"
            # Enforce live rule revocation on ALL checked deps — including under `--primary-only`!
            for dst_page in checked_dep_pages:
                d_live_scope = classify_page(dst_page, live_rules)
                if d_live_scope not in DISTILL_ALLOWED_STATES:
                    if commit:
                        conn.rollback()
                    lbl_live = _safe_dep_label(dst_page, str(d_live_scope))
                    if primary_only:
                        return False, f"primary_only_blocked_by_restricted_dep:{lbl_live}:{d_live_scope}"
                    return False, f"dep_revoked_by_rules:{lbl_live}:{d_live_scope}"

        # Manual correction protection scoped to SAME (graph_id, topic, title, source_page)
        mc = conn.execute(
            """
            SELECT k.knowledge_id
            FROM knowledge_items k
            JOIN knowledge_sources s ON k.knowledge_id = s.knowledge_id AND s.role = 'primary'
            WHERE k.graph_id = ? AND k.topic = ? AND k.title = ?
              AND s.source_page = ? AND k.kind = 'manual_correction' AND k.status = 'active'
            """,
            (item.source_graph_id, item.topic, item.title, item.source_page),
        ).fetchone()
        if mc is not None and (not is_revision or mc[0] != revise_target_id):
            if commit:
                conn.rollback()
            return False, "protected_by_manual_correction"

        eff_conds = (
            list(item.conditions)
            if item.conditions is not None
            else (list(preserved_conditions) if preserved_conditions is not None else [])
        )
        eff_excs = (
            list(item.exceptions)
            if item.exceptions is not None
            else (list(preserved_exceptions) if preserved_exceptions is not None else [])
        )
        cond_json = json.dumps(eff_conds, ensure_ascii=False)
        exc_json = json.dumps(eff_excs, ensure_ascii=False)
        if item.kind == "candidate":
            effective_status = "candidate"
        elif item.kind == "ai_inference":
            if req_status == "candidate":
                effective_status = "candidate"
            elif user_approved and req_status == "active":
                effective_status = "active"
            else:
                # Default posture for ALL AI inferences (dialogue or non-dialogue) is candidate!
                effective_status = "candidate"
        else:
            effective_status = req_status if req_status else "active"

        # Revision promotion guard: candidate or unapproved AI inference cannot silently enter formal partition.
        if is_revision and existing is not None:
            ex_kind = str(existing[0])
            ex_status = str(existing[5])
            ex_is_candidate = (ex_status == "candidate" or ex_kind == "candidate")
            ex_is_unapproved_ai = (ex_kind == "ai_inference" and not _has_user_approval_marker(preserved_unv_notes))
            if ex_is_candidate or ex_is_unapproved_ai:
                if item.kind not in ("candidate", "ai_inference") and not user_approved:
                    if commit:
                        conn.rollback()
                    return False, "promotion_requires_explicit_user_approval"
                if effective_status == "active" and not user_approved:
                    if commit:
                        conn.rollback()
                    return False, "promotion_requires_explicit_user_approval"

        # Never allow callers to spoof `approval:user_approved` without `user_approved=True`,
        # and persist the marker ONLY when explicitly approved as active `ai_inference`.
        auto_unverified_notes = [n for n in auto_unverified_notes if n != USER_APPROVAL_NOTE_MARKER]
        if item.kind == "ai_inference" and effective_status == "active" and user_approved:
            auto_unverified_notes.append(USER_APPROVAL_NOTE_MARKER)

        # Never let a text-only revision silently clear a `changed`/`missing` preserved image status!
        if is_revision and image_evidence is None:
            preserved_imgs = list_item_image_evidence(conn, revise_target_id)
            if any(im["evidence_status"] != "active" for im in preserved_imgs):
                effective_status = "stale"

        desired_sig = _canonical_evidence_signature(
            [
                {"source_page": item.source_page, "source_block_id": item.source_block_id, "source_fingerprint": item.source_fingerprint, "role": "primary"},
                *[
                    {"source_page": ev.page, "source_block_id": ev.block_id, "source_fingerprint": ev.fingerprint, "role": ev.role}
                    for ev in norm_evidence
                ],
            ]
        )
        desired_img_sig = _canonical_image_signature(image_evidence or [])

        # Order-independent dedup path ONLY for new creations (revisions already verified above!)
        if not is_revision:
            dup_rows = conn.execute(
                """
                SELECT k.knowledge_id
                FROM knowledge_items k
                JOIN knowledge_sources s ON k.knowledge_id = s.knowledge_id AND s.role = 'primary'
                WHERE k.graph_id = ? AND k.topic = ? AND k.title = ? AND k.content = ?
                  AND k.kind = ? AND k.status = ? AND k.conditions_json = ? AND k.exceptions_json = ?
                  AND s.source_page = ? AND s.source_fingerprint = ?
                """,
                (
                    item.source_graph_id, item.topic, item.title, item.content,
                    item.kind, effective_status, cond_json, exc_json,
                    item.source_page, item.source_fingerprint,
                ),
            ).fetchall()
            for (dup_kid,) in dup_rows:
                dup_sig = _canonical_evidence_signature(_item_sources(conn, dup_kid))
                dup_img_sig = _canonical_image_signature(list_item_image_evidence(conn, dup_kid))
                if dup_sig == desired_sig and dup_img_sig == desired_img_sig:
                    if commit:
                        conn.rollback()
                    return True, dup_kid
            if dup_rows:
                if commit:
                    conn.rollback()
                return False, f"evidence_conflict_use_revise_id:{dup_rows[0][0]}"
            wd_row = conn.execute(
                """
                SELECT k.knowledge_id
                FROM knowledge_items k
                JOIN knowledge_sources s ON k.knowledge_id = s.knowledge_id AND s.role = 'primary'
                WHERE k.graph_id = ? AND k.topic = ? AND k.title = ? AND k.content = ?
                  AND s.source_page = ? AND k.status = 'withdrawn'
                LIMIT 1
                """,
                (item.source_graph_id, item.topic, item.title, item.content, item.source_page),
            ).fetchone()
            if wd_row is not None:
                if commit:
                    conn.rollback()
                return False, f"previously_withdrawn_do_not_auto_recreate:{wd_row[0]}"

        kid = revise_target_id if is_revision else str(uuid.uuid4())
        now_ts = _now_iso()
        agent_tag = (agent or "unknown").strip() or "unknown"
        created_at = existing[1] if existing is not None else now_ts
        created_by = existing[2] if existing is not None else agent_tag
        revision = (int(existing[3]) + 1) if existing is not None else 1

        unv_json = json.dumps(auto_unverified_notes, ensure_ascii=False)
        conn.execute(
            """
            INSERT OR REPLACE INTO knowledge_items
                (knowledge_id, graph_id, topic, title, content, kind, status, conditions_json, exceptions_json,
                 created_at, created_by, updated_by, updated_at, revision, supersedes_id,
                 evidence_scope, unverified_notes_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                kid,
                item.source_graph_id,
                item.topic,
                item.title,
                item.content,
                item.kind,
                effective_status,
                cond_json,
                exc_json,
                created_at,
                created_by,
                agent_tag,
                now_ts,
                revision,
                item.supersedes_id or "",
                evidence_scope,
                unv_json,
            ),
        )
        # Replace sources atomically on revision so stale/removed evidence never lingers
        if existing is not None:
            conn.execute("DELETE FROM knowledge_sources WHERE knowledge_id = ? AND graph_id = ?", (kid, item.source_graph_id))
        explicit_keys: set[tuple[str, str]] = {(item.source_page, item.source_block_id or "")}
        conn.execute(
            """
            INSERT OR REPLACE INTO knowledge_sources
                (knowledge_id, graph_id, source_page, source_block_id, source_fingerprint, role)
            VALUES (?, ?, ?, ?, ?, 'primary')
            """,
            (kid, item.source_graph_id, item.source_page, item.source_block_id, item.source_fingerprint),
        )
        for ev in norm_evidence:
            explicit_keys.add((ev.page, ev.block_id or ""))
            conn.execute(
                """
                INSERT OR REPLACE INTO knowledge_sources
                    (knowledge_id, graph_id, source_page, source_block_id, source_fingerprint, role)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (kid, item.source_graph_id, ev.page, ev.block_id, ev.fingerprint, ev.role),
            )
        for dst_page, d_fp, role in extra_source_rows:
            # Never overwrite an explicit evidence role on the same (page, "") under v8 PK!
            if (dst_page, "") in explicit_keys:
                continue
            conn.execute(
                """
                INSERT OR IGNORE INTO knowledge_sources
                    (knowledge_id, graph_id, source_page, source_block_id, source_fingerprint, role)
                VALUES (?, ?, ?, '', ?, ?)
                """,
                (kid, item.source_graph_id, dst_page, d_fp, role),
            )
        # Image evidence semantics: None preserves existing rows on revision; [] clears explicitly.
        if image_evidence is not None:
            conn.execute("DELETE FROM image_evidence WHERE knowledge_id = ? AND graph_id = ?", (kid, item.source_graph_id))
            for im in image_evidence:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO image_evidence
                        (knowledge_id, graph_id, source_page, source_block_id, relative_path,
                         size_bytes, mtime_ns, content_hash, verified_at, evidence_status)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        kid,
                        item.source_graph_id,
                        im.source_page,
                        im.source_block_id,
                        im.relative_path,
                        im.size_bytes,
                        im.mtime_ns,
                        im.content_hash,
                        im.verified_at or now_ts,
                        im.evidence_status or "active",
                    ),
                )
        if is_revision:
            mark_cues_stale_if_fact_changed(
                conn,
                item.source_graph_id,
                kid,
                compute_fact_hash(item.title, item.content, cond_json, exc_json),
            )
        sync_fts_for_id(conn, kid, commit=False)
        if commit:
            conn.commit()
    except Exception:
        if commit and conn.in_transaction:
            conn.rollback()
        raise
    topics_to_render = {item.topic}
    if old_topic and old_topic != item.topic:
        topics_to_render.add(old_topic)
    for tp in sorted(topics_to_render):
        render_l2_markdown(conn, knowledge_dir, item.source_graph_id, tp)
    return True, kid


def record_manual_correction(
    conn: sqlite3.Connection,
    knowledge_dir: Path,
    graph_id: str,
    topic: str,
    title: str,
    content: str,
    source_page: str,
    source_fingerprint: str = "",
    supersedes_id: str | None = None,
    revise_id: str | None = None,
    conditional: bool = False,
    conditions: list[str] | None = None,
    exceptions: list[str] | None = None,
    commit: bool = True,
    agent: str = "unknown",
    effective_rules: ScopeRules | None = None,
    evidence: list[EvidenceSource] | None = None,
    expected_rev: int | None = None,
    image_evidence: list[ImageEvidence] | None = None,
) -> str:
    """Explicit user-confirmed entry point for manual corrections (strictly identity-scoped).

    NEVER reuses an existing `knowledge_id` solely by `(topic, title)`!
    A correction bound to page `B` cannot hijack or isolate a correction bound to page `A`.
    On explicit revision (`revise_id`), applies the same P3.3.2 protections as `ingest_l2_item`:
    mandatory `expected_rev`, transactional check, full-ID requirement, never resurrects `isolated`,
    and preserves omitted `evidence`/`conditions`/`exceptions`/`supersedes_id`/`source_fingerprint`.
    """
    is_revision = bool((revise_id or "").strip())
    revise_target_id = (revise_id or "").strip()
    evidence_explicitly_provided = evidence is not None

    ok_ev_norm, norm_evidence, ev_err = normalize_evidence_list(
        graph_id, source_page, "", source_fingerprint, evidence if evidence_explicitly_provided else []
    )
    if not ok_ev_norm:
        raise ValueError(ev_err)

    if commit and not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")

    try:
        live_rules = _resolve_effective_rules_for_render(knowledge_dir, graph_id, effective_rules)

        def _page_is_restricted(pg: str) -> bool:
            if is_dialogue_source(pg):
                return live_rules is not None and classify_page(pg, live_rules) == "exclude"
            s_row = conn.execute(
                "SELECT scope_state FROM catalog_state WHERE graph_id = ? AND page = ?",
                (graph_id, pg),
            ).fetchone()
            r_restricted = (
                live_rules is not None and classify_page(pg, live_rules) not in DISTILL_ALLOWED_STATES
            )
            return (s_row is None) or (s_row[0] not in DISTILLABLE_SCOPES) or r_restricted

        prev = None
        old_topic: str | None = None
        eff_source_fp = source_fingerprint
        eff_supersedes_id = supersedes_id or ""
        eff_conds = list(conditions) if conditions is not None else []
        eff_excs = list(exceptions) if exceptions is not None else []
        eff_ev_scope = "full"
        eff_unv_json = "[]"

        if is_revision:
            prev = conn.execute(
                """
                SELECT created_at, created_by, revision, graph_id, kind, status,
                       conditions_json, exceptions_json, supersedes_id,
                       evidence_scope, unverified_notes_json, topic
                FROM knowledge_items
                WHERE knowledge_id = ?
                """,
                (revise_target_id,),
            ).fetchone()
            if prev is None:
                if commit:
                    conn.rollback()
                raise ValueError(_check_missing_revise_id(conn, graph_id, revise_target_id, live_rules))
            old_topic = str(prev[11])
            if prev[3] != graph_id:
                if commit:
                    conn.rollback()
                raise ValueError("cross_graph_revision_forbidden")
            if prev[4] != "manual_correction":
                if commit:
                    conn.rollback()
                raise ValueError("revise_target_is_not_manual_correction")
            if prev[5] == "isolated":
                if commit:
                    conn.rollback()
                raise ValueError("revise_target_isolated")
            if prev[5] == "withdrawn":
                if commit:
                    conn.rollback()
                raise ValueError("revise_target_withdrawn")
            if expected_rev is None:
                if commit:
                    conn.rollback()
                raise ValueError("expected_rev_required_for_revision")
            if int(prev[2]) != int(expected_rev):
                if commit:
                    conn.rollback()
                raise ValueError(f"revision_conflict:expected={expected_rev}:actual={prev[2]}")

            old_srcs = _item_sources(conn, revise_target_id)
            old_primary = next((s for s in old_srcs if s["role"] == "primary"), None)
            old_supp = [s for s in old_srcs if s["role"] in EVIDENCE_ROLES]

            if not eff_source_fp and old_primary is not None and old_primary["source_page"] == source_page:
                eff_source_fp = old_primary["source_fingerprint"]
            if supersedes_id is None:
                eff_supersedes_id = prev[8] or ""
            if conditions is None:
                eff_conds = json.loads(prev[6] or "[]")
            if exceptions is None:
                eff_excs = json.loads(prev[7] or "[]")
            eff_ev_scope = prev[9] or "full"
            eff_unv_json = prev[10] or "[]"

            if not evidence_explicitly_provided:
                if old_supp and old_primary is not None and old_primary["source_page"] != source_page:
                    if commit:
                        conn.rollback()
                    raise ValueError("primary_changed_explicit_evidence_required")
                preserved_ev = [
                    EvidenceSource(
                        page=s["source_page"],
                        fingerprint=s["source_fingerprint"],
                        block_id=s["source_block_id"],
                        role=s["role"],
                        graph_id=graph_id,
                    )
                    for s in old_supp
                ]
                ok_ev_norm, norm_evidence, ev_err = normalize_evidence_list(
                    graph_id, source_page, "", eff_source_fp, preserved_ev
                )
                if not ok_ev_norm:
                    if commit:
                        conn.rollback()
                    raise ValueError(ev_err)
                # Re-validate permissions/validity on preserved evidence; refuse silently keeping revoked links
                if _page_is_restricted(source_page):
                    if commit:
                        conn.rollback()
                    raise ValueError(f"source_revoked_by_rules:{source_page}")
                for ev in norm_evidence:
                    if _page_is_restricted(ev.page):
                        if commit:
                            conn.rollback()
                        raise ValueError(f"evidence_revoked_by_rules:{ev.page}")
            else:
                if _page_is_restricted(source_page):
                    if commit:
                        conn.rollback()
                    raise ValueError(f"source_revoked_by_rules:{source_page}")
                for ev in norm_evidence:
                    if _page_is_restricted(ev.page):
                        if commit:
                            conn.rollback()
                        raise ValueError(f"evidence_revoked_by_rules:{ev.page}")
            corr_status = "active"
        else:
            is_restricted = _page_is_restricted(source_page) or any(_page_is_restricted(ev.page) for ev in norm_evidence)
            corr_status = "isolated" if is_restricted else "active"

        # Only sweep matching non-correction items on new unconditional creations (or explicit supersedes_id)
        # so editing wording of an existing correction never silently alters unrelated items!
        # CRITICAL: Never transition `isolated` items into `superseded` (would re-expose body in Markdown!).
        sup_topics: set[str] = set()
        if corr_status == "active" and not conditional and (not is_revision or supersedes_id):
            if supersedes_id:
                s_row = conn.execute(
                    "SELECT topic FROM knowledge_items WHERE graph_id = ? AND knowledge_id = ? AND kind != 'manual_correction' AND status IN ('active', 'candidate')",
                    (graph_id, supersedes_id),
                ).fetchone()
                if s_row is not None:
                    sup_topics.add(str(s_row[0]))
                    conn.execute(
                        "UPDATE knowledge_items SET status = 'superseded' WHERE graph_id = ? AND knowledge_id = ? AND kind != 'manual_correction' AND status IN ('active', 'candidate')",
                        (graph_id, supersedes_id),
                    )
            elif not is_revision:
                # Only supersede matching non-correction items from the SAME source_page
                conn.execute(
                    """
                    UPDATE knowledge_items SET status = 'superseded'
                    WHERE knowledge_id IN (
                        SELECT k.knowledge_id FROM knowledge_items k
                        JOIN knowledge_sources s ON k.knowledge_id = s.knowledge_id AND s.role = 'primary'
                        WHERE k.graph_id = ? AND k.topic = ? AND k.title = ?
                          AND s.source_page = ? AND k.kind != 'manual_correction' AND k.status = 'active'
                    )
                    """,
                    (graph_id, topic, title, source_page),
                )

        kid = revise_target_id if is_revision else str(uuid.uuid4())
        now_ts = _now_iso()
        agent_tag = (agent or "unknown").strip() or "unknown"
        created_at = prev[0] if prev is not None else now_ts
        created_by = prev[1] if prev is not None else agent_tag
        revision = (int(prev[2]) + 1) if prev is not None else 1

        conn.execute(
            """
            INSERT OR REPLACE INTO knowledge_items
                (knowledge_id, graph_id, topic, title, content, kind, status, conditions_json, exceptions_json,
                 created_at, created_by, updated_by, updated_at, revision, supersedes_id,
                 evidence_scope, unverified_notes_json)
            VALUES (?, ?, ?, ?, ?, 'manual_correction', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                kid,
                graph_id,
                topic,
                title,
                content,
                corr_status,
                json.dumps(eff_conds, ensure_ascii=False),
                json.dumps(eff_excs, ensure_ascii=False),
                created_at,
                created_by,
                agent_tag,
                now_ts,
                revision,
                eff_supersedes_id,
                eff_ev_scope,
                eff_unv_json,
            ),
        )
        if prev is not None:
            conn.execute("DELETE FROM knowledge_sources WHERE knowledge_id = ? AND graph_id = ?", (kid, graph_id))
        conn.execute(
            """
            INSERT OR REPLACE INTO knowledge_sources
                (knowledge_id, graph_id, source_page, source_block_id, source_fingerprint, role)
            VALUES (?, ?, ?, '', ?, 'primary')
            """,
            (kid, graph_id, source_page, eff_source_fp),
        )
        for ev in norm_evidence:
            conn.execute(
                """
                INSERT OR REPLACE INTO knowledge_sources
                    (knowledge_id, graph_id, source_page, source_block_id, source_fingerprint, role)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (kid, graph_id, ev.page, ev.block_id, ev.fingerprint, ev.role),
            )
        if image_evidence is not None:
            conn.execute("DELETE FROM image_evidence WHERE knowledge_id = ? AND graph_id = ?", (kid, graph_id))
            for im in image_evidence:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO image_evidence
                        (knowledge_id, graph_id, source_page, source_block_id, relative_path,
                         size_bytes, mtime_ns, content_hash, verified_at, evidence_status)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        kid,
                        graph_id,
                        im.source_page,
                        im.source_block_id,
                        im.relative_path,
                        im.size_bytes,
                        im.mtime_ns,
                        im.content_hash,
                        im.verified_at or now_ts,
                        im.evidence_status or "active",
                    ),
                )
        if is_revision:
            mark_cues_stale_if_fact_changed(
                conn,
                graph_id,
                kid,
                compute_fact_hash(
                    title,
                    content,
                    json.dumps(eff_conds, ensure_ascii=False),
                    json.dumps(eff_excs, ensure_ascii=False),
                ),
            )
        sync_fts_for_id(conn, kid, commit=False)
        if commit:
            conn.commit()
    except Exception:
        if commit and conn.in_transaction:
            conn.rollback()
        raise
    topics_to_render = {topic, *sup_topics}
    if old_topic and old_topic != topic:
        topics_to_render.add(old_topic)
    for tp in sorted(topics_to_render):
        render_l2_markdown(conn, knowledge_dir, graph_id, tp)
    return kid


def retract_knowledge_item(
    conn: sqlite3.Connection,
    knowledge_dir: Path,
    graph_id: str,
    item_id: str,
    expected_rev: int | None,
    *,
    reason: str = "",
    agent: str = "unknown",
    effective_rules: ScopeRules | None = None,
    commit: bool = True,
) -> tuple[bool, dict[str, object]]:
    """Non-destructively withdraw an active/candidate/correction memory from recall & active views.

    Requires full knowledge_id and matching expected_rev. Keeps the SQLite row as status='withdrawn'
    for auditability while removing it from active recall and derived topic Markdown.
    """
    tid = (item_id or "").strip()
    if not tid:
        return False, {"error": "retract_id_required"}
    if commit and not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    try:
        live_rules = _resolve_effective_rules_for_render(knowledge_dir, graph_id, effective_rules)
        row = conn.execute(
            """
            SELECT graph_id, topic, status, revision, unverified_notes_json
            FROM knowledge_items
            WHERE knowledge_id = ?
            """,
            (tid,),
        ).fetchone()
        if row is None:
            err = _check_missing_revise_id(conn, graph_id, tid, live_rules)
            if commit:
                conn.rollback()
            return False, {"error": err}
        if row[0] != graph_id:
            if commit:
                conn.rollback()
            return False, {"error": "cross_graph_retract_forbidden"}
        cur_status = str(row[2])
        if cur_status == "isolated":
            if commit:
                conn.rollback()
            return False, {"error": "retract_target_isolated"}
        if cur_status == "withdrawn":
            if commit:
                conn.rollback()
            return False, {"error": "already_withdrawn"}
        if expected_rev is None:
            if commit:
                conn.rollback()
            return False, {"error": "expected_rev_required_for_retract"}
        cur_rev = int(row[3])
        if cur_rev != int(expected_rev):
            if commit:
                conn.rollback()
            return False, {"error": f"revision_conflict:expected={expected_rev}:actual={cur_rev}"}
        notes = json.loads(row[4] or "[]")
        if reason.strip():
            notes.append(f"withdrawn_reason:{reason.strip()}")
        notes = list(dict.fromkeys(notes))
        now_ts = _now_iso()
        new_rev = cur_rev + 1
        agent_tag = (agent or "unknown").strip() or "unknown"
        conn.execute(
            """
            UPDATE knowledge_items
            SET status = 'withdrawn', revision = ?, updated_by = ?, updated_at = ?, unverified_notes_json = ?
            WHERE knowledge_id = ? AND graph_id = ?
            """,
            (new_rev, agent_tag, now_ts, json.dumps(notes, ensure_ascii=False), tid, graph_id),
        )
        sync_fts_for_id(conn, tid, commit=False)
        if commit:
            conn.commit()
    except Exception:
        if commit and conn.in_transaction:
            conn.rollback()
        raise
    render_l2_markdown(conn, knowledge_dir, graph_id, str(row[1]), effective_rules=live_rules)
    return True, {"knowledge_id": tid, "status": "withdrawn", "revision": new_rev}


_PRIMARY_ONLY_EVIDENCE_SCOPES = frozenset({"independent_primary_partial_page", "primary_only"})


def _is_primary_only_scope(evidence_scope: str | None) -> bool:
    return (evidence_scope or "").strip() in _PRIMARY_ONLY_EVIDENCE_SCOPES


def _source_row_fresh_for_item(
    ev_scope: str | None,
    kind: str,
    src_role: str,
    saved_sfp: str,
    c_scope: str,
    c_status: str,
    c_pfp: str | None,
) -> bool:
    """Single shared freshness check across visibility, recall, catalog, and short-ID helpers.

    - Never relaxes `exclude`, `catalog_only`, `reference`, or `read_failed` boundaries.
    - Preserves `manual_correction` visibility on still-authorized stale/read_failed sources.
    - Allows a `primary_only` / `independent_primary_partial_page` item to stay visible when its
      page's *expanded* `catalog_state.status` is `stale` (e.g. an upstream referenced page changed),
      ONLY if its explicit primary/supplemental `source_fingerprint` is non-empty and matches the
      page's verified non-empty `primary_fingerprint`.
    - Never guesses for legacy `'full'` items or when fingerprints are NULL/empty.
    """
    if c_scope not in DISTILLABLE_SCOPES:
        return False
    if kind == "manual_correction":
        return True
    if c_status in ("read_failed", "restricted", "catalog_only"):
        return False
    if c_status == "stale":
        return (
            _is_primary_only_scope(ev_scope)
            and src_role in ("primary", *EVIDENCE_ROLES)
            and bool(saved_sfp)
            and bool(c_pfp)
            and saved_sfp == c_pfp
        )
    return True


def invalidate_knowledge_for_pages(
    conn: sqlite3.Connection,
    knowledge_dir: Path,
    graph_id: str,
    pages: set[str],
    restricted: bool = False,
    commit: bool = True,
    *,
    primary_changed_pages: set[str] | None = None,
    expanded_changed_pages: set[str] | None = None,
) -> int:
    if not pages:
        return 0
    ph = ",".join("?" for _ in pages)
    rows = conn.execute(
        f"""
        SELECT DISTINCT k.knowledge_id, k.topic, k.kind, k.status, k.evidence_scope
        FROM knowledge_items k
        JOIN knowledge_sources s ON k.knowledge_id = s.knowledge_id
        WHERE s.graph_id = ? AND s.source_page IN ({ph})
        """,
        (graph_id, *sorted(pages)),
    ).fetchall()

    selective = (not restricted) and (
        primary_changed_pages is not None or expanded_changed_pages is not None
    )
    p_chg = primary_changed_pages or set()
    e_chg = expanded_changed_pages or set()

    affected_topics: set[str] = set()
    changed = 0
    for kid, topic, kind, status, ev_scope in rows:
        if kind == "manual_correction":
            if restricted:
                cur = conn.execute(
                    "UPDATE knowledge_items SET status = 'isolated' WHERE knowledge_id = ? AND status NOT IN ('isolated', 'withdrawn')",
                    (kid,),
                )
                if cur.rowcount:
                    sync_fts_for_id(conn, kid, commit=False)
                    affected_topics.add(topic)
                    changed += 1
        elif restricted:
            cur = conn.execute(
                "UPDATE knowledge_items SET status = 'isolated' WHERE knowledge_id = ? AND status NOT IN ('isolated', 'withdrawn')",
                (kid,),
            )
            if cur.rowcount:
                sync_fts_for_id(conn, kid, commit=False)
                affected_topics.add(topic)
                changed += 1
        else:
            # Never weaken `isolated`, `withdrawn`, OR `superseded` items to `stale`!
            if status in ("isolated", "withdrawn", "superseded"):
                continue
            if selective:
                src_rows = conn.execute(
                    "SELECT source_page, source_fingerprint, role FROM knowledge_sources WHERE knowledge_id = ? AND graph_id = ?",
                    (kid, graph_id),
                ).fetchall()
                should_stale = False
                is_po = _is_primary_only_scope(ev_scope)
                for sp, sfp, srole in src_rows:
                    if is_dialogue_source(sp):
                        continue
                    c_row = conn.execute(
                        "SELECT fingerprint, primary_fingerprint, status FROM catalog_state WHERE graph_id = ? AND page = ?",
                        (graph_id, sp),
                    ).fetchone()
                    c_fp = str(c_row[0]) if (c_row and c_row[0]) else ""
                    c_pfp = str(c_row[1]) if (c_row and c_row[1]) else ""
                    c_st = str(c_row[2]) if (c_row and c_row[2]) else ""
                    if c_row is None or c_st == "read_failed":
                        should_stale = True
                        break
                    if is_po:
                        if sp in p_chg:
                            should_stale = True
                            break
                        # Fail closed when primary evidence hash is missing or mismatched.
                        if not sfp or not c_pfp or sfp != c_pfp:
                            should_stale = True
                            break
                        # For primary_only items, an expanded-only change (sp only in e_chg)
                        # with matching primary_fingerprint MUST NOT invalidate the item!
                    else:
                        if sp in p_chg:
                            should_stale = True
                            break
                        if sp in e_chg:
                            if not c_fp or not sfp or sfp != c_fp:
                                should_stale = True
                                break
                if not should_stale:
                    continue
            cur = conn.execute(
                "UPDATE knowledge_items SET status = 'stale' WHERE knowledge_id = ? AND status NOT IN ('isolated', 'withdrawn', 'superseded')",
                (kid,),
            )
            if cur.rowcount:
                sync_fts_for_id(conn, kid, commit=False)
                affected_topics.add(topic)
                changed += 1

    if commit:
        conn.commit()
    for topic in affected_topics:
        render_l2_markdown(conn, knowledge_dir, graph_id, topic)
    return changed


def _infer_conn_data_root(conn: sqlite3.Connection) -> Path | None:
    """Best-effort data_root inferred solely from the connection's own file path (NEVER global/formal env)."""
    try:
        rows = conn.execute("PRAGMA database_list").fetchall()
    except sqlite3.Error:
        return None
    for row in rows:
        if len(row) >= 3 and row[1] == "main" and row[2]:
            try:
                p = Path(str(row[2])).resolve()
            except OSError:
                return None
            return p.parent
    return None


def _resolve_live_rules_for_visibility(
    conn: sqlite3.Connection,
    graph_id: str,
    knowledge_dir: Path | None,
    explicit_rules: ScopeRules | None,
) -> tuple[ScopeRules | None, str]:
    """Resolve effective rules without ever falling back to global/default DBs or stale permissions.

    - If `knowledge_dir` is provided, `knowledge_dir.parent` is the authoritative `data_root`.
    - Otherwise, infer `data_root` strictly from the connection's own SQLite file path (`PRAGMA database_list`).
    - If a persisted `rules/<graph_id>.json` exists and is unreadable/corrupt, fail closed (`rules_unreadable`).
    - If persisted rules exist, always merge them with any caller-supplied `effective_rules` (most-restrictive-wins).
    - If neither persisted rules nor caller-supplied `effective_rules` exist (e.g. `:memory:` without rules),
      fail closed (`permission_context_required`).
    """
    data_root = knowledge_dir.parent if knowledge_dir is not None else _infer_conn_data_root(conn)
    persisted: ScopeRules | None = None
    if data_root is not None:
        persisted, p_status = load_persisted_rules_checked(data_root, graph_id)
        if p_status == "rules_unreadable":
            return None, "rules_unreadable"
    if persisted is not None and explicit_rules is not None:
        return merge_rules(persisted, explicit_rules), "ok"
    if persisted is not None:
        return persisted, "ok"
    if explicit_rules is not None:
        return explicit_rules, "ok"
    return None, "permission_context_required"


def check_knowledge_visibility(
    conn: sqlite3.Connection,
    graph_id: str,
    knowledge_id: str,
    *,
    knowledge_dir: Path | None = None,
    effective_rules: ScopeRules | None = None,
    require_fresh_sources: bool = True,
    allow_superseded: bool = False,
    allow_stale_status: bool = False,
) -> tuple[bool, str, dict[str, object] | None]:
    """Single authoritative visibility & state gate reused by cues and knowledge interfaces.

    Returns `(allowed, neutral_reason, row_meta)`:
    - Always loads and merges persisted per-graph rules from `knowledge_dir.parent` (or the
      connection's own DB directory via `PRAGMA database_list`) — no `scan` needed!
    - Fails closed with `"rules_unreadable"` on corrupt persisted rules, and
      `"permission_context_required"` when neither persisted rules nor explicit `effective_rules`
      are available (e.g. `:memory:` or detached DB without explicit contract).
    - Always blocks `withdrawn`, `isolated`, cross-graph, and any revoked primary/supplemental/
      dependency/image source — returning neutral `"knowledge_not_accessible"` (no metadata leak).
    - Keeps `manual_correction` special protection: `exclude`/`withdrawn`/`isolated` block it,
      while `stale`/`read_failed` sources still allow visibility.
    """
    eff_rules, r_err = _resolve_live_rules_for_visibility(conn, graph_id, knowledge_dir, effective_rules)
    if eff_rules is None:
        return False, r_err, None
    row = conn.execute(
        """
        SELECT graph_id, kind, status, title, content, conditions_json, exceptions_json, evidence_scope
        FROM knowledge_items
        WHERE knowledge_id = ?
        """,
        (knowledge_id,),
    ).fetchone()
    if row is None or str(row[0]) != graph_id:
        return False, "knowledge_not_accessible", None
    kind = str(row[1])
    status = str(row[2])
    ev_scope = str(row[7] or "full")
    if status in ("withdrawn", "isolated"):
        return False, "knowledge_not_accessible", None
    if status == "superseded" and not allow_superseded:
        return False, "knowledge_superseded", None
    if status == "stale" and not allow_stale_status:
        return False, "knowledge_source_stale", None

    sources = _item_sources(conn, knowledge_id)
    if not sources:
        return False, "knowledge_not_accessible", None
    for s in sources:
        sp = s["source_page"]
        if is_dialogue_source(sp):
            if eff_rules is not None and classify_page(sp, eff_rules) == "exclude":
                return False, "knowledge_not_accessible", None
            continue
        if eff_rules is not None and classify_page(sp, eff_rules) not in DISTILLABLE_SCOPES:
            return False, "knowledge_not_accessible", None
        c_row = conn.execute(
            "SELECT scope_state, status, primary_fingerprint FROM catalog_state WHERE graph_id = ? AND page = ?",
            (graph_id, sp),
        ).fetchone()
        if c_row is None or str(c_row[0]) not in DISTILLABLE_SCOPES:
            return False, "knowledge_not_accessible", None
        if require_fresh_sources and not _source_row_fresh_for_item(
            ev_scope, kind, s["role"], s["source_fingerprint"],
            str(c_row[0]), str(c_row[1]), str(c_row[2] or ""),
        ):
            return False, "knowledge_source_unverified", None

    img_ev = list_item_image_evidence(conn, knowledge_id)
    for im in img_ev:
        imp = str(im["source_page"])
        if eff_rules is not None and classify_page(imp, eff_rules) not in DISTILL_ALLOWED_STATES:
            return False, "knowledge_not_accessible", None
        if require_fresh_sources and kind != "manual_correction" and str(im["evidence_status"]) in ("changed", "missing"):
            return False, "knowledge_image_unverified", None

    return True, "ok", {
        "kind": kind,
        "status": status,
        "title": str(row[3]),
        "content": str(row[4]),
        "conditions_json": str(row[5]),
        "exceptions_json": str(row[6]),
    }


def _resolve_authorized_short_ids_for_subset(
    conn: sqlite3.Connection,
    graph_id: str,
    statuses: list[str],
    subset_kids: list[str],
    *,
    effective_rules: ScopeRules | None = None,
) -> dict[str, str]:
    """Compute globally unique short IDs across AUTHORIZED rows matching `statuses` only.

    Guarantees:
    - Every item in `subset_kids` gets an unambiguous prefix across all allowed peers
      (including other topics and items outside the current Top-K pool).
    - Excluded, withdrawn, isolated, stale, or read_failed peers NEVER lengthen visible IDs
      (zero unauthorized side-channel).
    """
    if not subset_kids:
        return {}
    peer_set: set[str] = set(subset_kids)
    extra_cand_ids: set[str] = set()
    statuses_set = set(statuses)
    for kid in subset_kids:
        p8 = kid[:8].lower()
        hi8 = _prefix_range_upper(p8)
        if hi8 is not None:
            for (pk, pgid, pst) in conn.execute(
                "SELECT knowledge_id, graph_id, status FROM knowledge_items WHERE knowledge_id >= ? AND knowledge_id < ?",
                (p8, hi8),
            ).fetchall():
                if pgid == graph_id and pst in statuses_set and pk not in peer_set:
                    extra_cand_ids.add(str(pk))
    if extra_cand_ids:
        extra_srcs = _batch_fetch_sources(conn, graph_id, extra_cand_ids)
        extra_imgs = _batch_fetch_images(conn, graph_id, extra_cand_ids)
        extra_pages = {
            s["source_page"] for sl in extra_srcs.values() for s in sl if not is_dialogue_source(s["source_page"])
        }
        for il in extra_imgs.values():
            for im in il:
                extra_pages.add(str(im["source_page"]))
        cat_map: dict[str, tuple[str, str, str]] = {}
        pl = sorted(extra_pages)
        for i in range(0, len(pl), 500):
            ch = pl[i : i + 500]
            ph = ",".join("?" for _ in ch)
            for pg, sc_st, st_v, pfp_v in conn.execute(
                f"SELECT page, scope_state, status, primary_fingerprint FROM catalog_state WHERE graph_id = ? AND page IN ({ph})",
                (graph_id, *ch),
            ).fetchall():
                cat_map[str(pg)] = (str(sc_st), str(st_v), str(pfp_v or ""))
        rules_cache: dict[str, str] = {}

        def _cls(pg: str) -> str:
            val = rules_cache.get(pg)
            if val is None:
                val = classify_page(pg, effective_rules)  # type: ignore[arg-type]
                rules_cache[pg] = val
            return val

        extra_list = sorted(extra_cand_ids)
        for i in range(0, len(extra_list), 500):
            ch = extra_list[i : i + 500]
            ph = ",".join("?" for _ in ch)
            for pk, knd, ev_sc in conn.execute(
                f"SELECT knowledge_id, kind, evidence_scope FROM knowledge_items WHERE knowledge_id IN ({ph})",
                tuple(ch),
            ).fetchall():
                es = extra_srcs.get(pk)
                if not es:
                    continue
                ok_p = True
                for s in es:
                    sp = s["source_page"]
                    if is_dialogue_source(sp):
                        if effective_rules is not None and _cls(sp) == "exclude":
                            ok_p = False
                            break
                        continue
                    if effective_rules is not None and _cls(sp) not in DISTILLABLE_SCOPES:
                        ok_p = False
                        break
                    ci = cat_map.get(sp)
                    if ci is None or not _source_row_fresh_for_item(
                        str(ev_sc or "full"), str(knd), s["role"], s["source_fingerprint"],
                        ci[0], ci[1], ci[2],
                    ):
                        ok_p = False
                        break
                if ok_p:
                    for im in (extra_imgs.get(pk) or []):
                        imp = str(im["source_page"])
                        if (effective_rules is not None and _cls(imp) not in DISTILL_ALLOWED_STATES) or (knd != "manual_correction" and im["evidence_status"] in ("changed", "missing")):
                            ok_p = False
                            break
                if ok_p:
                    peer_set.add(str(pk))
    return _compute_short_ids_for_subset(subset_kids, sorted(peer_set), min_len=8)


def _collect_allowed_knowledge(
    conn: sqlite3.Connection,
    graph_id: str,
    *,
    topic: str | None = None,
    query: str | None = None,
    queries: list[str] | None = None,
    effective_rules: ScopeRules | None = None,
    include_candidates: bool = False,
    candidates_only: bool = False,
    layers: list[str] | None = None,
    prefer_layer: str | None = None,
    exclude_ids: list[str] | None = None,
    target_ids: list[str] | None = None,
    aliases: dict[str, object] | None = None,
    desired_pool: int | None = None,
    explain: bool = False,
    _statuses_override: list[str] | None = None,
    _partition_mode: str = "",
    _skip_short_ids: bool = False,
) -> tuple[list[tuple[tuple[float, int, int, str, str], dict[str, object]]], dict[str, object], dict[str, str], str | None]:
    """Shared auth/rules/scoring/filtering pipeline for both full and compact recall.

    Four clean retrieval paths (zero fixed Top-200 auth cutoff):
    1. `--id`: pure PK / prefix-range lookup.
    2. Keyword + FTS5 available: multi-stage BM25-ranked streaming chunks (AND -> OR -> loose fallback)
       plus indexed `manual_correction` FTS-joined pre-pass so user corrections are never starved.
    3. Zero-keyword browse: chunked scan by indexed kind-priority buckets (`manual_correction` first).
    4. Fallback: full batch scan when FTS5 is unavailable, read-only dirty, or query yields no FTS tokens.

    All counts and hints in `stats` are computed STRICTLY after permission & status checks,
    so restricted/excluded/isolated items can never leak via match counts or omission hints.
    """
    statuses = (
        list(_statuses_override)
        if _statuses_override is not None
        else (["candidate"] if candidates_only else (["active", "candidate"] if include_candidates else ["active"]))
    )
    st_ph = ",".join("?" for _ in statuses)

    raw_queries = ([query] if query else []) + (queries or [])
    eff_aliases = resolve_scoped_aliases(aliases, topic=topic) if aliases else None
    phrases, weighted_terms = _extract_query_spec(raw_queries, aliases=eff_aliases)
    per_query_specs = (
        [_extract_query_spec([rq], aliases=eff_aliases) for rq in raw_queries if rq and rq.strip()]
        if len([rq for rq in raw_queries if rq and rq.strip()]) >= 2
        else None
    )
    has_query = bool(phrases or weighted_terms)
    intent_layer = _detect_query_intent_layer(phrases, raw_queries) if has_query else ""

    norm_layers = {l.strip().lower() for l in (layers or []) if l and l.strip()}
    norm_prefer = prefer_layer.strip().lower() if prefer_layer and prefer_layer.strip() else None
    norm_excl = [x.strip().lower() for x in (exclude_ids or []) if x and x.strip()]
    norm_targets = [x.strip().lower() for x in (target_ids or []) if x and x.strip()]
    q_needles = list(dict.fromkeys([t for t, _w, _g in weighted_terms] + phrases)) if has_query else []
    has_space_needle = any(" " in nd for nd in q_needles)

    sql_base = """
        SELECT knowledge_id, topic, title, content, kind, status, conditions_json, exceptions_json,
               created_at, created_by, updated_by, updated_at, revision, supersedes_id,
               evidence_scope, unverified_notes_json
        FROM knowledge_items
    """

    blocked_by_rules = 0
    excluded_by_ids_count = 0
    all_allowed_ids: list[str] = []
    allowed_set: set[str] = set()
    scored: list[tuple[tuple[float, int, int, str, str], dict[str, object]]] = []
    rules_cache: dict[str, str] = {}
    cat_map: dict[str, tuple[str, str, str]] = {}
    loaded_cat_pages: set[str] = set()
    cat_map_full = False
    pool_capped = False
    retrieval_path = "scan"

    def _classify(pg: str) -> str:
        val = rules_cache.get(pg)
        if val is None:
            val = classify_page(pg, effective_rules)  # type: ignore[arg-type]
            rules_cache[pg] = val
        return val

    def _ensure_cat_pages(pages: set[str]) -> None:
        if cat_map_full:
            return
        missing = [p for p in sorted(pages) if p not in loaded_cat_pages]
        if not missing:
            return
        for i in range(0, len(missing), 500):
            chunk = missing[i : i + 500]
            ph = ",".join("?" for _ in chunk)
            for pg, sc_st, st_v, pfp_v in conn.execute(
                f"SELECT page, scope_state, status, primary_fingerprint FROM catalog_state WHERE graph_id = ? AND page IN ({ph})",
                (graph_id, *chunk),
            ).fetchall():
                cat_map[str(pg)] = (str(sc_st), str(st_v), str(pfp_v or ""))
            loaded_cat_pages.update(chunk)

    def _process_chunk(
        chunk_rows: list[tuple],
        *,
        sources_map: dict[str, list[dict[str, str]]] | None = None,
        images_map: dict[str, list[dict[str, object]]] | None = None,
    ) -> None:
        nonlocal blocked_by_rules, excluded_by_ids_count
        if not chunk_rows:
            return
        if sources_map is None or images_map is None:
            chunk_kids = {str(r[0]) for r in chunk_rows}
            sources_map = _batch_fetch_sources(conn, graph_id, chunk_kids)
            images_map = _batch_fetch_images(conn, graph_id, chunk_kids)
            cues_map = batch_fetch_active_cues(conn, graph_id, chunk_kids) if (has_query or explain) else {}
        else:
            cues_map = batch_fetch_active_cues(conn, graph_id, None) if (has_query or explain) else {}
        if not cat_map_full:
            needed_pages = {
                s["source_page"]
                for sl in sources_map.values()
                for s in sl
                if not is_dialogue_source(s["source_page"])
            }
            for il in images_map.values():
                for im in il:
                    needed_pages.add(str(im["source_page"]))
            if needed_pages:
                _ensure_cat_pages(needed_pages)

        for (kid, t, title, content, kind, status, cond_j, exc_j,
             created_at, created_by, updated_by, updated_at, revision, supersedes_id,
             ev_scope, unv_j) in chunk_rows:
            sources = sources_map.get(kid)
            if not sources:
                continue
            source_ok = True
            for src in sources:
                sp = src["source_page"]
                if is_dialogue_source(sp):
                    if effective_rules is not None and _classify(sp) == "exclude":
                        blocked_by_rules += 1
                        source_ok = False
                        break
                    continue
                if effective_rules is not None and _classify(sp) not in DISTILLABLE_SCOPES:
                    blocked_by_rules += 1
                    source_ok = False
                    break
                c_info = cat_map.get(sp)
                if c_info is None or c_info[0] not in DISTILLABLE_SCOPES:
                    source_ok = False
                    break
                if not _source_row_fresh_for_item(
                    ev_scope, kind, src["role"], src["source_fingerprint"],
                    c_info[0], c_info[1], c_info[2],
                ):
                    source_ok = False
                    break
            if not source_ok:
                continue

            img_ev = images_map.get(kid)
            if img_ev:
                img_ok = True
                for im in img_ev:
                    imp = str(im["source_page"])
                    if effective_rules is not None and _classify(imp) not in DISTILL_ALLOWED_STATES:
                        blocked_by_rules += 1
                        img_ok = False
                        break
                    if kind != "manual_correction" and im["evidence_status"] in ("changed", "missing"):
                        img_ok = False
                        break
                if not img_ok:
                    continue

            if kid not in allowed_set:
                allowed_set.add(kid)
                all_allowed_ids.append(kid)

            kid_l = kid.lower()
            if norm_excl and any(kid_l == ex or (len(ex) >= 6 and kid_l.startswith(ex)) for ex in norm_excl):
                excluded_by_ids_count += 1
                continue

            item_cues = cues_map.get(kid) or {}
            alias_cues = item_cues.get("alias") or []
            phen_cues = item_cues.get("phenomenon_cue") or []
            conf_cues = item_cues.get("confusable") or []

            if (
                q_needles
                and "\\" not in cond_j
                and "\\" not in exc_j
                and not (has_space_needle and ("," in cond_j or "," in exc_j))
            ):
                all_src_names_fast = " ".join(s["source_page"] for s in sources)
                cue_fast = " ".join(alias_cues + phen_cues)
                haystack = f"{title}\n{t}\n{content}\n{cond_j}\n{exc_j}\n{all_src_names_fast}\n{cue_fast}".lower()
                if not any(nd in haystack for nd in q_needles):
                    continue

            conds = json.loads(cond_j or "[]")
            excs = json.loads(exc_j or "[]")
            unv_notes = json.loads(unv_j or "[]")
            is_legacy_ai = _is_legacy_unapproved_ai_active(kind, status, unv_notes)
            row_is_cand = (status == "candidate" or is_legacy_ai)
            if _partition_mode == "formal_only" and row_is_cand:
                continue
            if _partition_mode == "candidates_only" and not row_is_cand:
                continue
            if is_legacy_ai and LEGACY_UNAPPROVED_AI_NOTE not in unv_notes:
                unv_notes = [*unv_notes, LEGACY_UNAPPROVED_AI_NOTE]
            layer = infer_knowledge_layer(t, unv_notes, kind, title=title)
            if norm_layers and layer not in norm_layers:
                continue

            primary = next((s for s in sources if s["role"] == "primary"), sources[0])
            all_src_names = " ".join(s["source_page"] for s in sources)
            score, hits, match_tier = _score_item_fields_ex(
                phrases,
                weighted_terms,
                topic=t,
                title=title,
                content=content,
                conditions=conds,
                exceptions=excs,
                source_page=primary["source_page"],
                all_source_names=all_src_names,
                kind=kind,
                layer=layer,
                prefer_layer=norm_prefer,
                intent_layer=intent_layer,
                alias_cues=alias_cues,
                phenomenon_cues=phen_cues,
                per_query_specs=per_query_specs,
            )
            if has_query and hits == 0:
                continue
            # Noise guard: for long natural-language queries (>= 4 extracted sub-terms and a >= 7-char clause),
            # reject an incidental single-bigram hit (e.g. '叶片' inside an unrelated aerospace query).
            if (
                has_query
                and match_tier == "direct"
                and hits == 1
                and len(weighted_terms) >= 5
                and score < 5.0
                and any(len(ph) >= 7 and " " not in ph for ph in phrases)
            ):
                continue

            item_dict: dict[str, object] = {
                "knowledge_id": kid,
                "topic": t,
                "title": title,
                "content": content,
                "kind": kind,
                "status": status,
                "layer": layer,
                "conditions": conds,
                "exceptions": excs,
                "evidence_scope": ev_scope or "full",
                "unverified_notes": unv_notes,
                "source_page": primary["source_page"],
                "source_block_id": primary["source_block_id"],
                "source_fingerprint": primary["source_fingerprint"],
                "evidence": [
                    {
                        "role": s["role"],
                        "source_page": s["source_page"],
                        "source_block_id": s["source_block_id"],
                        "source_fingerprint": s["source_fingerprint"],
                    }
                    for s in sources
                    if s["role"] in EVIDENCE_ROLES
                ],
                "embedded_sources": [s["source_page"] for s in sources if s["role"] == "embedded"],
                "referenced_sources": [s["source_page"] for s in sources if s["role"] == "referenced"],
                "created_at": created_at,
                "created_by": created_by,
                "updated_by": updated_by,
                "updated_at": updated_at or created_at,
                "revision": revision,
                "supersedes_id": supersedes_id,
                "match_hits": hits,
                "match_score": score,
            }
            if is_legacy_ai:
                item_dict["legacy_unapproved_ai"] = True
            if img_ev:
                item_dict["image_evidence"] = img_ev
                item_dict["image_evidence_verification"] = "last_verified_metadata"
            if explain:
                item_dict["match_tier"] = match_tier
                if conf_cues:
                    item_dict["confusable_cues"] = conf_cues

            if has_query:
                sort_key = (-score, KIND_PRIORITY.get(kind, 99), _LAYER_BROWSE_RANK.get(layer, 3), title, kid)
            else:
                layer_rank = 0 if (norm_prefer and layer == norm_prefer) else _LAYER_BROWSE_RANK.get(layer, 3)
                if norm_prefer and layer != norm_prefer:
                    layer_rank += 1
                sort_key = (float(KIND_PRIORITY.get(kind, 99)), layer_rank, 0, title, kid)
            scored.append((sort_key, item_dict))

    def _compute_authorized_subset_short_ids(subset_kids: list[str]) -> dict[str, str]:
        peer_ids = list(all_allowed_ids)
        peer_seen = set(allowed_set)
        extra_cand_ids: set[str] = set()
        for kid in subset_kids:
            p8 = kid[:8].lower()
            hi8 = _prefix_range_upper(p8)
            if hi8 is not None:
                for (pk, pgid, pst) in conn.execute(
                    "SELECT knowledge_id, graph_id, status FROM knowledge_items WHERE knowledge_id >= ? AND knowledge_id < ?",
                    (p8, hi8),
                ).fetchall():
                    if pgid == graph_id and pst in statuses and pk not in peer_seen:
                        extra_cand_ids.add(str(pk))
        if extra_cand_ids:
            extra_srcs = _batch_fetch_sources(conn, graph_id, extra_cand_ids)
            extra_imgs = _batch_fetch_images(conn, graph_id, extra_cand_ids)
            extra_pages = {
                s["source_page"] for sl in extra_srcs.values() for s in sl if not is_dialogue_source(s["source_page"])
            }
            for il in extra_imgs.values():
                for im in il:
                    extra_pages.add(str(im["source_page"]))
            if extra_pages:
                _ensure_cat_pages(extra_pages)
            extra_list = sorted(extra_cand_ids)
            for i in range(0, len(extra_list), 500):
                ch = extra_list[i : i + 500]
                ph = ",".join("?" for _ in ch)
                for pk, knd in conn.execute(
                    f"SELECT knowledge_id, kind FROM knowledge_items WHERE knowledge_id IN ({ph})",
                    tuple(ch),
                ).fetchall():
                    es = extra_srcs.get(pk)
                    if not es:
                        continue
                    ok_p = True
                    for s in es:
                        sp = s["source_page"]
                        if is_dialogue_source(sp):
                            if effective_rules is not None and _classify(sp) == "exclude":
                                ok_p = False
                                break
                            continue
                        if effective_rules is not None and _classify(sp) not in DISTILLABLE_SCOPES:
                            ok_p = False
                            break
                        ci = cat_map.get(sp)
                        if ci is None or ci[0] not in DISTILLABLE_SCOPES or (knd != "manual_correction" and ci[1] in ("read_failed", "stale")):
                            ok_p = False
                            break
                    if ok_p:
                        for im in (extra_imgs.get(pk) or []):
                            imp = str(im["source_page"])
                            if (effective_rules is not None and _classify(imp) not in DISTILL_ALLOWED_STATES) or (knd != "manual_correction" and im["evidence_status"] in ("changed", "missing")):
                                ok_p = False
                                break
                    if ok_p:
                        peer_ids.append(str(pk))
                        peer_seen.add(str(pk))
        return _compute_short_ids_for_subset(subset_kids, peer_ids, min_len=8)

    # Path 1: --id pure PK / prefix-range fast path
    if norm_targets:
        retrieval_path = "id"
        statuses_set = set(statuses)
        sql_target = """
            SELECT knowledge_id, topic, title, content, kind, status, conditions_json, exceptions_json,
                   created_at, created_by, updated_by, updated_at, revision, supersedes_id,
                   evidence_scope, unverified_notes_json, graph_id
            FROM knowledge_items
        """
        rows_map: dict[str, tuple] = {}
        for tgt in norm_targets:
            if len(tgt) == 36 and tgt.count("-") == 4:
                sql_q = f"{sql_target} WHERE knowledge_id = ? AND graph_id = ? AND status IN ({st_ph})"
                q_params: list[object] = [tgt, graph_id, *statuses]
                if topic:
                    sql_q += " AND topic = ?"
                    q_params.append(topic)
                q_rows = [r[:-1] for r in conn.execute(sql_q, q_params).fetchall()]
            else:
                hi = _prefix_range_upper(tgt)
                if hi is not None:
                    q_rows = [
                        r[:-1]
                        for r in conn.execute(
                            f"{sql_target} WHERE knowledge_id >= ? AND knowledge_id < ?",
                            (tgt, hi),
                        ).fetchall()
                        if r[-1] == graph_id and r[5] in statuses_set and (not topic or str(r[1]) == topic)
                    ]
                else:
                    sql_q = f"{sql_target} WHERE graph_id = ? AND status IN ({st_ph}) AND lower(knowledge_id) LIKE ?"
                    q_params = [graph_id, *statuses, f"{tgt}%"]
                    if topic:
                        sql_q += " AND topic = ?"
                        q_params.append(topic)
                    q_rows = [r[:-1] for r in conn.execute(sql_q, q_params).fetchall()]
            for r in q_rows:
                rows_map[str(r[0])] = r
        rows = list(rows_map.values())
        if not rows:
            return [], {"blocked_by_rules": 0, "excluded_by_ids_count": 0, "matched_count": 0, "retrieval_path": "id"}, {}, None
        _process_chunk(rows)
        for tgt in norm_targets:
            hits_id = [kid for kid in all_allowed_ids if kid.lower().startswith(tgt)]
            if len(hits_id) > 1:
                return [], {"blocked_by_rules": blocked_by_rules, "ambiguous_prefix": tgt, "match_count": len(hits_id)}, {}, "ambiguous_id"
        short_ids = _compute_authorized_subset_short_ids([str(it["knowledge_id"]) for _, it in scored])
        return scored, {
            "blocked_by_rules": blocked_by_rules,
            "excluded_by_ids_count": excluded_by_ids_count,
            "matched_count": len(scored),
            "retrieval_path": retrieval_path,
        }, short_ids, None

    # Path 2: Keyword query via FTS5 + BM25 (zero fixed Top-200 auth cutoff!)
    used_fts = False
    if has_query and ensure_fts_synced(conn):
        and_expr, or_expr, loose_tokens = build_fts_match_expressions(raw_queries, aliases=eff_aliases)
        if and_expr or or_expr:
            used_fts = True
            retrieval_path = "fts5"
            seen_kids: set[str] = set()
            # Pre-pass: ensure active manual_corrections matching the FTS query are never starved
            # under broad hits — joined with FTS5 so no-result/exact queries stay sub-millisecond!
            if "active" in statuses:
                mc_expr = or_expr or and_expr
                if mc_expr:
                    mc_sql = f"""
                        SELECT k.knowledge_id, k.topic, k.title, k.content, k.kind, k.status,
                               k.conditions_json, k.exceptions_json,
                               k.created_at, k.created_by, k.updated_by, k.updated_at,
                               k.revision, k.supersedes_id, k.evidence_scope, k.unverified_notes_json
                        FROM knowledge_fts f
                        JOIN knowledge_items k ON k.rowid = f.rowid
                        WHERE f.knowledge_fts MATCH ? AND k.graph_id = ? AND k.kind = 'manual_correction' AND k.status = 'active'
                    """
                    mc_params: list[object] = [mc_expr, graph_id]
                    if topic:
                        mc_sql += " AND k.topic = ?"
                        mc_params.append(topic)
                    try:
                        mc_rows = conn.execute(mc_sql, mc_params).fetchall()
                    except (sqlite3.OperationalError, sqlite3.DatabaseError):
                        mc_rows = []
                    if mc_rows:
                        for r in mc_rows:
                            seen_kids.add(str(r[0]))
                        _process_chunk(mc_rows)

            def _drain_fts(expr: str, stop_at: int | None) -> bool:
                nonlocal pool_capped
                for chunk in iter_fts_search_chunks(conn, graph_id, statuses, expr, topic=topic, chunk_size=250):
                    fresh = [r for r in chunk if str(r[0]) not in seen_kids]
                    if not fresh:
                        continue
                    for r in fresh:
                        seen_kids.add(str(r[0]))
                    _process_chunk(fresh)
                    if stop_at is not None and len(scored) >= stop_at:
                        pool_capped = True
                        return True
                return False

            try:
                stopped = False
                if and_expr:
                    stopped = _drain_fts(and_expr, desired_pool)
                if not stopped and or_expr and or_expr != and_expr:
                    stopped = _drain_fts(or_expr, desired_pool)
                # Stage C: loose fallback ONLY when exact/phrase/OR returned 0 hits.
                # Logical modifier bigrams (negation/order/comparison/quantity) cannot alone
                # trigger a Stage-C hit without at least one topical/content token matching.
                if not stopped and loose_tokens and len(scored) == 0:
                    gate_tokens = [
                        t for t in loose_tokens
                        if t.startswith("(") or t.strip('"') not in _STAGE_C_MODIFIER_BIGRAMS
                    ]
                    if gate_tokens:
                        loose_expr = " OR ".join(gate_tokens)
                        _drain_fts(loose_expr, desired_pool)
            except (sqlite3.OperationalError, sqlite3.DatabaseError):
                # Safe degradation if FTS5 shadow tables are corrupt/missing or query trips FTS5 syntax
                used_fts = False
                scored.clear()
                all_allowed_ids.clear()
                allowed_set.clear()
                blocked_by_rules = 0
                excluded_by_ids_count = 0
                pool_capped = False

    # Path 3: Zero-keyword browse via indexed kind-priority buckets (avoids temp-sorting 100k rows!)
    used_browse_stream = False
    if not used_fts and not has_query:
        used_browse_stream = True
        retrieval_path = "browse"
        seen_b: set[str] = set()
        # Fetch manual_correction & user_principle first via idx_ki_graph_kind_status
        for prio_kind in ("manual_correction", "user_principle"):
            pk_sql = f"{sql_base} WHERE graph_id = ? AND kind = ? AND status IN ({st_ph})"
            pk_params: list[object] = [graph_id, prio_kind, *statuses]
            if topic:
                pk_sql += " AND topic = ?"
                pk_params.append(topic)
            pk_cur = conn.execute(pk_sql, pk_params)
            while True:
                chunk = pk_cur.fetchmany(250)
                if not chunk:
                    break
                fresh = [r for r in chunk if str(r[0]) not in seen_b]
                if fresh:
                    for r in fresh:
                        seen_b.add(str(r[0]))
                    _process_chunk(fresh)
                if desired_pool is not None and len(scored) >= desired_pool:
                    if pk_cur.fetchone() is not None:
                        pool_capped = True
                    break
            if pool_capped:
                break
        if not pool_capped:
            rem_sql = f"{sql_base} WHERE graph_id = ? AND status IN ({st_ph})"
            rem_params: list[object] = [graph_id, *statuses]
            if topic:
                rem_sql += " AND topic = ?"
                rem_params.append(topic)
            cur_b = conn.execute(rem_sql, rem_params)
            while True:
                chunk = cur_b.fetchmany(250)
                if not chunk:
                    break
                fresh = [r for r in chunk if str(r[0]) not in seen_b]
                if fresh:
                    for r in fresh:
                        seen_b.add(str(r[0]))
                    _process_chunk(fresh)
                if desired_pool is not None and len(scored) >= desired_pool:
                    if cur_b.fetchone() is not None:
                        pool_capped = True
                    break

    # Path 4: Full batch scan fallback (when FTS5 unavailable or query produced no FTS tokens)
    if not used_fts and not used_browse_stream:
        retrieval_path = "scan"
        sql = f"{sql_base} WHERE graph_id = ? AND status IN ({st_ph})"
        params: list[object] = [graph_id, *statuses]
        if topic:
            sql += " AND topic = ?"
            params.append(topic)
        rows = conn.execute(sql, params).fetchall()
        if not rows:
            return [], {"blocked_by_rules": 0, "excluded_by_ids_count": 0, "matched_count": 0, "retrieval_path": retrieval_path}, {}, None
        cat_map = {
            str(pg): (str(sc_st), str(st_v), str(pfp_v or ""))
            for pg, sc_st, st_v, pfp_v in conn.execute(
                "SELECT page, scope_state, status, primary_fingerprint FROM catalog_state WHERE graph_id = ?",
                (graph_id,),
            ).fetchall()
        }
        cat_map_full = True
        sources_by_kid = _batch_fetch_sources(conn, graph_id, None)
        images_by_kid = _batch_fetch_images(conn, graph_id, None)
        _process_chunk(rows, sources_map=sources_by_kid, images_map=images_by_kid)

    scored.sort(key=lambda pair: pair[0])
    if _skip_short_ids:
        short_ids = {}
    elif used_fts or used_browse_stream:
        short_ids = _compute_authorized_subset_short_ids([str(it["knowledge_id"]) for _, it in scored])
    else:
        short_ids = _compute_short_ids_for_subset([str(it["knowledge_id"]) for _, it in scored], all_allowed_ids, min_len=8)

    stats: dict[str, object] = {
        "blocked_by_rules": blocked_by_rules,
        "excluded_by_ids_count": excluded_by_ids_count,
        "matched_count": len(scored),
        "retrieval_path": retrieval_path,
    }
    if pool_capped:
        stats["matched_count_is_lower_bound"] = True
        stats["candidate_pool_capped"] = True
    return scored, stats, short_ids, None


def _omission_reason(matched_count: int, omitted_due_to_budget: int, omitted_due_to_limit: int) -> str:
    if matched_count == 0:
        return "no_match"
    if omitted_due_to_budget > 0 and omitted_due_to_limit > 0:
        return "budget_and_limit"
    if omitted_due_to_budget > 0:
        return "budget"
    if omitted_due_to_limit > 0:
        return "limit"
    return "none"


def recall_active_knowledge_with_budget(
    conn: sqlite3.Connection,
    graph_id: str,
    topic: str | None = None,
    query: str | None = None,
    queries: list[str] | None = None,
    limit: int = 20,
    max_chars: int = 8000,
    effective_rules: ScopeRules | None = None,
    include_candidates: bool = False,
    candidates_only: bool = False,
    layers: list[str] | None = None,
    prefer_layer: str | None = None,
    exclude_ids: list[str] | None = None,
    target_ids: list[str] | None = None,
    aliases: dict[str, object] | None = None,
    explain: bool = False,
) -> tuple[list[dict[str, object]], dict[str, object]]:
    pool_size = max(limit * 10, 200)
    formal_pool_capped = False
    cand_pool_capped = False
    has_legacy_ai = _has_legacy_unapproved_ai_rows(conn, graph_id)
    if include_candidates and not candidates_only and not target_ids:
        f_scored, f_stats, _, f_err = _collect_allowed_knowledge(
            conn, graph_id, topic=topic, query=query, queries=queries,
            effective_rules=effective_rules, layers=layers, prefer_layer=prefer_layer,
            exclude_ids=exclude_ids, aliases=aliases, desired_pool=pool_size,
            explain=explain, _statuses_override=["active"], _partition_mode="formal_only", _skip_short_ids=True,
        )
        c_statuses = ["active", "candidate"] if has_legacy_ai else ["candidate"]
        c_scored, c_stats, _, c_err = _collect_allowed_knowledge(
            conn, graph_id, topic=topic, query=query, queries=queries,
            effective_rules=effective_rules, layers=layers, prefer_layer=prefer_layer,
            exclude_ids=exclude_ids, aliases=aliases, desired_pool=pool_size,
            explain=explain, _statuses_override=c_statuses, _partition_mode="candidates_only", _skip_short_ids=True,
        )
        err = f_err or c_err
        stats = {
            "blocked_by_rules": int(f_stats["blocked_by_rules"]) + int(c_stats["blocked_by_rules"]),
            "excluded_by_ids_count": int(f_stats["excluded_by_ids_count"]) + int(c_stats["excluded_by_ids_count"]),
            "matched_count": int(f_stats["matched_count"]) + int(c_stats["matched_count"]),
            "retrieval_path": f_stats.get("retrieval_path") or c_stats.get("retrieval_path"),
        }
        formal_pool_capped = bool(f_stats.get("candidate_pool_capped"))
        cand_pool_capped = bool(c_stats.get("candidate_pool_capped"))
        f_split_full: list[tuple[tuple[float, int, int, str, str], dict[str, object]]] | None = f_scored
        c_split_full: list[tuple[tuple[float, int, int, str, str], dict[str, object]]] | None = c_scored
        scored = f_scored + c_scored
    else:
        f_split_full = None
        c_split_full = None
        p_mode = "candidates_only" if candidates_only else ("formal_only" if not include_candidates else "")
        s_ovr = (["active", "candidate"] if has_legacy_ai else ["candidate"]) if candidates_only else None
        scored, stats, _short_ids, err = _collect_allowed_knowledge(
            conn,
            graph_id,
            topic=topic,
            query=query,
            queries=queries,
            effective_rules=effective_rules,
            include_candidates=include_candidates,
            candidates_only=candidates_only,
            layers=layers,
            prefer_layer=prefer_layer,
            exclude_ids=exclude_ids,
            target_ids=target_ids,
            aliases=aliases,
            desired_pool=pool_size,
            explain=explain,
            _statuses_override=s_ovr,
            _partition_mode=p_mode,
            _skip_short_ids=True,
        )
        cand_pool_capped = bool(stats.get("candidate_pool_capped"))
    if err is not None:
        return [], {"error": err, **stats, "max_chars": max_chars, "returned_chars": 2, "omitted_count": 0, "budget_exceeded": False}

    if max_chars < 2:
        return [], {
            "max_chars": max_chars,
            "returned_chars": 2,
            "min_budget_for_empty": 2,
            "matched_count": int(stats["matched_count"]),
            "returned_count": 0,
            "omitted_count": int(stats["matched_count"]),
            "omitted_due_to_budget": int(stats["matched_count"]),
            "omitted_due_to_limit": 0,
            "excluded_by_ids_count": int(stats["excluded_by_ids_count"]),
            "omission_reason": "budget_too_small",
            "budget_exceeded": True,
            "blocked_by_rules": int(stats["blocked_by_rules"]),
        }

    has_explicit_layer = bool(layers and any(str(x).strip() for x in layers))
    has_q = bool(query or (queries and any(str(x).strip() for x in queries)))
    if f_split_full is not None and c_split_full is not None:
        f_sel, f_omit, f_ob, f_ol, f_min = _select_with_budget_and_reservation(
            f_split_full,
            limit=limit,
            max_chars=max_chars,
            measure_fn=lambda items: len(json.dumps(items, ensure_ascii=False)),
            has_explicit_layer=has_explicit_layer,
            has_query=has_q,
            allow_reservation=not bool(target_ids),
        )
        rem_for_cand = max(0, limit - len(f_sel))
        c_sel, c_omit, c_ob, c_ol, c_min = _select_with_budget_and_reservation(
            c_split_full,
            limit=rem_for_cand,
            max_chars=max_chars,
            measure_fn=lambda c_items: len(json.dumps([*f_sel, *c_items], ensure_ascii=False)),
            has_explicit_layer=has_explicit_layer,
            has_query=has_q,
            allow_reservation=not bool(target_ids),
        )
        out = f_sel + c_sel
        omitted_items = f_omit + c_omit
        omitted_due_to_budget = f_ob + c_ob
        omitted_due_to_limit = f_ol + c_ol
        cands_min = [v for v in (f_min, c_min) if v is not None]
        min_budget_for_next = min(cands_min) if cands_min else None
    else:
        out, omitted_items, omitted_due_to_budget, omitted_due_to_limit, min_budget_for_next = _select_with_budget_and_reservation(
            scored,
            limit=limit,
            max_chars=max_chars,
            measure_fn=lambda items: len(json.dumps(items, ensure_ascii=False)),
            has_explicit_layer=has_explicit_layer,
            has_query=has_q,
            allow_reservation=not bool(target_ids),
        )

    omitted_total = omitted_due_to_budget + omitted_due_to_limit
    om_diag = _compute_omission_diagnostics(omitted_items)
    budget_info: dict[str, object] = {
        "max_chars": max_chars,
        "returned_chars": len(json.dumps(out, ensure_ascii=False)),
        "matched_count": int(stats["matched_count"]),
        "returned_count": len(out),
        "omitted_count": omitted_total,
        "omitted_due_to_budget": omitted_due_to_budget,
        "omitted_due_to_limit": omitted_due_to_limit,
        "excluded_by_ids_count": int(stats["excluded_by_ids_count"]),
        "omission_reason": _omission_reason(int(stats["matched_count"]), omitted_due_to_budget, omitted_due_to_limit),
        "budget_exceeded": omitted_total > 0,
        "blocked_by_rules": int(stats["blocked_by_rules"]),
        **om_diag,
    }
    if min_budget_for_next is not None:
        budget_info["min_budget_for_next_item"] = min_budget_for_next
    if formal_pool_capped or cand_pool_capped:
        budget_info["matched_count_is_lower_bound"] = True
        budget_info["candidate_pool_capped"] = True
    if formal_pool_capped:
        budget_info["formal_pool_capped"] = True
    return out, budget_info


def _build_cards_payload(
    entries: list[dict[str, object]],
    *,
    short_ids: dict[str, str],
    include_candidates: bool,
    candidates_only: bool,
    authorized_sup_ids: set[str] | None = None,
) -> dict[str, object]:
    """Build ultra-compact L1 index cards WITHOUT body snippets (never truncates negations/conditions)."""
    formal_cards: list[dict[str, object]] = []
    cand_cards: list[dict[str, object]] = []
    for e in entries:
        kid = str(e["knowledge_id"])
        kind = str(e["kind"])
        status = str(e["status"])
        card: dict[str, object] = {
            "id": short_ids.get(kid, kid[:8]),
            "k": _COMPACT_KIND.get(kind, kind),
            "r": int(e.get("revision") or 1),
            "tp": str(e["topic"]),
            "t": str(e["title"]),
        }
        is_cand_card = (status == "candidate" or bool(e.get("legacy_unapproved_ai")))
        if is_cand_card:
            card["st"] = "c"
        layer = str(e.get("layer") or "")
        if layer:
            card["ly"] = layer
        flags: dict[str, int] = {}
        conds = e.get("conditions") or []
        excs = e.get("exceptions") or []
        imgs = e.get("image_evidence") or []
        ev_list = e.get("evidence") or []
        if conds:
            flags["cond"] = len(conds)  # type: ignore[arg-type]
        if excs:
            flags["exc"] = len(excs)  # type: ignore[arg-type]
        if imgs:
            flags["img"] = len(imgs)  # type: ignore[arg-type]
        if ev_list:
            flags["src"] = 1 + len(ev_list)  # type: ignore[arg-type]
        sup_id = str(e.get("supersedes_id") or "")
        if sup_id and (authorized_sup_ids is None or sup_id in authorized_sup_ids):
            flags["sup"] = 1
        if flags:
            card["f"] = flags
        if e.get("match_tier"):
            card["why"] = str(e["match_tier"])
        if is_cand_card:
            cand_cards.append(card)
        else:
            formal_cards.append(card)

    if candidates_only:
        return {"candidates": cand_cards}
    if include_candidates:
        return {"items": formal_cards, "candidates": cand_cards}
    return {"items": formal_cards}


def _filter_authorized_supersedes_ids(
    conn: sqlite3.Connection,
    graph_id: str,
    candidate_sup_ids: set[str],
    effective_rules: ScopeRules | None,
) -> set[str]:
    """Batch-check which `supersedes_id` targets are currently authorized (single-hop, zero leak)."""
    if not candidate_sup_ids:
        return set()
    allowed: set[str] = set()
    sup_list = sorted(candidate_sup_ids)
    for i in range(0, len(sup_list), 400):
        ch = sup_list[i : i + 400]
        ph = ",".join("?" for _ in ch)
        rows = conn.execute(
            f"SELECT knowledge_id, kind, status, evidence_scope FROM knowledge_items WHERE graph_id = ? AND knowledge_id IN ({ph})",
            (graph_id, *ch),
        ).fetchall()
        vis_candidates = {str(r[0]): (str(r[1]), str(r[3] or "full")) for r in rows if str(r[2]) not in ("withdrawn", "isolated")}
        if not vis_candidates:
            continue
        srcs = _batch_fetch_sources(conn, graph_id, set(vis_candidates.keys()))
        imgs = _batch_fetch_images(conn, graph_id, set(vis_candidates.keys()))
        pages = {
            s["source_page"] for sl in srcs.values() for s in sl if not is_dialogue_source(s["source_page"])
        }
        cat_map: dict[str, tuple[str, str, str]] = {}
        if pages:
            pl = sorted(pages)
            for j in range(0, len(pl), 400):
                pch = pl[j : j + 400]
                pph = ",".join("?" for _ in pch)
                for pg, sc, st, pfp_v in conn.execute(
                    f"SELECT page, scope_state, status, primary_fingerprint FROM catalog_state WHERE graph_id = ? AND page IN ({pph})",
                    (graph_id, *pch),
                ).fetchall():
                    cat_map[str(pg)] = (str(sc), str(st), str(pfp_v or ""))
        for sid, (skind, sev_scope) in vis_candidates.items():
            sl = srcs.get(sid)
            if not sl:
                continue
            ok_s = True
            for s in sl:
                sp = s["source_page"]
                if is_dialogue_source(sp):
                    if effective_rules is not None and classify_page(sp, effective_rules) == "exclude":
                        ok_s = False
                        break
                    continue
                if effective_rules is not None and classify_page(sp, effective_rules) not in DISTILLABLE_SCOPES:
                    ok_s = False
                    break
                cm = cat_map.get(sp)
                if cm is None or not _source_row_fresh_for_item(
                    sev_scope, skind, s["role"], s["source_fingerprint"],
                    cm[0], cm[1], cm[2],
                ):
                    ok_s = False
                    break
            if not ok_s:
                continue
            for im in imgs.get(sid, []):
                if effective_rules is not None and classify_page(str(im["source_page"]), effective_rules) not in DISTILL_ALLOWED_STATES:
                    ok_s = False
                    break
                if skind != "manual_correction" and str(im["evidence_status"]) in ("changed", "missing"):
                    ok_s = False
                    break
            if ok_s:
                allowed.add(sid)
    return allowed


def _recall_compact_or_cards(
    conn: sqlite3.Connection,
    graph_id: str,
    topic: str | None = None,
    query: str | None = None,
    queries: list[str] | None = None,
    limit: int = 20,
    max_chars: int = 8000,
    effective_rules: ScopeRules | None = None,
    include_candidates: bool = False,
    candidates_only: bool = False,
    layers: list[str] | None = None,
    prefer_layer: str | None = None,
    exclude_ids: list[str] | None = None,
    target_ids: list[str] | None = None,
    aliases: dict[str, object] | None = None,
    explain: bool = False,
    *,
    card_mode: bool = False,
) -> tuple[dict[str, object], dict[str, object]]:
    """Shared pipeline for expression-layer compact recall AND L1 low-cost index cards."""
    mode_name = "cards" if card_mode else "compact"
    budget_basis = "cards_payload" if card_mode else "compact_payload"
    pool_size = max(limit * 10, 200)
    all_statuses = ["candidate"] if candidates_only else (["active", "candidate"] if include_candidates else ["active"])
    formal_pool_capped = False
    cand_pool_capped = False
    formal_part_split: list[tuple[tuple[float, int, int, str, str], dict[str, object]]] | None = None
    cand_part_split: list[tuple[tuple[float, int, int, str, str], dict[str, object]]] | None = None

    has_legacy_ai = _has_legacy_unapproved_ai_rows(conn, graph_id)
    if include_candidates and not candidates_only and not target_ids:
        # Independent bounded pools ensure large candidate sets NEVER starve active formal knowledge!
        f_scored, f_stats, _, f_err = _collect_allowed_knowledge(
            conn, graph_id, topic=topic, query=query, queries=queries,
            effective_rules=effective_rules, layers=layers, prefer_layer=prefer_layer,
            exclude_ids=exclude_ids, aliases=aliases, desired_pool=pool_size,
            explain=explain, _statuses_override=["active"], _partition_mode="formal_only", _skip_short_ids=True,
        )
        c_statuses = ["active", "candidate"] if has_legacy_ai else ["candidate"]
        c_scored, c_stats, _, c_err = _collect_allowed_knowledge(
            conn, graph_id, topic=topic, query=query, queries=queries,
            effective_rules=effective_rules, layers=layers, prefer_layer=prefer_layer,
            exclude_ids=exclude_ids, aliases=aliases, desired_pool=pool_size,
            explain=explain, _statuses_override=c_statuses, _partition_mode="candidates_only", _skip_short_ids=True,
        )
        err = f_err or c_err
        stats = {
            "blocked_by_rules": int(f_stats["blocked_by_rules"]) + int(c_stats["blocked_by_rules"]),
            "excluded_by_ids_count": int(f_stats["excluded_by_ids_count"]) + int(c_stats["excluded_by_ids_count"]),
            "matched_count": int(f_stats["matched_count"]) + int(c_stats["matched_count"]),
            "retrieval_path": f_stats.get("retrieval_path") or c_stats.get("retrieval_path"),
        }
        formal_pool_capped = bool(f_stats.get("candidate_pool_capped"))
        cand_pool_capped = bool(c_stats.get("candidate_pool_capped"))
        formal_part_split = f_scored
        cand_part_split = c_scored
        scored = f_scored + c_scored
        short_ids = {}
    else:
        p_mode = "candidates_only" if candidates_only else ("formal_only" if not include_candidates else "")
        s_ovr = (["active", "candidate"] if has_legacy_ai else ["candidate"]) if candidates_only else None
        scored, stats, short_ids, err = _collect_allowed_knowledge(
            conn,
            graph_id,
            topic=topic,
            query=query,
            queries=queries,
            effective_rules=effective_rules,
            include_candidates=include_candidates,
            candidates_only=candidates_only,
            layers=layers,
            prefer_layer=prefer_layer,
            exclude_ids=exclude_ids,
            target_ids=target_ids,
            aliases=aliases,
            desired_pool=pool_size,
            explain=explain,
            _statuses_override=s_ovr,
            _partition_mode=p_mode,
            _skip_short_ids=True,
        )
        cand_pool_capped = bool(stats.get("candidate_pool_capped"))
    if err is not None:
        empty_payload: dict[str, object] = {"candidates": []} if candidates_only else ({"items": [], "candidates": []} if include_candidates else {"items": []})
        return empty_payload, {
            "error": err,
            **stats,
            "mode": mode_name,
            "max_chars": max_chars,
            "returned_chars": _compact_json_len(empty_payload),
            "omitted_count": 0,
            "budget_exceeded": False,
        }

    def _fmt_payload(items: list[dict[str, object]], auth_sup: set[str] | None = None) -> dict[str, object]:
        if card_mode:
            return _build_cards_payload(
                items,
                short_ids=short_ids,
                include_candidates=include_candidates,
                candidates_only=candidates_only,
                authorized_sup_ids=auth_sup,
            )
        return _build_compact_payload(
            items,
            short_ids=short_ids,
            include_candidates=include_candidates,
            candidates_only=candidates_only,
        )

    empty_payload = {"candidates": []} if candidates_only else ({"items": [], "candidates": []} if include_candidates else {"items": []})
    empty_len = _compact_json_len(empty_payload)
    if max_chars < empty_len:
        min_first: int | None = None
        if scored:
            min_first = _compact_json_len(_fmt_payload([scored[0][1]]))
        info_small: dict[str, object] = {
            "mode": mode_name,
            "budget_basis": budget_basis,
            "max_chars": max_chars,
            "returned_chars": empty_len,
            "min_budget_for_empty": empty_len,
            "matched_count": int(stats["matched_count"]),
            "returned_count": 0,
            "omitted_count": int(stats["matched_count"]),
            "omitted_due_to_budget": int(stats["matched_count"]),
            "omitted_due_to_limit": 0,
            "excluded_by_ids_count": int(stats["excluded_by_ids_count"]),
            "omission_reason": "budget_too_small",
            "budget_exceeded": True,
        }
        if min_first is not None:
            info_small["min_budget_for_next_item"] = min_first
        return empty_payload, info_small

    has_explicit_layer = bool(layers and any(str(x).strip() for x in layers))
    has_q = bool(query or (queries and any(str(x).strip() for x in queries)))
    allow_res = not bool(target_ids)

    def _measure(items: list[dict[str, object]]) -> int:
        return _compact_json_len(_fmt_payload(items))

    if include_candidates and not candidates_only:
        formal_part = formal_part_split if formal_part_split is not None else [p for p in scored if not (str(p[1]["status"]) == "candidate" or p[1].get("legacy_unapproved_ai"))]
        cand_part = cand_part_split if cand_part_split is not None else [p for p in scored if (str(p[1]["status"]) == "candidate" or p[1].get("legacy_unapproved_ai"))]
        f_sel, f_omit, f_ob, f_ol, f_min = _select_with_budget_and_reservation(
            formal_part,
            limit=limit,
            max_chars=max_chars,
            measure_fn=_measure,
            has_explicit_layer=has_explicit_layer,
            has_query=has_q,
            allow_reservation=allow_res,
        )
        rem_for_cand = max(0, limit - len(f_sel))
        c_sel, c_omit, c_ob, c_ol, c_min = _select_with_budget_and_reservation(
            cand_part,
            limit=rem_for_cand,
            max_chars=max_chars,
            measure_fn=lambda c_items: _measure([*f_sel, *c_items]),
            has_explicit_layer=has_explicit_layer,
            has_query=has_q,
            allow_reservation=allow_res,
        )
        selected = f_sel + c_sel
        omitted_items = f_omit + c_omit
        omitted_due_to_budget = f_ob + c_ob
        omitted_due_to_limit = f_ol + c_ol
        cands_min = [v for v in (f_min, c_min) if v is not None]
        min_budget_for_next = min(cands_min) if cands_min else None
    else:
        selected, omitted_items, omitted_due_to_budget, omitted_due_to_limit, min_budget_for_next = _select_with_budget_and_reservation(
            scored,
            limit=limit,
            max_chars=max_chars,
            measure_fn=_measure,
            has_explicit_layer=has_explicit_layer,
            has_query=has_q,
            allow_reservation=allow_res,
        )

    if selected and not target_ids:
        short_ids = _resolve_authorized_short_ids_for_subset(
            conn,
            graph_id,
            all_statuses,
            [str(it["knowledge_id"]) for it in selected],
            effective_rules=effective_rules,
        )
    auth_sup_ids: set[str] | None = None
    if card_mode and selected:
        raw_sup = {str(it.get("supersedes_id") or "") for it in selected if it.get("supersedes_id")}
        auth_sup_ids = _filter_authorized_supersedes_ids(conn, graph_id, raw_sup, effective_rules)

    payload = _fmt_payload(selected, auth_sup_ids)
    returned_chars = _compact_json_len(payload)
    while selected and returned_chars > max_chars:
        drop_pos = len(selected) - 1
        for pos in range(len(selected) - 1, 0, -1):
            if str(selected[pos]["kind"]) != "manual_correction":
                drop_pos = pos
                break
        dropped = selected.pop(drop_pos)
        omitted_items.append(dropped)
        omitted_due_to_budget += 1
        if min_budget_for_next is None or returned_chars < min_budget_for_next:
            min_budget_for_next = returned_chars
        payload = _fmt_payload(selected, auth_sup_ids)
        returned_chars = _compact_json_len(payload)

    omitted_total = omitted_due_to_budget + omitted_due_to_limit
    om_diag = _compute_omission_diagnostics(omitted_items)
    budget_info: dict[str, object] = {
        "mode": mode_name,
        "budget_basis": budget_basis,
        "max_chars": max_chars,
        "returned_chars": returned_chars,
        "matched_count": int(stats["matched_count"]),
        "returned_count": len(selected),
        "omitted_count": omitted_total,
        "omitted_due_to_budget": omitted_due_to_budget,
        "omitted_due_to_limit": omitted_due_to_limit,
        "excluded_by_ids_count": int(stats["excluded_by_ids_count"]),
        "omission_reason": _omission_reason(int(stats["matched_count"]), omitted_due_to_budget, omitted_due_to_limit),
        "budget_exceeded": omitted_total > 0,
        **om_diag,
    }
    if min_budget_for_next is not None:
        budget_info["min_budget_for_next_item"] = min_budget_for_next
    if formal_pool_capped or cand_pool_capped:
        budget_info["matched_count_is_lower_bound"] = True
        budget_info["candidate_pool_capped"] = True
    if formal_pool_capped:
        budget_info["formal_pool_capped"] = True
    return payload, budget_info


def recall_knowledge_compact_with_budget(
    conn: sqlite3.Connection,
    graph_id: str,
    topic: str | None = None,
    query: str | None = None,
    queries: list[str] | None = None,
    limit: int = 20,
    max_chars: int = 8000,
    effective_rules: ScopeRules | None = None,
    include_candidates: bool = False,
    candidates_only: bool = False,
    layers: list[str] | None = None,
    prefer_layer: str | None = None,
    exclude_ids: list[str] | None = None,
    target_ids: list[str] | None = None,
    aliases: dict[str, object] | None = None,
    explain: bool = False,
) -> tuple[dict[str, object], dict[str, object]]:
    """Expression-layer compact recall budgeted STRICTLY on final compact JSON length.

    Preserves 100% of title, content, conditions, exceptions, negation words, candidate/kind
    identity, layer, source attribution, block locator flag/prefix, and unverified limits.
    """
    return _recall_compact_or_cards(
        conn, graph_id,
        topic=topic, query=query, queries=queries,
        limit=limit, max_chars=max_chars, effective_rules=effective_rules,
        include_candidates=include_candidates, candidates_only=candidates_only,
        layers=layers, prefer_layer=prefer_layer,
        exclude_ids=exclude_ids, target_ids=target_ids,
        aliases=aliases, explain=explain, card_mode=False,
    )


def recall_knowledge_cards_with_budget(
    conn: sqlite3.Connection,
    graph_id: str,
    topic: str | None = None,
    query: str | None = None,
    queries: list[str] | None = None,
    limit: int = 20,
    max_chars: int = 2000,
    effective_rules: ScopeRules | None = None,
    include_candidates: bool = False,
    candidates_only: bool = False,
    layers: list[str] | None = None,
    prefer_layer: str | None = None,
    exclude_ids: list[str] | None = None,
    target_ids: list[str] | None = None,
    aliases: dict[str, object] | None = None,
    explain: bool = False,
) -> tuple[dict[str, object], dict[str, object]]:
    """L1 low-cost index cards budgeted STRICTLY on final JSON length (no body snippets)."""
    return _recall_compact_or_cards(
        conn, graph_id,
        topic=topic, query=query, queries=queries,
        limit=limit, max_chars=max_chars, effective_rules=effective_rules,
        include_candidates=include_candidates, candidates_only=candidates_only,
        layers=layers, prefer_layer=prefer_layer,
        exclude_ids=exclude_ids, target_ids=target_ids,
        aliases=aliases, explain=explain, card_mode=True,
    )


def _chunked_in_clause(col: str, values: list[str], *, negate: bool = False, chunk_size: int = 400) -> tuple[str, list[object]]:
    if not values:
        return "", []
    op = "NOT IN" if negate else "IN"
    joiner = " AND " if negate else " OR "
    parts: list[str] = []
    params: list[object] = []
    for i in range(0, len(values), chunk_size):
        ch = values[i : i + chunk_size]
        ph = ",".join("?" for _ in ch)
        parts.append(f"{col} {op} ({ph})")
        params.extend(ch)
    return f"({joiner.join(parts)})", params


def build_knowledge_catalog(
    conn: sqlite3.Connection,
    graph_id: str,
    *,
    max_chars: int = 1200,
    effective_rules: ScopeRules | None = None,
    include_candidates: bool = True,
    candidates_only: bool = False,
    topic: str | None = None,
    rules_changed: bool = False,
    max_topics: int = 24,
    max_corrections: int = 8,
    titles_per_topic: int = 2,
) -> dict[str, object]:
    """Build deterministic L0 minimal personal knowledge catalog purely via SQL aggregates.

    Guarantees:
    - ZERO `content` column fetched from SQLite.
    - ZERO Python full-table scan and ZERO N+1 queries (single GROUP BY + <=12 indexed LIMIT seeks).
    - ZERO LLM calls and ZERO persistent summary cache.
    - Strictly respects `candidates_only`, `topic`, live `effective_rules`, `withdrawn`/`isolated`/
      `superseded`/`stale`, multi-source partial revocation, `image_evidence`, and `manual_correction` protection.
    - Works on read-only SQLite connections.
    - Converges `budget.returned_chars` to exact final serialized JSON length AFTER all fields
      (including `rules_changed_rescan_recommended`) are populated; never pretends an oversized
      minimal skeleton fits inside `max_chars`.
    """
    src_pages = [
        str(r[0])
        for r in conn.execute("SELECT DISTINCT source_page FROM knowledge_sources WHERE graph_id = ?", (graph_id,)).fetchall()
    ]
    img_pages = [
        str(r[0])
        for r in conn.execute("SELECT DISTINCT source_page FROM image_evidence WHERE graph_id = ?", (graph_id,)).fetchall()
    ]
    all_pages = sorted({p for p in (*src_pages, *img_pages) if not is_dialogue_source(p)})
    cat_map: dict[str, tuple[str, str]] = {}
    for i in range(0, len(all_pages), 400):
        ch = all_pages[i : i + 400]
        ph = ",".join("?" for _ in ch)
        for pg, sc, st in conn.execute(
            f"SELECT page, scope_state, status FROM catalog_state WHERE graph_id = ? AND page IN ({ph})",
            (graph_id, *ch),
        ).fetchall():
            cat_map[str(pg)] = (str(sc), str(st))

    blocked_hard: list[str] = []
    blocked_read_failed: list[str] = []
    blocked_stale: list[str] = []
    for sp in src_pages:
        if is_dialogue_source(sp):
            if effective_rules is not None and classify_page(sp, effective_rules) == "exclude":
                blocked_hard.append(sp)
            continue
        if effective_rules is not None and classify_page(sp, effective_rules) not in DISTILLABLE_SCOPES:
            blocked_hard.append(sp)
            continue
        cm = cat_map.get(sp)
        if cm is None or cm[0] not in DISTILLABLE_SCOPES:
            blocked_hard.append(sp)
            continue
        if cm[1] == "read_failed":
            blocked_read_failed.append(sp)
        elif cm[1] == "stale":
            blocked_stale.append(sp)

    blocked_img_hard = sorted({
        imp for imp in img_pages
        if effective_rules is not None and classify_page(imp, effective_rules) not in DISTILL_ALLOWED_STATES
    })
    stale_img_kids = sorted({
        str(r[0])
        for r in conn.execute(
            "SELECT DISTINCT knowledge_id FROM image_evidence WHERE graph_id = ? AND evidence_status IN ('changed', 'missing')",
            (graph_id,),
        ).fetchall()
    })

    legacy_ai_cond = f"(ki.kind = 'ai_inference' AND ki.status = 'active' AND COALESCE(ki.unverified_notes_json, '') NOT LIKE '%{USER_APPROVAL_NOTE_MARKER}%')"
    has_legacy_ai = _has_legacy_unapproved_ai_rows(conn, graph_id)
    statuses = (("active", "candidate") if has_legacy_ai else ("candidate",)) if candidates_only else (("active", "candidate") if include_candidates else ("active",))
    st_ph = ",".join("?" for _ in statuses)
    where_clauses: list[str] = [
        "ki.graph_id = ?",
        f"ki.status IN ({st_ph})",
        "EXISTS (SELECT 1 FROM knowledge_sources ks0 WHERE ks0.knowledge_id = ki.knowledge_id AND ks0.graph_id = ki.graph_id)",
    ]
    if candidates_only and has_legacy_ai:
        where_clauses.append(f"(ki.status = 'candidate' OR {legacy_ai_cond})")
    elif not include_candidates and not candidates_only:
        where_clauses.append(f"NOT {legacy_ai_cond}")
    params: list[object] = [graph_id, *statuses]
    topic_filter = (topic or "").strip()
    if topic_filter:
        where_clauses.append("ki.topic = ?")
        params.append(topic_filter)

    if blocked_hard:
        sub_sql, sub_p = _chunked_in_clause("ks.source_page", blocked_hard)
        where_clauses.append(
            f"NOT EXISTS (SELECT 1 FROM knowledge_sources ks WHERE ks.knowledge_id = ki.knowledge_id AND ks.graph_id = ki.graph_id AND {sub_sql})"
        )
        params.extend(sub_p)
    if blocked_read_failed:
        sub_sql, sub_p = _chunked_in_clause("ks.source_page", blocked_read_failed)
        where_clauses.append(
            f"(ki.kind = 'manual_correction' OR NOT EXISTS (SELECT 1 FROM knowledge_sources ks WHERE ks.knowledge_id = ki.knowledge_id AND ks.graph_id = ki.graph_id AND {sub_sql}))"
        )
        params.extend(sub_p)
    if blocked_stale:
        sub_sql, sub_p = _chunked_in_clause("ks.source_page", blocked_stale)
        po_ph = ",".join("?" for _ in _PRIMARY_ONLY_EVIDENCE_SCOPES)
        role_vals = ("primary", *EVIDENCE_ROLES)
        role_ph = ",".join("?" for _ in role_vals)
        where_clauses.append(
            f"(ki.kind = 'manual_correction' OR NOT EXISTS ("
            f"SELECT 1 FROM knowledge_sources ks "
            f"LEFT JOIN catalog_state cs_s ON cs_s.graph_id = ks.graph_id AND cs_s.page = ks.source_page "
            f"WHERE ks.knowledge_id = ki.knowledge_id AND ks.graph_id = ki.graph_id AND {sub_sql} "
            f"AND NOT (ki.evidence_scope IN ({po_ph}) AND ks.role IN ({role_ph}) "
            f"AND ks.source_fingerprint != '' AND COALESCE(cs_s.primary_fingerprint, '') != '' "
            f"AND ks.source_fingerprint = cs_s.primary_fingerprint)"
            f"))"
        )
        params.extend(sub_p)
        params.extend(sorted(_PRIMARY_ONLY_EVIDENCE_SCOPES))
        params.extend(role_vals)
    if blocked_img_hard:
        sub_sql, sub_p = _chunked_in_clause("ie.source_page", blocked_img_hard)
        where_clauses.append(
            f"NOT EXISTS (SELECT 1 FROM image_evidence ie WHERE ie.knowledge_id = ki.knowledge_id AND ie.graph_id = ki.graph_id AND {sub_sql})"
        )
        params.extend(sub_p)
    if stale_img_kids:
        sub_sql, sub_p = _chunked_in_clause("ki.knowledge_id", stale_img_kids, negate=True)
        where_clauses.append(f"(ki.kind = 'manual_correction' OR {sub_sql})")
        params.extend(sub_p)

    where_sql = " AND ".join(where_clauses)

    # Query 1: single SQL GROUP BY computes both exact global counts AND top topics (no double scan!)
    all_topic_rows = conn.execute(
        f"""
        SELECT
            ki.topic,
            COALESCE(SUM(CASE WHEN ki.status = 'active' AND ki.kind != 'candidate' AND NOT {legacy_ai_cond} THEN 1 ELSE 0 END), 0) AS fc,
            COALESCE(SUM(CASE WHEN ki.status = 'candidate' OR {legacy_ai_cond} THEN 1 ELSE 0 END), 0) AS cc,
            COALESCE(SUM(CASE WHEN ki.status = 'active' AND ki.kind = 'manual_correction' THEN 1 ELSE 0 END), 0) AS mc,
            COALESCE(SUM(CASE WHEN {legacy_ai_cond} THEN 1 ELSE 0 END), 0) AS la
        FROM knowledge_items ki
        WHERE {where_sql}
        GROUP BY ki.topic
        ORDER BY mc DESC, (fc + cc) DESC, ki.topic ASC
        """,
        tuple(params),
    ).fetchall()
    formal_cnt = sum(int(r[1] or 0) for r in all_topic_rows)
    cand_cnt = sum(int(r[2] or 0) for r in all_topic_rows)
    corr_cnt = sum(int(r[3] or 0) for r in all_topic_rows)
    legacy_ai_cnt = sum(int(r[4] or 0) for r in all_topic_rows)
    total_cnt = formal_cnt + cand_cnt
    topic_cnt = len(all_topic_rows)
    topic_rows = all_topic_rows[: max(1, max_topics)]

    # Query 2: small highlight list of active manual corrections (indexed on kind/status, NO content!)
    corr_rows = (
        conn.execute(
            f"""
            SELECT ki.knowledge_id, ki.topic, ki.title
            FROM knowledge_items ki
            WHERE {where_sql} AND ki.status = 'active' AND ki.kind = 'manual_correction'
            ORDER BY ki.updated_at DESC, ki.created_at DESC, ki.knowledge_id ASC
            LIMIT ?
            """,
            (*params, max(0, max_corrections)),
        ).fetchall()
        if (corr_cnt > 0 and max_corrections > 0)
        else []
    )

    # Query 3: 1-2 short representative titles per top topic (<=12 indexed LIMIT lookups; avoids 100k window sort!)
    sample_titles_by_topic: dict[str, list[str]] = {}
    top_names = [str(r[0]) for r in topic_rows[: min(len(topic_rows), 12)]]
    if top_names and titles_per_topic > 0:
        for tp_name in top_names:
            t_rows = conn.execute(
                f"""
                SELECT ki.title
                FROM knowledge_items ki
                WHERE {where_sql} AND ki.topic = ?
                LIMIT ?
                """,
                (*params, tp_name, titles_per_topic),
            ).fetchall()
            if t_rows:
                sample_titles_by_topic[tp_name] = [str(tr[0])[:28] for tr in t_rows]

    corr_short = _resolve_authorized_short_ids_for_subset(
        conn,
        graph_id,
        list(statuses),
        [str(r[0]) for r in corr_rows],
        effective_rules=effective_rules,
    ) if corr_rows else {}

    def _ser(obj: dict[str, object]) -> str:
        return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))

    def _build_doc(
        sel_topics: list[dict[str, object]],
        sel_corrs: list[dict[str, object]],
        *,
        exceeded: bool = False,
        min_empty: int | None = None,
    ) -> dict[str, object]:
        om_t = max(0, topic_cnt - len(sel_topics))
        om_c = max(0, corr_cnt - len(sel_corrs))
        counts_obj: dict[str, int] = {
            "total": total_cnt,
            "formal": formal_cnt,
            "candidate": cand_cnt,
            "correction": corr_cnt,
            "topics": topic_cnt,
        }
        if legacy_ai_cnt > 0:
            counts_obj["legacy_unapproved_ai"] = legacy_ai_cnt
        payload_chars = len(_ser({"counts": counts_obj, "topics": sel_topics, "corrections": sel_corrs}))
        b_obj: dict[str, object] = {
            "budget_basis": "chars_not_exact_tokens",
            "max_chars": max_chars,
            "returned_chars": 0,
            "payload_chars": payload_chars,
            "omitted_topics": om_t,
            "omitted_corrections": om_c,
            "rules_changed_rescan_recommended": bool(rules_changed),
        }
        if exceeded:
            b_obj["budget_exceeded"] = True
            b_obj["omission_reason"] = "budget_too_small"
        if min_empty is not None:
            b_obj["min_budget_for_empty"] = min_empty
        doc_out: dict[str, object] = {
            "ok": True,
            "mode": "catalog",
            "role": "catalog_hint_not_fact",
            "counts": counts_obj,
            "topics": sel_topics,
            "corrections": sel_corrs,
            "budget": b_obj,
        }
        if topic_filter:
            doc_out["topic"] = topic_filter
        if candidates_only:
            doc_out["scope"] = "candidates_only"
        elif not include_candidates:
            doc_out["scope"] = "formal_only"
        return doc_out

    def _finalize(doc_out: dict[str, object]) -> int:
        # Fixed-point convergence guarantees returned_chars == exact final CLI JSON length!
        prev = -1
        cur = 0
        for _ in range(5):
            doc_out["budget"]["returned_chars"] = cur  # type: ignore[index]
            cur = len(_ser(doc_out))
            if cur == prev:
                break
            prev = cur
        doc_out["budget"]["returned_chars"] = cur  # type: ignore[index]
        return len(_ser(doc_out))

    # Measure exact minimal NORMAL empty catalog length first (WITHOUT overflow diagnostic fields!).
    # Passing `max_chars == min_budget_for_empty` is guaranteed to return a normal non-exceeded empty catalog.
    empty_doc = _build_doc([], [])
    empty_len = _finalize(empty_doc)
    if max_chars < empty_len:
        over_doc = _build_doc([], [], exceeded=True, min_empty=empty_len)
        _finalize(over_doc)
        return over_doc

    def _doc_len(doc: dict[str, object]) -> int:
        return _finalize(doc)

    sel_topics: list[dict[str, object]] = []
    sel_corrs: list[dict[str, object]] = []

    # Prioritize active manual_correction highlights first, then top topics, then representative titles
    for kid, tp, tt in corr_rows:
        entry = {"id": corr_short.get(str(kid), str(kid)[:8]), "tp": str(tp), "t": str(tt)[:36]}
        trial = _build_doc(sel_topics, [*sel_corrs, entry])
        if _doc_len(trial) <= max_chars:
            sel_corrs.append(entry)
        else:
            break

    show_cand_col = include_candidates or candidates_only
    for tp, fc, cc, mc, _la in topic_rows:
        t_entry: dict[str, object] = {"tp": str(tp)}
        if not candidates_only:
            t_entry["f"] = int(fc)
        if show_cand_col and int(cc) > 0:
            t_entry["c"] = int(cc)
        if int(mc) > 0:
            t_entry["mc"] = int(mc)
        trial = _build_doc([*sel_topics, t_entry], sel_corrs)
        if _doc_len(trial) <= max_chars:
            sel_topics.append(t_entry)
        else:
            break

    # Attach 1-2 short sample titles per top topic only while within char budget
    for t_entry in sel_topics:
        samples = sample_titles_by_topic.get(str(t_entry["tp"]), [])
        if not samples:
            continue
        kept_s: list[str] = []
        for s_title in samples:
            t_entry["ex"] = [*kept_s, s_title]
            if _doc_len(_build_doc(sel_topics, sel_corrs)) <= max_chars:
                kept_s.append(s_title)
            else:
                if kept_s:
                    t_entry["ex"] = kept_s
                else:
                    t_entry.pop("ex", None)
                break

    final_doc = _build_doc(sel_topics, sel_corrs)
    exact_len = _finalize(final_doc)
    if exact_len > max_chars:
        final_doc["budget"]["budget_exceeded"] = True  # type: ignore[index]
        _finalize(final_doc)
    return final_doc


def recall_active_knowledge(
    conn: sqlite3.Connection,
    graph_id: str,
    topic: str | None = None,
    query: str | None = None,
    queries: list[str] | None = None,
    limit: int = 20,
    max_chars: int = 8000,
) -> list[dict[str, object]]:
    items, _ = recall_active_knowledge_with_budget(
        conn, graph_id, topic=topic, query=query, queries=queries, limit=limit, max_chars=max_chars
    )
    return items
