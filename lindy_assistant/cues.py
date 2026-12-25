"""P1-B sparse retrieval cues & backward-compatible scoped query aliases (stdlib only).

Core governance rules:
- Three strictly separated cue kinds:
  - `alias`: equivalent synonym / abbreviation / English counterpart (direct retrieval expansion).
  - `phenomenon_cue`: natural-language symptom / question (lower-weight candidate recall ONLY).
  - `confusable`: easily confused distinct concept (NEVER indexed as positive synonym; contrast hint ONLY).
- Cues NEVER alter fact content, evidence, credibility, or `knowledge_items.revision`.
- Cues carry their own `fact_hash` (excludes timestamps) and optimistic `cue_rev`.
- Substantive edits to the parent fact mark active cues `stale` (timestamp-only touches keep them active).
- Withdrawn/isolated parent items NEVER expose cues in retrieval or FTS5.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from datetime import datetime, timezone

from pathlib import Path

from .backup import _scan_text_for_secrets
from .scope import ScopeRules
from .store import inspect_cue_meta_health

CUE_KINDS = ("alias", "phenomenon_cue", "confusable")
MAX_CUE_LEN = 120
MAX_CUES_PER_KIND = 12
CUE_META_UNAVAILABLE_ERR = "cue_meta_unavailable_restore_from_backup"


class CueMetaUnavailableError(RuntimeError):
    """Raised when `knowledge_cue_meta` is missing or corrupted on an initialized v11 DB."""

# Small domain-neutral stopword filter rejecting empty/ultra-generic retrieval noise.
_GENERIC_STOPWORDS = frozenset({
    "这个", "那个", "问题", "方法", "情况", "什么", "怎么", "如何", "为什么",
    "可以", "不是", "没有", "经验", "知识", "笔记", "内容", "总结", "注意",
    "the", "and", "for", "with", "that", "this", "what", "how", "why", "note", "notes",
})

_SPACE_RE = re.compile(r"\s+")
_EDGE_PUNCT = " \t\r\n.,;:!?\"'()[]{}、，。；：！？（）【】《》“”‘’"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def compute_fact_hash(title: str, content: str, conditions_json: str, exceptions_json: str) -> str:
    """Stable hash of substantive fact fields (deliberately excludes timestamps & metadata)."""
    raw = f"{title or ''}\n{content or ''}\n{conditions_json or '[]'}\n{exceptions_json or '[]'}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def normalize_cue_text(text: str) -> tuple[str, str]:
    """Return `(cleaned_display_text, normalized_dedup_key)`."""
    cleaned = _SPACE_RE.sub(" ", (text or "").strip()).strip(_EDGE_PUNCT)
    norm = cleaned.lower()
    return cleaned, norm


def _validate_and_dedup_cues(raw_list: list[str] | None, cue_kind: str) -> tuple[bool, list[tuple[str, str]], list[str]]:
    """Validate, filter noise/secrets, and deduplicate cues for one kind.

    Returns `(ok, accepted_pairs, rejected_reasons)`.
    """
    if raw_list is None:
        return True, [], []
    accepted: list[tuple[str, str]] = []
    seen: set[str] = set()
    rejected: list[str] = []
    for raw in raw_list:
        cleaned, norm = normalize_cue_text(str(raw))
        if not cleaned or len(norm) < 2:
            rejected.append(f"cue_too_short:{cue_kind}")
            continue
        if len(cleaned) > MAX_CUE_LEN:
            rejected.append(f"cue_too_long:{cue_kind}:{len(cleaned)}")
            continue
        if norm in _GENERIC_STOPWORDS:
            rejected.append(f"cue_too_generic:{cue_kind}:{cleaned}")
            continue
        if _scan_text_for_secrets(cleaned):
            return False, [], [f"cue_contains_secret_like_content:{cue_kind}"]
        if norm in seen:
            continue
        seen.add(norm)
        accepted.append((cleaned, norm))
    if len(accepted) > MAX_CUES_PER_KIND:
        return False, [], [f"cue_limit_exceeded:{cue_kind}:{len(accepted)}>{MAX_CUES_PER_KIND}"]
    return True, accepted, rejected


def get_current_cue_rev_safe(conn: sqlite3.Connection, graph_id: str, knowledge_id: str) -> tuple[bool, int | None, str]:
    """Return `(healthy, cue_rev_or_None, reason)` without fabricating 0 when `knowledge_cue_meta` is lost."""
    healthy, h_reason = inspect_cue_meta_health(conn)
    if not healthy:
        return False, None, h_reason
    meta_rev = 0
    row_rev = 0
    try:
        mrow = conn.execute(
            "SELECT cue_rev FROM knowledge_cue_meta WHERE graph_id = ? AND knowledge_id = ?",
            (graph_id, knowledge_id),
        ).fetchone()
        if mrow and mrow[0] is not None:
            meta_rev = int(mrow[0])
        if conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'knowledge_cues'"
        ).fetchone() is not None:
            row = conn.execute(
                "SELECT COALESCE(MAX(cue_rev), 0) FROM knowledge_cues WHERE graph_id = ? AND knowledge_id = ?",
                (graph_id, knowledge_id),
            ).fetchone()
            if row and row[0] is not None:
                row_rev = int(row[0])
    except sqlite3.DatabaseError:
        return False, None, CUE_META_UNAVAILABLE_ERR
    return True, max(meta_rev, row_rev), "ok"


def get_current_cue_rev(conn: sqlite3.Connection, graph_id: str, knowledge_id: str) -> int:
    """Return monotonic cue_rev; raises `CueMetaUnavailableError` if `knowledge_cue_meta` is missing/corrupt."""
    ok, rev, reason = get_current_cue_rev_safe(conn, graph_id, knowledge_id)
    if not ok or rev is None:
        raise CueMetaUnavailableError(reason)
    return rev


def set_knowledge_cues(
    conn: sqlite3.Connection,
    graph_id: str,
    knowledge_id: str,
    *,
    aliases: list[str] | None = None,
    phenomenon_cues: list[str] | None = None,
    confusables: list[str] | None = None,
    expected_cue_rev: int | None = None,
    agent: str = "unknown",
    knowledge_dir: Path | None = None,
    effective_rules: ScopeRules | None = None,
    commit: bool = True,
) -> tuple[bool, dict[str, object]]:
    """Replace specified cue kinds for an accessible knowledge item WITHOUT touching fact revision.

    Reuses `check_knowledge_visibility()` as the single authoritative permission/state gate:
    - Blocks withdrawn, isolated, superseded, cross-graph, and dynamically revoked sources
      (even before `scan` has run!) with neutral error codes.
    - Blocks writing fresh active cues onto non-correction stale/read_failed/image-unverified items.
    - Persists monotonic `cue_rev` in `knowledge_cue_meta` even after clearing all cues (`[]`).
    """
    kid = (knowledge_id or "").strip()
    if len(kid) != 36 or kid.count("-") != 4:
        return False, {"error": "cue_requires_full_knowledge_id"}

    if aliases is None and phenomenon_cues is None and confusables is None:
        return False, {"error": "no_cue_changes_provided"}

    kind_inputs = {
        "alias": aliases,
        "phenomenon_cue": phenomenon_cues,
        "confusable": confusables,
    }
    validated: dict[str, list[tuple[str, str]]] = {}
    all_rejected: list[str] = []
    for ckind, raw_list in kind_inputs.items():
        if raw_list is None:
            continue
        ok, pairs, rej = _validate_and_dedup_cues(raw_list, ckind)
        if not ok:
            return False, {"error": rej[0] if rej else "invalid_cue"}
        validated[ckind] = pairs
        all_rejected.extend(rej)

    from .knowledge import check_knowledge_visibility
    caller_in_tx = conn.in_transaction
    if commit and not caller_in_tx:
        conn.execute("BEGIN IMMEDIATE")
    try:
        vis_ok, vis_reason, kmeta = check_knowledge_visibility(
            conn,
            graph_id,
            kid,
            knowledge_dir=knowledge_dir,
            effective_rules=effective_rules,
            require_fresh_sources=True,
            allow_superseded=False,
            allow_stale_status=False,
        )
        if not vis_ok or kmeta is None:
            if commit and not caller_in_tx:
                conn.rollback()
            return False, {"error": vis_reason}

        cm_ok, cur_cue_rev, cm_err = get_current_cue_rev_safe(conn, graph_id, kid)
        if not cm_ok or cur_cue_rev is None:
            if commit and not caller_in_tx:
                conn.rollback()
            return False, {"error": cm_err}
        if expected_cue_rev is not None and int(expected_cue_rev) != cur_cue_rev:
            if commit and not caller_in_tx:
                conn.rollback()
            return False, {"error": f"cue_rev_conflict:expected={expected_cue_rev}:actual={cur_cue_rev}"}
        if cur_cue_rev > 0 and expected_cue_rev is None:
            if commit and not caller_in_tx:
                conn.rollback()
            return False, {"error": f"expected_cue_rev_required:actual={cur_cue_rev}"}

        new_cue_rev = cur_cue_rev + 1
        fhash = compute_fact_hash(
            str(kmeta["title"]),
            str(kmeta["content"]),
            str(kmeta["conditions_json"]),
            str(kmeta["exceptions_json"]),
        )
        now_ts = _now_iso()
        agent_tag = (agent or "unknown").strip() or "unknown"

        for ckind, pairs in validated.items():
            conn.execute(
                "DELETE FROM knowledge_cues WHERE graph_id = ? AND knowledge_id = ? AND cue_kind = ?",
                (graph_id, kid, ckind),
            )
            for disp_txt, norm_txt in pairs:
                conn.execute(
                    """
                    INSERT INTO knowledge_cues
                        (cue_id, knowledge_id, graph_id, cue_kind, cue_text, cue_norm, fact_hash, status, created_at, created_by, cue_rev)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)
                    """,
                    (str(uuid.uuid4()), kid, graph_id, ckind, disp_txt, norm_txt, fhash, now_ts, agent_tag, new_cue_rev),
                )

        # Persist monotonic cue_rev independently of whether any cues remain!
        conn.execute(
            """
            INSERT INTO knowledge_cue_meta (knowledge_id, graph_id, cue_rev, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(knowledge_id) DO UPDATE SET
                cue_rev = excluded.cue_rev,
                updated_at = excluded.updated_at
            """,
            (kid, graph_id, new_cue_rev, now_ts),
        )

        from .search_index import sync_fts_for_id
        sync_fts_for_id(conn, kid, commit=False)
        if commit and not caller_in_tx:
            conn.commit()
    except Exception:
        if commit and not caller_in_tx and conn.in_transaction:
            conn.rollback()
        raise

    return True, {
        "knowledge_id": kid,
        "cue_rev": new_cue_rev,
        "fact_hash": fhash,
        "updated_kinds": {k: len(v) for k, v in validated.items()},
        "rejected": all_rejected,
    }


def mark_cues_stale_if_fact_changed(
    conn: sqlite3.Connection,
    graph_id: str,
    knowledge_id: str,
    new_fact_hash: str,
) -> int:
    """Mark active cues stale when substantive fact fields changed (timestamp touches leave them active)."""
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'knowledge_cues'"
    ).fetchone() is None:
        return 0
    cur = conn.execute(
        """
        UPDATE knowledge_cues
        SET status = 'stale'
        WHERE graph_id = ? AND knowledge_id = ? AND status = 'active' AND fact_hash != ?
        """,
        (graph_id, knowledge_id, new_fact_hash),
    )
    return int(cur.rowcount or 0)


def snapshot_active_cue_count(conn: sqlite3.Connection, graph_id: str, knowledge_id: str | None) -> int:
    """Return active cue count for a target ID prior to revision (read-only helper)."""
    if not knowledge_id or len(knowledge_id) != 36:
        return 0
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'knowledge_cues'"
    ).fetchone() is None:
        return 0
    row = conn.execute(
        "SELECT COUNT(*) FROM knowledge_cues WHERE graph_id = ? AND knowledge_id = ? AND status = 'active'",
        (graph_id, knowledge_id),
    ).fetchone()
    return int(row[0] or 0) if row else 0


def summarize_stale_cues(conn: sqlite3.Connection, graph_id: str, knowledge_id: str, prev_active_count: int) -> dict[str, object] | None:
    """Report newly invalidated cues after a substantive revision without reviving stale entries."""
    if prev_active_count <= 0 or not knowledge_id or len(knowledge_id) != 36:
        return None
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'knowledge_cues'"
    ).fetchone() is None:
        return None
    cur_active = snapshot_active_cue_count(conn, graph_id, knowledge_id)
    newly_stale = max(0, prev_active_count - cur_active)
    if newly_stale <= 0:
        return None
    return {
        "stale_count": newly_stale,
        "knowledge_id": knowledge_id,
        "cue_refresh_recommended": True,
        "note": "Substantive revision invalidated existing active cues; review with cue-list --include-stale and refresh via cue-set if needed.",
    }


def list_knowledge_cues_checked(
    conn: sqlite3.Connection,
    graph_id: str,
    knowledge_id: str,
    *,
    include_stale: bool = False,
    knowledge_dir: Path | None = None,
    effective_rules: ScopeRules | None = None,
) -> tuple[bool, str, list[dict[str, object]]]:
    """Authoritative permission-checked cue listing.

    - `withdrawn`, `isolated`, cross-graph, and rule-revoked (`exclude`/`catalog_only`/`reference`)
      targets are ALWAYS blocked even when `include_stale=True` (never leaks cues/creators/revs!).
    - `include_stale=True` only widens historical visibility for STILL-AUTHORIZED items whose
      source is `stale`/`read_failed`/image-changed or whose status is `superseded`/`stale`.
    """
    from .knowledge import check_knowledge_visibility
    vis_ok, vis_reason, _ = check_knowledge_visibility(
        conn,
        graph_id,
        knowledge_id,
        knowledge_dir=knowledge_dir,
        effective_rules=effective_rules,
        require_fresh_sources=not include_stale,
        allow_superseded=include_stale,
        allow_stale_status=include_stale,
    )
    if not vis_ok:
        return False, vis_reason, []
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'knowledge_cues'"
    ).fetchone() is None:
        return True, "ok", []
    statuses = ("active", "stale") if include_stale else ("active",)
    ph = ",".join("?" for _ in statuses)
    rows = conn.execute(
        f"""
        SELECT cue_id, cue_kind, cue_text, cue_norm, fact_hash, status, created_at, created_by, cue_rev
        FROM knowledge_cues
        WHERE graph_id = ? AND knowledge_id = ? AND status IN ({ph})
        ORDER BY CASE cue_kind WHEN 'alias' THEN 0 WHEN 'phenomenon_cue' THEN 1 ELSE 2 END, cue_text
        """,
        (graph_id, knowledge_id, *statuses),
    ).fetchall()
    return True, "ok", [
        {
            "cue_id": str(r[0]),
            "cue_kind": str(r[1]),
            "cue_text": str(r[2]),
            "cue_norm": str(r[3]),
            "fact_hash": str(r[4]),
            "status": str(r[5]),
            "created_at": str(r[6]),
            "created_by": str(r[7]),
            "cue_rev": int(r[8]),
        }
        for r in rows
    ]


def list_knowledge_cues(
    conn: sqlite3.Connection,
    graph_id: str,
    knowledge_id: str,
    *,
    include_stale: bool = False,
    knowledge_dir: Path | None = None,
    effective_rules: ScopeRules | None = None,
) -> list[dict[str, object]]:
    """Permission-checked cue listing (returns [] for withdrawn/isolated/revoked targets)."""
    ok, _reason, cues = list_knowledge_cues_checked(
        conn,
        graph_id,
        knowledge_id,
        include_stale=include_stale,
        knowledge_dir=knowledge_dir,
        effective_rules=effective_rules,
    )
    return cues if ok else []


def batch_fetch_active_cues(
    conn: sqlite3.Connection,
    graph_id: str,
    target_kids: set[str] | None = None,
) -> dict[str, dict[str, list[str]]]:
    """INTERNAL batch helper: return `{knowledge_id: {'alias': [...], 'phenomenon_cue': [...], 'confusable': [...]}}`.

    Permission contract: intentionally does NOT read rule files per row; callers MUST pre-filter
    `target_kids` (and/or returned hits) with live effective rules before exposing any data.
    """
    out: dict[str, dict[str, list[str]]] = {}
    try:
        if target_kids is not None:
            if not target_kids:
                return out
            kid_list = sorted(target_kids)
            for i in range(0, len(kid_list), 500):
                ch = kid_list[i : i + 500]
                ph = ",".join("?" for _ in ch)
                for kid, ckind, ctext in conn.execute(
                    f"""
                    SELECT knowledge_id, cue_kind, cue_text
                    FROM knowledge_cues
                    WHERE graph_id = ? AND status = 'active' AND knowledge_id IN ({ph})
                    ORDER BY knowledge_id, cue_kind, cue_text
                    """,
                    (graph_id, *ch),
                ).fetchall():
                    out.setdefault(str(kid), {}).setdefault(str(ckind), []).append(str(ctext))
        else:
            for kid, ckind, ctext in conn.execute(
                """
                SELECT knowledge_id, cue_kind, cue_text
                FROM knowledge_cues
                WHERE graph_id = ? AND status = 'active'
                ORDER BY knowledge_id, cue_kind, cue_text
                """,
                (graph_id,),
            ).fetchall():
                out.setdefault(str(kid), {}).setdefault(str(ckind), []).append(str(ctext))
    except sqlite3.OperationalError:
        return {}
    return out


def resolve_scoped_aliases(
    raw_aliases: dict[str, object] | None,
    *,
    topic: str | None = None,
) -> dict[str, list[str]]:
    """Flatten legacy flat OR scoped `query_aliases` into a single-hop `{term: [synonyms]}` map.

    Formats accepted (no recursion, no transitive chaining):
    - Legacy flat: `{"缓酵": ["冷藏发酵"]}`
    - Scoped:      `{"模型": {"global": [], "topics": {"编程": ["数据模型"], "心理": ["认知模型"]}}}`
    When `topic` is None, scoped entries contribute ONLY their `global` list (prevents cross-domain mix).
    """
    if not raw_aliases or not isinstance(raw_aliases, dict):
        return {}
    t_key = (topic or "").strip().lower()
    out: dict[str, list[str]] = {}
    for k, v in raw_aliases.items():
        key = str(k).strip()
        if not key:
            continue
        vals: list[str] = []
        if isinstance(v, list):
            vals = [str(x).strip() for x in v if isinstance(x, str) and str(x).strip()]
        elif isinstance(v, dict):
            g_list = v.get("global")
            if isinstance(g_list, list):
                vals.extend(str(x).strip() for x in g_list if isinstance(x, str) and str(x).strip())
            if t_key:
                t_map = v.get("topics")
                if isinstance(t_map, dict):
                    for tk, tv in t_map.items():
                        tk_l = str(tk).strip().lower()
                        if tk_l and (tk_l == t_key or t_key.startswith(tk_l + "-") or t_key.startswith(tk_l + "/")):
                            if isinstance(tv, list):
                                vals.extend(str(x).strip() for x in tv if isinstance(x, str) and str(x).strip())
        dedup = [x for x in dict.fromkeys(vals) if x.lower() != key.lower()]
        if dedup:
            out[key] = dedup
    return out
