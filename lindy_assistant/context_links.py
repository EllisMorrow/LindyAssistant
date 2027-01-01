"""On-demand contextual retrieval, cross-source concept links, priority prefs & brief domain maps.

Design invariants (v0.11.0):
- Pure Python 3.10+ stdlib; ZERO new dependencies, ZERO DB schema bump (stays on schema v11).
- Strictly opt-in (`--with-context`, `--brief`): zero extra token cost on normal `recall` or visual reads.
- Strict live permission filtering on EVERY neighbor, parent block, concept link, priority signal & map entry:
  `exclude` and `catalog_only` bodies/titles/counts NEVER leak through links, hubs, or hints.
- Domain-neutral & editor-neutral: zero hardcoded trading terms, personal emojis, filenames, or hub names.
  Supports Logseq/Tine (`parent_line_no` + block tags/markers), Markdown (`heading_path` + block/item signals),
  and linkless/dialogue-only stores (`item_priorities` + explicit `concept_links`).
- Clean semantic separation: explicit `concept_links` live in `<data_root>/concept_links/<graph_id>.json`
  (backed up/restored with `backup.py`, refuses silent overwrite on corrupt/mismatched JSON).
"""
from __future__ import annotations

import json
import math
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .backup import _scan_text_for_secrets
from .fsutil import atomic_write_json, file_lock
from .paths import StoragePaths
from .relation_index import open_relation_db, relation_db_path, resolve_target_in_index
from .scope import ScopeRules, can_read_body, classify_page

CONCEPT_ROLES = frozenset({
    "background",
    "premise",
    "supplement",
    "verify",
    "limit",
    "counterexample",
    "correction",
    "case",
    "related",
})

_INVERSE_ROLE_VIEWS: dict[str, str] = {
    "background": "background_of",
    "premise": "premise_of",
    "supplement": "supplement_of",
    "verify": "verifies_from",
    "limit": "limit_of",
    "counterexample": "counterexample_of",
    "correction": "correction_of",
    "case": "case_of",
    "related": "related",
}

CONCEPT_BASES = frozenset({
    "user_confirmed",
    "explicit_ref",
    "case_evidence",
    "ai_candidate",
})

DEFAULT_MAX_NEIGHBORS = 5
DEFAULT_MAX_CONTEXT_CHARS = 1600
DEFAULT_MAX_PRIORITY_BOOST = 1.0
DEFAULT_INHERIT_PARENT_WEIGHT = 0.2
DEFAULT_MIN_HUB_THRESHOLD = 30
DEFAULT_MAX_HUB_THRESHOLD = 120
DEFAULT_SMALL_PAGE_MAX_BLOCKS = 40
DEFAULT_SMALL_PAGE_MAX_OUT_REFS = 8

_BOOK_TITLE_RE = re.compile(r"《([^《》\n]{2,40})》")
_WIKILINK_RE = re.compile(r"\[\[([^\[\]|#\n]{2,60})(?:[|#][^\[\]\n]*)?\]\]")
_SAFE_GRAPH_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_SENTENCE_SPLIT_RE = re.compile(r"[。！？；;\n]+")
_DIALOGUE_SOURCE = "__dialogue__"


@dataclass(frozen=True)
class PriorityPrefs:
    """Optional user-configured importance markers & generic hub settings (domain-neutral defaults)."""

    markers: dict[str, float] = field(default_factory=dict)
    item_priorities: dict[str, float] = field(default_factory=dict)
    review_only_tags: tuple[str, ...] = ()
    inherit_parent_weight: float = DEFAULT_INHERIT_PARENT_WEIGHT
    max_boost: float = DEFAULT_MAX_PRIORITY_BOOST
    # 0 means adaptive threshold based on vault page count: clamp(30, 120, int(sqrt(pages) * 1.1)).
    hub_degree_threshold: int = 0
    exclude_title_prefixes: tuple[str, ...] = ()

    @property
    def enabled(self) -> bool:
        return bool(self.markers or self.item_priorities or self.review_only_tags)


def load_priority_prefs(paths: StoragePaths) -> PriorityPrefs:
    """Load optional `priority_prefs` from `<data_root>/config.json`; safe empty defaults on absence/error."""
    if not paths.config_file.exists():
        return PriorityPrefs()
    try:
        raw = json.loads(paths.config_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return PriorityPrefs()
    if not isinstance(raw, dict):
        return PriorityPrefs()
    pp = raw.get("priority_prefs")
    if not isinstance(pp, dict):
        return PriorityPrefs()

    markers: dict[str, float] = {}
    raw_markers = pp.get("markers")
    if isinstance(raw_markers, dict):
        for k, v in raw_markers.items():
            ks = str(k).strip()
            if not ks or ks.startswith("<"):
                continue
            try:
                fv = float(v)
            except (TypeError, ValueError):
                continue
            if fv > 0:
                markers[ks] = fv

    item_priorities: dict[str, float] = {}
    raw_ip = pp.get("item_priorities")
    if isinstance(raw_ip, dict):
        for k, v in raw_ip.items():
            ks = str(k).strip().lower()
            if not ks or ks.startswith("<") or len(ks) < 8:
                continue
            try:
                fv = float(v)
            except (TypeError, ValueError):
                continue
            if fv > 0:
                item_priorities[ks] = fv

    review_tags: list[str] = []
    raw_rt = pp.get("review_only_tags")
    if isinstance(raw_rt, list):
        for t in raw_rt:
            ts = str(t).strip()
            if ts and not ts.startswith("<"):
                review_tags.append(ts)

    excl_pfx: list[str] = []
    raw_ep = pp.get("exclude_title_prefixes")
    if isinstance(raw_ep, list):
        for p in raw_ep:
            ps = str(p).strip()
            if ps and not ps.startswith("<"):
                excl_pfx.append(ps)

    try:
        inherit_pw = max(0.0, min(0.5, float(pp.get("inherit_parent_weight", DEFAULT_INHERIT_PARENT_WEIGHT))))
    except (TypeError, ValueError):
        inherit_pw = DEFAULT_INHERIT_PARENT_WEIGHT

    try:
        max_boost = max(0.0, min(3.0, float(pp.get("max_boost", DEFAULT_MAX_PRIORITY_BOOST))))
    except (TypeError, ValueError):
        max_boost = DEFAULT_MAX_PRIORITY_BOOST

    raw_ht = pp.get("hub_degree_threshold", 0)
    try:
        hub_thr = int(raw_ht)
        hub_thr = 0 if hub_thr <= 0 else max(5, hub_thr)
    except (TypeError, ValueError):
        hub_thr = 0

    return PriorityPrefs(
        markers=markers,
        item_priorities=item_priorities,
        review_only_tags=tuple(review_tags),
        inherit_parent_weight=inherit_pw,
        max_boost=max_boost,
        hub_degree_threshold=hub_thr,
        exclude_title_prefixes=tuple(excl_pfx),
    )


def _best_marker_in_text(text: str, markers: dict[str, float], max_boost: float) -> tuple[float, str]:
    if not text or not markers:
        return 0.0, ""
    best_boost = 0.0
    best_marker = ""
    for mk, val in sorted(markers.items(), key=lambda kv: (-len(kv[0]), -kv[1])):
        if mk in text:
            clamped = min(max_boost, max(0.0, float(val)))
            if clamped > best_boost:
                best_boost = clamped
                best_marker = mk
                break
    return best_boost, best_marker


def compute_priority_adjustment(
    title: str,
    prefs: PriorityPrefs,
    *,
    item_id: str = "",
    tags: list[str] | None = None,
    block_prefix: str = "",
    parent_prefix: str = "",
) -> tuple[float, str, bool]:
    """Compute bounded, explainable `(importance_boost, source_reason, review_tag_present)`.

    Strict provenance priority (never scans arbitrary body prose or unrelated page text):
    1. Explicit `item_priorities` (user-configured per-item ID, works for dialogue & any editor).
    2. Direct markers on `title`, authorized block `tags`, or leading authorized `block_prefix`.
    3. Direct immediate `parent_prefix` marker only when `inherit_parent_weight > 0`
       (heavily damped; never treated as equal to a direct marker).
    Review-only tags NEVER reduce importance.
    """
    if not prefs.enabled:
        return 0.0, "", False

    best_boost = 0.0
    reason = ""

    # 1. Explicit item-level user priority
    iid = (item_id or "").strip().lower()
    if iid and prefs.item_priorities:
        val = prefs.item_priorities.get(iid)
        if val is None and len(iid) >= 8:
            val = prefs.item_priorities.get(iid[:8])
        if val is not None and val > 0:
            best_boost = min(prefs.max_boost, float(val))
            reason = f"item:{iid[:8]}"

    # 2. Direct marker on title / block tags / leading source block text
    tag_list = [str(t) for t in (tags or []) if t]
    direct_surfaces = [
        ("title", title or ""),
        ("tag", " ".join(tag_list)),
        ("source_block", (block_prefix or "")[:96]),
    ]
    for src_name, surf in direct_surfaces:
        if not surf:
            continue
        b_val, b_mk = _best_marker_in_text(surf, prefs.markers, prefs.max_boost)
        if b_val > best_boost:
            best_boost = b_val
            reason = f"{src_name}:{b_mk}"

    # 3. Optional damped immediate parent block marker (never whole-page inheritance)
    if best_boost == 0.0 and prefs.inherit_parent_weight > 0 and parent_prefix:
        p_cap = prefs.max_boost * prefs.inherit_parent_weight
        p_val, p_mk = _best_marker_in_text(parent_prefix[:64], prefs.markers, prefs.max_boost)
        if p_val > 0:
            best_boost = min(p_cap, p_val * prefs.inherit_parent_weight)
            reason = f"parent_block:{p_mk}"

    rev_surface = " ".join([title or "", *tag_list, (block_prefix or "")[:96]])
    review_present = any(rt in rev_surface for rt in prefs.review_only_tags)
    return round(best_boost, 4), reason, review_present


def batch_load_priority_signals(
    conn: sqlite3.Connection,
    paths: StoragePaths,
    graph_id: str,
    full_ids: list[str],
    effective_rules: ScopeRules | None,
    prefs: PriorityPrefs,
) -> dict[str, dict[str, Any]]:
    """Single batched read-only lookup of authorized block markers, block tags & immediate parent markers.

    Zero N+1 DB opens: executes one SQLite query on `knowledge_sources` and opens `relations_*.sqlite`
    at most once. Strictly drops `exclude` / `catalog_only` pages.
    """
    if not prefs.enabled or not full_ids or not (prefs.markers or prefs.review_only_tags):
        return {}
    uniq_ids = list(dict.fromkeys(str(x).lower() for x in full_ids if x))
    if not uniq_ids:
        return {}

    ph = ",".join("?" for _ in uniq_ids)
    src_rows = conn.execute(
        f"""
        SELECT lower(knowledge_id), source_page, source_block_id
        FROM knowledge_sources
        WHERE graph_id = ? AND role = 'primary' AND lower(knowledge_id) IN ({ph})
        """,
        (graph_id, *uniq_ids),
    ).fetchall()

    # Keep only authorized note-backed items with explicit block UUIDs
    item_to_src: dict[str, tuple[str, str]] = {}
    for kid_l, sp, sb in src_rows:
        sp_s = str(sp or "")
        sb_s = str(sb or "").strip().lower()
        if not sp_s or sp_s == _DIALOGUE_SOURCE or not sb_s:
            continue
        if effective_rules is not None and not can_read_body(classify_page(sp_s, effective_rules)):
            continue
        item_to_src[str(kid_l)] = (sp_s, sb_s)

    if not item_to_src:
        return {}

    db_p = relation_db_path(paths, graph_id)
    if not db_p.is_file():
        return {}
    rconn = open_relation_db(db_p, readonly=True)
    if rconn is None:
        return {}

    signals: dict[str, dict[str, Any]] = {}
    try:
        # Resolve unique block_ids in one batched query
        uniq_bids = list(dict.fromkeys(sb for _, sb in item_to_src.values()))
        b_ph = ",".join("?" for _ in uniq_bids)
        blk_rows = rconn.execute(
            f"""
            SELECT page_key, line_no, parent_line_no, lower(block_id) AS bid, snippet
            FROM blocks
            WHERE lower(block_id) IN ({b_ph})
            """,
            tuple(uniq_bids),
        ).fetchall()
        bid_map: dict[str, sqlite3.Row] = {}
        parent_keys: set[tuple[str, int]] = set()
        line_keys: set[tuple[str, int]] = set()
        for br in blk_rows:
            pk = str(br["page_key"])
            if effective_rules is not None and not can_read_body(classify_page(pk, effective_rules)):
                continue
            bid_map[str(br["bid"])] = br
            line_keys.add((pk, int(br["line_no"] or 0)))
            pl = int(br["parent_line_no"] or 0)
            if pl > 0 and prefs.inherit_parent_weight > 0:
                parent_keys.add((pk, pl))

        # Batched lookup for immediate parent block snippets (only 1 level!)
        parent_map: dict[tuple[str, int], str] = {}
        if parent_keys:
            p_pages = list(dict.fromkeys(pk for pk, _ in parent_keys))
            pp_ph = ",".join("?" for _ in p_pages)
            p_rows = rconn.execute(
                f"SELECT page_key, line_no, snippet FROM blocks WHERE page_key IN ({pp_ph})",
                tuple(p_pages),
            ).fetchall() if len(p_pages) <= 40 else []
            if not p_rows:
                for pk, pl in parent_keys:
                    pr = rconn.execute(
                        "SELECT snippet FROM blocks WHERE page_key = ? AND line_no = ?",
                        (pk, pl),
                    ).fetchone()
                    if pr is not None:
                        parent_map[(pk, pl)] = str(pr["snippet"] or "")
            else:
                for pr in p_rows:
                    key = (str(pr["page_key"]), int(pr["line_no"] or 0))
                    if key in parent_keys:
                        parent_map[key] = str(pr["snippet"] or "")

        # Batched lookup for direct block tags
        tags_map: dict[tuple[str, int], list[str]] = {}
        if line_keys:
            t_pages = list(dict.fromkeys(pk for pk, _ in line_keys))
            tp_ph = ",".join("?" for _ in t_pages)
            t_rows = rconn.execute(
                f"SELECT page_key, source_line, tag_raw, tag_norm FROM tags WHERE page_key IN ({tp_ph})",
                tuple(t_pages),
            ).fetchall()
            for tr in t_rows:
                key = (str(tr["page_key"]), int(tr["source_line"] or 0))
                if key in line_keys:
                    raw_t = str(tr["tag_raw"] or tr["tag_norm"] or "").strip()
                    if raw_t:
                        tags_map.setdefault(key, []).append(raw_t)

        for kid_l, (_sp, sb) in item_to_src.items():
            br = bid_map.get(sb)
            if br is None:
                continue
            pk = str(br["page_key"])
            ln = int(br["line_no"] or 0)
            pl = int(br["parent_line_no"] or 0)
            signals[kid_l] = {
                "block_prefix": str(br["snippet"] or "")[:96],
                "parent_prefix": parent_map.get((pk, pl), "")[:64] if pl > 0 else "",
                "tags": tags_map.get((pk, ln), []),
            }
    except sqlite3.DatabaseError:
        return {}
    finally:
        rconn.close()
    return signals


def rerank_items_with_priority(
    items: list[dict[str, Any]],
    prefs: PriorityPrefs,
    *,
    attach_explain: bool = False,
    signals: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Bounded priority re-ranking among ALREADY-matched items (never lets irrelevant items win).

    Invariants:
    - `manual_correction` stays strictly above ordinary entries.
    - When `match_score > 0`, boost is clamped to `min(max_boost, 0.35 * base_score)` so a weak
      high-priority match cannot overtake a strong direct match.
    - When `match_score` is absent (`cards`/`compact`), performs conservative adjacent-window
      re-ordering (at most 1 position move per boosted item), preserving original relevance order.
    - Review-only tags remain neutral (`0.0` adjustment).
    """
    if not prefs.enabled or len(items) < 2:
        return items

    sig_map = signals or {}
    meta: list[dict[str, Any]] = []
    has_scores = any(isinstance(x, dict) and float(x.get("match_score") or 0.0) > 0 for x in items)

    for idx, obj in enumerate(items):
        if not isinstance(obj, dict):
            meta.append({"tier": 2, "idx": idx, "obj": obj, "boost": 0.0, "base": 0.0})
            continue
        title = str(obj.get("t") or obj.get("title") or "")
        kid_raw = str(obj.get("knowledge_id") or obj.get("id") or "").lower()
        kind = str(obj.get("k") or obj.get("kind") or "")
        is_corr = kind in {"corr", "manual_correction"}
        tier = 0 if is_corr else 1
        base_score = float(obj.get("match_score") or 0.0)

        sig = sig_map.get(kid_raw)
        if sig is None and len(kid_raw) == 8:
            for k_full, v_sig in sig_map.items():
                if k_full.startswith(kid_raw):
                    sig = v_sig
                    break
        sig = sig or {}

        boost, reason, review_tag = compute_priority_adjustment(
            title,
            prefs,
            item_id=kid_raw,
            tags=sig.get("tags"),
            block_prefix=str(sig.get("block_prefix") or ""),
            parent_prefix=str(sig.get("parent_prefix") or ""),
        )
        if attach_explain and reason:
            obj["prio"] = reason
        if attach_explain and review_tag:
            obj["review_tag_neutral"] = True
        meta.append({"tier": tier, "idx": idx, "obj": obj, "boost": boost, "base": base_score})

    if has_scores:
        def _sort_key(m: dict[str, Any]) -> tuple[int, float, int]:
            base = float(m["base"])
            raw_b = float(m["boost"])
            capped_b = min(raw_b, 0.35 * base) if base > 0 else 0.0
            return (int(m["tier"]), -(base + capped_b), int(m["idx"]))

        meta.sort(key=_sort_key)
        return [m["obj"] for m in meta]

    # No match_score (cards/compact): stable tier split + conservative 1-step adjacent swap only!
    # A boosted item can move past at most 1 unboosted neighbor of the same tier (never jumps #5 -> #1).
    out_by_tier: list[dict[str, Any]] = []
    for t_val in (0, 1, 2):
        group = [m for m in meta if m["tier"] == t_val]
        if len(group) >= 2:
            moved: set[int] = set()
            for i in range(1, len(group)):
                cur = group[i]
                prev = group[i - 1]
                cur_id = id(cur["obj"])
                if cur_id in moved:
                    continue
                if cur["boost"] > prev["boost"] + 1e-6:
                    group[i - 1], group[i] = cur, prev
                    moved.add(cur_id)
        out_by_tier.extend(m["obj"] for m in group)
    return out_by_tier


def _validate_graph_id(graph_id: str) -> bool:
    return bool(graph_id and _SAFE_GRAPH_ID_RE.fullmatch(graph_id))


def _concept_links_path(paths: StoragePaths, graph_id: str) -> Path | None:
    if not _validate_graph_id(graph_id):
        return None
    base = (paths.data_root / "concept_links").resolve()
    cand = (base / f"{graph_id}.json").resolve()
    try:
        cand.relative_to(base)
    except ValueError:
        return None
    return cand


def _load_concept_links_raw_checked(paths: StoragePaths, graph_id: str) -> tuple[list[dict[str, Any]], str]:
    """Load concept links with integrity & graph_id verification.

    Returns `(links, status)` where `status` is one of:
    `ok | missing | invalid_graph_id | corrupt | graph_id_mismatch`.
    """
    fp = _concept_links_path(paths, graph_id)
    if fp is None:
        return [], "invalid_graph_id"
    if not fp.is_file():
        return [], "missing"
    try:
        raw = json.loads(fp.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return [], "corrupt"
    if isinstance(raw, dict):
        file_gid = str(raw.get("graph_id") or "").strip()
        if file_gid and file_gid != graph_id:
            return [], "graph_id_mismatch"
        links = raw.get("links")
    elif isinstance(raw, list):
        links = raw
    else:
        return [], "corrupt"
    if not isinstance(links, list):
        return [], "corrupt"
    return [x for x in links if isinstance(x, dict)], "ok"


def _load_concept_links_raw(paths: StoragePaths, graph_id: str) -> list[dict[str, Any]]:
    links, _st = _load_concept_links_raw_checked(paths, graph_id)
    return links


def set_concept_link(
    conn: sqlite3.Connection,
    paths: StoragePaths,
    graph_id: str,
    *,
    from_id: str,
    to_target: str,
    role: str = "related",
    basis: str = "user_confirmed",
    note: str = "",
    effective_rules: ScopeRules | None = None,
) -> dict[str, Any]:
    """Add or update one typed cross-source concept link in the sidecar JSON (zero DB schema change).

    Refuses to overwrite a corrupt or graph_id-mismatched sidecar file.
    """
    from .knowledge import check_knowledge_visibility

    fid = (from_id or "").strip()
    tgt = (to_target or "").strip()
    role_c = (role or "related").strip().lower()
    basis_c = (basis or "user_confirmed").strip().lower()
    note_c = (note or "").strip()[:160]

    fp = _concept_links_path(paths, graph_id)
    if fp is None:
        return {"ok": False, "error": "invalid_graph_id"}
    if len(fid) != 36:
        return {"ok": False, "error": "full_36_char_id_required"}
    if not tgt:
        return {"ok": False, "error": "target_required"}
    if role_c not in CONCEPT_ROLES:
        return {"ok": False, "error": f"invalid_role:{role_c}", "allowed": sorted(CONCEPT_ROLES)}
    if basis_c not in CONCEPT_BASES:
        return {"ok": False, "error": f"invalid_basis:{basis_c}", "allowed": sorted(CONCEPT_BASES)}
    if _scan_text_for_secrets(tgt) or (note_c and _scan_text_for_secrets(note_c)):
        return {"ok": False, "error": "secret_like_content_rejected"}

    ok_from, _rf, _mf = check_knowledge_visibility(
        conn,
        graph_id,
        fid,
        knowledge_dir=paths.knowledge_dir,
        effective_rules=effective_rules,
        require_fresh_sources=False,
        allow_superseded=True,
        allow_stale_status=True,
    )
    if not ok_from:
        return {"ok": False, "error": "from_item_not_accessible"}

    tgt_kind = "page"
    tgt_norm = tgt
    if re.fullmatch(r"[0-9a-fA-F-]{36}", tgt):
        if tgt.lower() == fid.lower():
            return {"ok": False, "error": "self_link_rejected"}
        ok_to, _rt, _mt = check_knowledge_visibility(
            conn,
            graph_id,
            tgt,
            knowledge_dir=paths.knowledge_dir,
            effective_rules=effective_rules,
            require_fresh_sources=False,
            allow_superseded=True,
            allow_stale_status=True,
        )
        if not ok_to:
            return {"ok": False, "error": "target_not_accessible"}
        tgt_kind = "knowledge"
        tgt_norm = tgt.lower()
    else:
        if effective_rules is not None:
            if not can_read_body(classify_page(tgt, effective_rules)):
                return {"ok": False, "error": "target_not_accessible"}

    fp.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with file_lock(fp.with_suffix(".lock")):
        links, load_status = _load_concept_links_raw_checked(paths, graph_id)
        if load_status in ("corrupt", "graph_id_mismatch", "invalid_graph_id"):
            return {"ok": False, "error": f"concept_links_{load_status}_refused_overwrite"}
        updated = False
        entry: dict[str, Any] = {
            "from_id": fid.lower(),
            "to_target": tgt_norm,
            "to_kind": tgt_kind,
            "role": role_c,
            "basis": basis_c,
            "updated_at": now,
        }
        if note_c:
            entry["note"] = note_c
        for idx, ex in enumerate(links):
            if str(ex.get("from_id", "")).lower() == fid.lower() and str(ex.get("to_target", "")).lower() == tgt_norm.lower():
                links[idx] = entry
                updated = True
                break
        if not updated:
            links.append(entry)
        atomic_write_json(fp, {"version": 1, "graph_id": graph_id, "links": links})
    return {"ok": True, "action": "updated" if updated else "created", "link": entry}


def remove_concept_link(
    paths: StoragePaths,
    graph_id: str,
    *,
    from_id: str,
    to_target: str,
) -> dict[str, Any]:
    """Safely remove one explicit concept link (refuses to overwrite corrupt/mismatched files)."""
    fp = _concept_links_path(paths, graph_id)
    if fp is None:
        return {"ok": False, "error": "invalid_graph_id"}
    fid = (from_id or "").strip().lower()
    tgt = (to_target or "").strip().lower()
    if len(fid) != 36 or not tgt:
        return {"ok": False, "error": "full_36_char_from_and_target_required"}
    if not fp.is_file():
        return {"ok": False, "error": "link_not_found"}
    with file_lock(fp.with_suffix(".lock")):
        links, load_status = _load_concept_links_raw_checked(paths, graph_id)
        if load_status in ("corrupt", "graph_id_mismatch", "invalid_graph_id"):
            return {"ok": False, "error": f"concept_links_{load_status}_refused_overwrite"}
        kept = [
            ex for ex in links
            if not (str(ex.get("from_id", "")).lower() == fid and str(ex.get("to_target", "")).lower() == tgt)
        ]
        if len(kept) == len(links):
            return {"ok": False, "error": "link_not_found"}
        atomic_write_json(fp, {"version": 1, "graph_id": graph_id, "links": kept})
    return {"ok": True, "action": "removed", "removed_count": len(links) - len(kept)}


def list_concept_links_for_item(
    conn: sqlite3.Connection,
    paths: StoragePaths,
    graph_id: str,
    knowledge_id: str,
    effective_rules: ScopeRules | None = None,
    *,
    source_pages: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Return live-authorized bidirectional concept links with explicit directional role semantics."""
    from .knowledge import check_knowledge_visibility

    raw_links, load_status = _load_concept_links_raw_checked(paths, graph_id)
    if load_status != "ok" or not raw_links:
        return []
    kid_l = (knowledge_id or "").strip().lower()
    src_pages_set = {p for p in (source_pages or []) if p and p != _DIALOGUE_SOURCE}
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str]] = set()

    for lk in raw_links:
        f_id = str(lk.get("from_id") or "").lower()
        t_tgt = str(lk.get("to_target") or "")
        t_kind = str(lk.get("to_kind") or "page")
        role = str(lk.get("role") or "related")
        basis = str(lk.get("basis") or "user_confirmed")
        if not f_id or not t_tgt:
            continue

        direction = ""
        peer_id = ""
        peer_page = ""
        if f_id == kid_l:
            direction = "out"
            if t_kind == "knowledge":
                peer_id = t_tgt
            else:
                peer_page = t_tgt
        elif t_kind == "knowledge" and t_tgt.lower() == kid_l:
            direction = "in"
            peer_id = f_id
        elif t_kind == "page" and t_tgt in src_pages_set:
            direction = "in"
            peer_id = f_id
        else:
            continue

        rel_view = role if direction == "out" else _INVERSE_ROLE_VIEWS.get(role, role)

        if peer_id:
            if peer_id == kid_l:
                continue
            ok_v, _r, _m = check_knowledge_visibility(
                conn,
                graph_id,
                peer_id,
                knowledge_dir=paths.knowledge_dir,
                effective_rules=effective_rules,
                require_fresh_sources=False,
                allow_superseded=True,
                allow_stale_status=True,
            )
            if not ok_v:
                continue
            row = conn.execute(
                "SELECT title, kind, status FROM knowledge_items WHERE graph_id = ? AND lower(knowledge_id) = ?",
                (graph_id, peer_id),
            ).fetchone()
            if row is None:
                continue
            key = ("id", peer_id[:8], role, direction)
            if key in seen:
                continue
            seen.add(key)
            item_out: dict[str, Any] = {
                "ref": peer_id[:8],
                "src": "id",
                "t": str(row[0])[:48],
                "role": role,
                "basis": basis,
                "dir": direction,
            }
            if direction == "in" and rel_view != role:
                item_out["rel_view"] = rel_view
            if str(row[1]) == "manual_correction":
                item_out["k"] = "corr"
            out.append(item_out)
        elif peer_page:
            if effective_rules is not None and not can_read_body(classify_page(peer_page, effective_rules)):
                continue
            key = ("page", peer_page, role, direction)
            if key in seen:
                continue
            seen.add(key)
            out.append({
                "ref": peer_page,
                "src": "page",
                "role": role,
                "basis": basis,
                "dir": direction,
            })
    return out


def _extract_explicit_text_mentions(content: str) -> list[str]:
    """Extract unique explicit `《Title》` or `[[Page]]` mentions from dialogue text (never guesses)."""
    if not content:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for pat in (_WIKILINK_RE, _BOOK_TITLE_RE):
        for m in pat.finditer(content):
            val = m.group(1).strip()
            low = val.lower()
            if val and low not in seen:
                seen.add(low)
                found.append(val)
    return found


def _effective_hub_threshold(rconn: sqlite3.Connection, prefs: PriorityPrefs) -> int:
    """Adaptive hub degree threshold when `prefs.hub_degree_threshold == 0`."""
    if prefs.hub_degree_threshold > 0:
        return prefs.hub_degree_threshold
    try:
        row = rconn.execute("SELECT COUNT(*) FROM pages").fetchone()
        n_pages = int(row[0]) if row else 0
    except sqlite3.DatabaseError:
        n_pages = 0
    if n_pages <= 0:
        return 50
    return max(DEFAULT_MIN_HUB_THRESHOLD, min(DEFAULT_MAX_HUB_THRESHOLD, int(math.sqrt(n_pages) * 1.1)))


def _is_hub_or_excluded(
    rconn: sqlite3.Connection,
    page_key: str,
    prefs: PriorityPrefs,
    in_deg_cache: dict[str, int],
    *,
    hub_threshold: int | None = None,
) -> tuple[bool, bool]:
    """Return `(is_excluded_prefix, is_high_degree_hub)`."""
    for pfx in prefs.exclude_title_prefixes:
        if page_key.startswith(pfx):
            return True, False
    thr = hub_threshold if hub_threshold is not None else _effective_hub_threshold(rconn, prefs)
    if page_key not in in_deg_cache:
        try:
            row = rconn.execute(
                "SELECT COUNT(*) FROM refs WHERE resolved_page_key = ?",
                (page_key,),
            ).fetchone()
            in_deg_cache[page_key] = int(row[0]) if row else 0
        except sqlite3.DatabaseError:
            in_deg_cache[page_key] = 0
    return False, in_deg_cache[page_key] > thr


def _extract_first_complete_clause(text: str, max_len: int = 52) -> str:
    """Return a clean, self-contained sentence/clause without chopping mid-sentence (zero LLM)."""
    if not text:
        return ""
    cleaned = re.sub(r"^\s*\[[^\]]{1,24}\]\s*", "", text.strip())
    cleaned = re.sub(r"\s+", " ", cleaned)
    for part in _SENTENCE_SPLIT_RE.split(cleaned):
        cand = part.strip(" -•*·:：,，")
        if 8 <= len(cand) <= max_len:
            return cand
        if len(cand) > max_len:
            # Prefer returning nothing over truncating a principle mid-clause.
            return ""
    return ""


def build_item_context_packet(
    conn: sqlite3.Connection,
    paths: StoragePaths,
    graph_id: str,
    knowledge_id: str,
    effective_rules: ScopeRules | None,
    *,
    prefs: PriorityPrefs | None = None,
    max_neighbors: int = DEFAULT_MAX_NEIGHBORS,
    _rconn: sqlite3.Connection | None = None,
    _hub_threshold: int | None = None,
    _in_deg_cache: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Build compact opt-in context packet (longitudinal parent + lateral neighbors + temporal hint).

    Strictly read-only (`mode=ro`). Gracefully degrades if `relations_*.sqlite` is absent/corrupt.
    NEVER leaks `exclude` or `catalog_only` pages via titles, parents, neighbors, or counts.
    """
    eff_prefs = prefs if prefs is not None else load_priority_prefs(paths)
    max_n = max(0, min(12, int(max_neighbors)))

    ki = conn.execute(
        """
        SELECT topic, title, content, kind, status, supersedes_id
        FROM knowledge_items
        WHERE graph_id = ? AND knowledge_id = ?
        """,
        (graph_id, knowledge_id),
    ).fetchone()
    if ki is None:
        return {"ok": False, "status": "item_not_found"}

    topic, _title, content, _kind, _status, supersedes_id = (
        str(ki[0]), str(ki[1]), str(ki[2]), str(ki[3]), str(ki[4]), str(ki[5] or ""),
    )
    src_rows = conn.execute(
        "SELECT source_page, source_block_id, role FROM knowledge_sources WHERE graph_id = ? AND knowledge_id = ?",
        (graph_id, knowledge_id),
    ).fetchall()
    primary_page = ""
    primary_block = ""
    all_pages: list[str] = []
    for sp, sb, srole in src_rows:
        sp_s, sb_s = str(sp or ""), str(sb or "")
        if sp_s and sp_s not in all_pages:
            all_pages.append(sp_s)
        if str(srole) == "primary" and not primary_page:
            primary_page, primary_block = sp_s, sb_s

    parent_ctx = ""
    neighbors: list[dict[str, Any]] = []
    seen_refs: set[str] = set()
    rel_status = "unavailable"
    rel_scope = ""
    in_deg_cache = _in_deg_cache if _in_deg_cache is not None else {}

    # 1. Explicit bidirectional concept links (works for BOTH dialogue & note-backed items!)
    c_links = list_concept_links_for_item(
        conn, paths, graph_id, knowledge_id, effective_rules, source_pages=all_pages,
    )
    for cl in c_links:
        rk = f"{cl['src']}:{cl['ref'].lower()}"
        if rk in seen_refs:
            continue
        seen_refs.add(rk)
        neighbors.append(cl)
        if len(neighbors) >= max_n:
            break

    # 2. Relation index lookup (reuse caller's connection when batching!)
    owns_rconn = False
    rconn = _rconn
    if rconn is None:
        db_p = relation_db_path(paths, graph_id)
        if db_p.is_file():
            rconn = open_relation_db(db_p, readonly=True)
            owns_rconn = rconn is not None
    if rconn is not None:
        rel_status = "ok"
        hub_thr = _hub_threshold if _hub_threshold is not None else _effective_hub_threshold(rconn, eff_prefs)
        try:
            # 2a. Note-backed item: longitudinal parent chain + block-scoped lateral refs
            if primary_page and primary_page != _DIALOGUE_SOURCE:
                if effective_rules is None or can_read_body(classify_page(primary_page, effective_rules)):
                    res = resolve_target_in_index(rconn, primary_page, effective_rules) if effective_rules is not None else None
                    pk = ""
                    if res and res.get("matches"):
                        allowed_m = [m for m in res["matches"] if m.get("body_allowed")]  # type: ignore[union-attr]
                        if allowed_m:
                            pk = str(allowed_m[0]["page_key"])
                    elif effective_rules is None:
                        prow = rconn.execute(
                            "SELECT page_key FROM pages WHERE page_key = ? OR decoded_name = ? LIMIT 1",
                            (primary_page, primary_page),
                        ).fetchone()
                        pk = str(prow[0]) if prow else ""

                    if pk:
                        target_blk = None
                        if primary_block:
                            target_blk = rconn.execute(
                                "SELECT line_no, parent_line_no, heading_path, snippet FROM blocks WHERE page_key = ? AND lower(block_id) = ? LIMIT 1",
                                (pk, primary_block.lower()),
                            ).fetchone()
                        if target_blk is not None:
                            hp = str(target_blk["heading_path"] or "").strip()
                            if hp:
                                parent_ctx = f"{pk} > {hp}"[:120]
                            else:
                                anc: list[str] = []
                                cur_p = int(target_blk["parent_line_no"] or 0)
                                seen_p: set[int] = set()
                                while cur_p > 0 and cur_p not in seen_p and len(anc) < 2:
                                    seen_p.add(cur_p)
                                    pr = rconn.execute(
                                        "SELECT parent_line_no, snippet FROM blocks WHERE page_key = ? AND line_no = ?",
                                        (pk, cur_p),
                                    ).fetchone()
                                    if pr is None:
                                        break
                                    snip = str(pr["snippet"] or "").strip().replace("\n", " ")[:48]
                                    if snip:
                                        anc.append(snip)
                                    cur_p = int(pr["parent_line_no"] or 0)
                                if anc:
                                    anc.reverse()
                                    parent_ctx = f"{pk} > " + " > ".join(anc)
                                    parent_ctx = parent_ctx[:140]
                                else:
                                    parent_ctx = pk

                            # Block-scoped outgoing refs (matches both `src_line` and `src_block_id` for Logseq/Tine compatibility!)
                            if len(neighbors) < max_n:
                                blk_line = int(target_blk["line_no"] or 0)
                                b_refs = rconn.execute(
                                    """
                                    SELECT DISTINCT resolved_page_key, ref_kind
                                    FROM refs
                                    WHERE src_page_key = ?
                                      AND (
                                          (? > 0 AND src_line = ?)
                                          OR (src_block_id != '' AND lower(src_block_id) = ?)
                                      )
                                      AND resolved_page_key != ''
                                    LIMIT 20
                                    """,
                                    (pk, blk_line, blk_line, primary_block.lower()),
                                ).fetchall()
                                for r_tgt, r_kind in b_refs:
                                    rt = str(r_tgt)
                                    if rt == pk or f"page:{rt.lower()}" in seen_refs:
                                        continue
                                    if effective_rules is not None and not can_read_body(classify_page(rt, effective_rules)):
                                        continue
                                    is_ex, is_hub = _is_hub_or_excluded(rconn, rt, eff_prefs, in_deg_cache, hub_threshold=hub_thr)
                                    if is_ex or is_hub:
                                        continue
                                    seen_refs.add(f"page:{rt.lower()}")
                                    neighbors.append({
                                        "ref": rt,
                                        "src": "page",
                                        "role": str(r_kind or "wikilink"),
                                        "basis": "note_block_ref",
                                    })
                                    if len(neighbors) >= max_n:
                                        break
                        else:
                            # No block UUID (plain Markdown or unanchored Logseq bullet):
                            # NEVER dump arbitrary refs from a large multi-topic page!
                            parent_ctx = pk
                            blk_cnt_row = rconn.execute(
                                "SELECT COUNT(*) FROM blocks WHERE page_key = ?",
                                (pk,),
                            ).fetchone()
                            out_cnt_row = rconn.execute(
                                "SELECT COUNT(DISTINCT resolved_page_key) FROM refs WHERE src_page_key = ? AND resolved_page_key != ''",
                                (pk,),
                            ).fetchone()
                            blk_cnt = int(blk_cnt_row[0]) if blk_cnt_row else 0
                            out_cnt = int(out_cnt_row[0]) if out_cnt_row else 0
                            # Try unique heading match inside the page (useful for Markdown with headings & no UUID)
                            matched_hp = ""
                            if _title:
                                h_rows = rconn.execute(
                                    "SELECT DISTINCT heading_path FROM blocks WHERE page_key = ? AND heading_path != '' LIMIT 30",
                                    (pk,),
                                ).fetchall()
                                for (hp_val,) in h_rows:
                                    hp_s = str(hp_val)
                                    leaf = hp_s.split(">")[-1].strip()
                                    if leaf and len(leaf) >= 2 and (leaf in _title or leaf in content[:120]):
                                        matched_hp = hp_s
                                        break
                            if matched_hp:
                                parent_ctx = f"{pk} > {matched_hp}"[:120]
                            if blk_cnt <= DEFAULT_SMALL_PAGE_MAX_BLOCKS and out_cnt <= DEFAULT_SMALL_PAGE_MAX_OUT_REFS:
                                if len(neighbors) < max_n:
                                    p_refs = rconn.execute(
                                        "SELECT DISTINCT resolved_page_key, ref_kind FROM refs WHERE src_page_key = ? AND resolved_page_key != '' LIMIT 10",
                                        (pk,),
                                    ).fetchall()
                                    for r_tgt, r_kind in p_refs:
                                        rt = str(r_tgt)
                                        if rt == pk or f"page:{rt.lower()}" in seen_refs:
                                            continue
                                        if effective_rules is not None and not can_read_body(classify_page(rt, effective_rules)):
                                            continue
                                        is_ex, is_hub = _is_hub_or_excluded(rconn, rt, eff_prefs, in_deg_cache, hub_threshold=hub_thr)
                                        if is_ex or is_hub:
                                            continue
                                        seen_refs.add(f"page:{rt.lower()}")
                                        neighbors.append({
                                            "ref": rt,
                                            "src": "page",
                                            "role": str(r_kind or "wikilink"),
                                            "basis": "note_small_page_ref",
                                        })
                                        if len(neighbors) >= max_n:
                                            break
                            else:
                                rel_scope = "page_only_no_block_id"

            # 2b. Dialogue item: resolve unique explicit `[[Page]]` / `《Title》` mentions into note graph
            # Keep explicitly named core hubs (annotated `is_hub: true`) — never silently drop user-named pages!
            elif primary_page == _DIALOGUE_SOURCE and len(neighbors) < max_n:
                mentions = _extract_explicit_text_mentions(content)
                for m_name in mentions:
                    if f"page:{m_name.lower()}" in seen_refs:
                        continue
                    res_m = resolve_target_in_index(rconn, m_name, effective_rules) if effective_rules is not None else None
                    if not res_m or res_m.get("ambiguous"):
                        continue
                    allowed_m = [m for m in (res_m.get("matches") or []) if m.get("body_allowed")]
                    if len(allowed_m) != 1:
                        continue
                    rt = str(allowed_m[0]["page_key"])
                    if f"page:{rt.lower()}" in seen_refs:
                        continue
                    is_ex, is_hub = _is_hub_or_excluded(rconn, rt, eff_prefs, in_deg_cache, hub_threshold=hub_thr)
                    if is_ex:
                        continue
                    seen_refs.add(f"page:{rt.lower()}")
                    entry_m: dict[str, Any] = {
                        "ref": rt,
                        "src": "page",
                        "role": "related",
                        "basis": "explicit_text_ref",
                    }
                    if is_hub:
                        entry_m["is_hub"] = True
                    neighbors.append(entry_m)
                    if len(neighbors) >= max_n:
                        break
        except sqlite3.DatabaseError:
            rel_status = "corrupt"
        finally:
            if owns_rconn and rconn is not None:
                rconn.close()

    if not parent_ctx and primary_page == _DIALOGUE_SOURCE:
        parent_ctx = f"dialogue:{topic}"

    # 3. Temporal hint (authorized only)
    evo_hint: dict[str, str] = {}
    if supersedes_id:
        from .knowledge import check_knowledge_visibility
        ok_sup, _, _ = check_knowledge_visibility(
            conn, graph_id, supersedes_id,
            knowledge_dir=paths.knowledge_dir,
            effective_rules=effective_rules,
            require_fresh_sources=False,
            allow_superseded=True,
            allow_stale_status=True,
        )
        if ok_sup:
            evo_hint["supersedes"] = supersedes_id[:8]
    sup_by = conn.execute(
        "SELECT knowledge_id FROM knowledge_items WHERE graph_id = ? AND supersedes_id = ? AND status IN ('active','candidate') LIMIT 1",
        (graph_id, knowledge_id),
    ).fetchone()
    if sup_by:
        from .knowledge import check_knowledge_visibility
        ok_sb, _, _ = check_knowledge_visibility(
            conn, graph_id, str(sup_by[0]),
            knowledge_dir=paths.knowledge_dir,
            effective_rules=effective_rules,
            require_fresh_sources=False,
            allow_superseded=False,
            allow_stale_status=True,
        )
        if ok_sb:
            evo_hint["superseded_by"] = str(sup_by[0])[:8]

    out: dict[str, Any] = {}
    if parent_ctx:
        out["parent"] = parent_ctx
    if neighbors:
        out["neighbors"] = neighbors[:max_n]
    if evo_hint:
        out["evo"] = evo_hint
    if rel_scope:
        out["rel_scope"] = rel_scope
    if rel_status != "ok" and primary_page and primary_page != _DIALOGUE_SOURCE:
        out["rel_status"] = rel_status
    return out


def attach_context_packets_with_budget(
    conn: sqlite3.Connection,
    paths: StoragePaths,
    graph_id: str,
    item_objs: list[dict[str, Any]],
    effective_rules: ScopeRules | None,
    *,
    resolve_full_id: Callable[[dict[str, Any]], str | None],
    prefs: PriorityPrefs | None = None,
    max_neighbors: int = DEFAULT_MAX_NEIGHBORS,
    max_context_chars: int = DEFAULT_MAX_CONTEXT_CHARS,
) -> dict[str, Any]:
    """Attach bounded, deduplicated `ctx` packets across a batch of recall results.

    - Opens `relations_*.sqlite` at most once for the whole request.
    - Prioritizes `manual_correction` items before ordinary items so crucial caveats survive tight budgets.
    - Deduplicates shared neighbor objects across items (emits concise `shared_ref` pointer instead of
      repeating full neighbor dicts) and tracks exact character accounting.
    - Returns honest budget telemetry (`context_chars`, `context_budget_max_chars`, `context_truncated`,
      `context_omitted_items`, `context_omitted_neighbors`, `context_deduped_neighbors`).
    """
    eff_prefs = prefs if prefs is not None else load_priority_prefs(paths)
    ctx_cap = max(0, int(max_context_chars))
    if not item_objs or ctx_cap == 0:
        return {
            "context_chars": 0,
            "context_budget_max_chars": ctx_cap,
            "context_truncated": bool(item_objs and ctx_cap == 0),
            "context_omitted_items": len(item_objs) if ctx_cap == 0 else 0,
            "context_omitted_neighbors": 0,
            "context_deduped_neighbors": 0,
        }

    # Priority order: corrections first, then original rank order
    ordered_indices = sorted(
        range(len(item_objs)),
        key=lambda i: (
            0 if str(item_objs[i].get("k") or item_objs[i].get("kind") or "") in {"corr", "manual_correction"} else 1,
            i,
        ),
    )

    db_p = relation_db_path(paths, graph_id)
    rconn = open_relation_db(db_p, readonly=True) if db_p.is_file() else None
    in_deg_cache: dict[str, int] = {}
    hub_thr = _effective_hub_threshold(rconn, eff_prefs) if rconn is not None else DEFAULT_MIN_HUB_THRESHOLD

    used_chars = 0
    omitted_items = 0
    omitted_neighbors = 0
    deduped_neighbors = 0
    truncated = False
    seen_neighbor_owner: dict[str, str] = {}

    try:
        for i in ordered_indices:
            obj = item_objs[i]
            full_id = resolve_full_id(obj)
            if not full_id:
                continue
            raw_ctx = build_item_context_packet(
                conn, paths, graph_id, full_id, effective_rules,
                prefs=eff_prefs,
                max_neighbors=max_neighbors,
                _rconn=rconn,
                _hub_threshold=hub_thr,
                _in_deg_cache=in_deg_cache,
            )
            if not raw_ctx:
                continue

            # Deduplicate identical neighbors across items in the same response
            compact_ctx: dict[str, Any] = {}
            if raw_ctx.get("parent"):
                compact_ctx["parent"] = raw_ctx["parent"]
            if raw_ctx.get("evo"):
                compact_ctx["evo"] = raw_ctx["evo"]
            if raw_ctx.get("rel_scope"):
                compact_ctx["rel_scope"] = raw_ctx["rel_scope"]
            if raw_ctx.get("rel_status"):
                compact_ctx["rel_status"] = raw_ctx["rel_status"]

            dedup_nbrs: list[dict[str, Any]] = []
            for nb in (raw_ctx.get("neighbors") or []):
                nb_key = f"{nb.get('src')}:{str(nb.get('ref', '')).lower()}"
                if nb_key in seen_neighbor_owner:
                    # Keep concise pointer only (saves repeated title/role/basis metadata!)
                    dedup_nbrs.append({"ref": nb.get("ref"), "shared": seen_neighbor_owner[nb_key]})
                    deduped_neighbors += 1
                else:
                    seen_neighbor_owner[nb_key] = full_id[:8]
                    dedup_nbrs.append(nb)

            def _ctx_size(d: dict[str, Any]) -> int:
                return len(json.dumps({"ctx": d}, ensure_ascii=False, separators=(",", ":")))

            candidate_ctx = dict(compact_ctx)
            if dedup_nbrs:
                candidate_ctx["neighbors"] = list(dedup_nbrs)

            # Enforce global request context budget: trim neighbors first, then long parent text
            while candidate_ctx.get("neighbors") and (used_chars + _ctx_size(candidate_ctx) > ctx_cap):
                candidate_ctx["neighbors"].pop()
                omitted_neighbors += 1
                truncated = True
            if "neighbors" in candidate_ctx and not candidate_ctx["neighbors"]:
                del candidate_ctx["neighbors"]

            if used_chars + _ctx_size(candidate_ctx) > ctx_cap and candidate_ctx.get("parent"):
                avail = ctx_cap - used_chars - 24
                if avail >= 16:
                    p_str = str(candidate_ctx["parent"])
                    candidate_ctx["parent"] = p_str[: max(12, avail - 3)] + "..."
                    truncated = True

            sz = _ctx_size(candidate_ctx)
            if not candidate_ctx or (used_chars + sz > ctx_cap):
                omitted_items += 1
                truncated = True
                continue

            obj["ctx"] = candidate_ctx
            used_chars += sz
    finally:
        if rconn is not None:
            rconn.close()

    return {
        "context_chars": used_chars,
        "context_budget_max_chars": ctx_cap,
        "context_truncated": truncated,
        "context_omitted_items": omitted_items,
        "context_omitted_neighbors": omitted_neighbors,
        "context_deduped_neighbors": deduped_neighbors,
    }


def build_brief_domain_map(
    conn: sqlite3.Connection,
    paths: StoragePaths,
    graph_id: str,
    topic: str,
    effective_rules: ScopeRules | None,
    *,
    include_candidates: bool = True,
    max_chars: int = 1200,
) -> dict[str, Any]:
    """Build ultra-compact domain knowledge map + actionable thinking anchors (~150-350 est. tokens).

    Separates:
    - `knowledge_map`: core trunks, corrections, and open gaps (no noisy DB stats).
    - `thinking_anchors`: strictly user-stated methods, manual corrections & demonstrations
      enriched with verified `when` / `limit` / `how` hints (never AI guesses or mid-clause chops).
    """
    from .evolution import _node_is_visible
    from .knowledge import infer_knowledge_layer

    tp = (topic or "").strip()
    if not tp:
        return {"ok": False, "error": "topic_required_for_nav"}

    prefs = load_priority_prefs(paths)
    statuses = ["active", "candidate", "stale"] if include_candidates else ["active", "stale"]
    st_ph = ",".join("?" for _ in statuses)
    rows = conn.execute(
        f"""
        SELECT knowledge_id, title, content, kind, status, evidence_scope,
               conditions_json, exceptions_json, unverified_notes_json, updated_at
        FROM knowledge_items
        WHERE graph_id = ? AND topic = ? AND status IN ({st_ph})
        """,
        (graph_id, tp, *statuses),
    ).fetchall()

    # Load block priority signals & concept_links ONCE per map call (zero repeated file opens!)
    all_kids = [str(r[0]) for r in rows]
    prio_sigs = batch_load_priority_signals(conn, paths, graph_id, all_kids, effective_rules, prefs) if prefs.enabled else {}
    preloaded_links, preloaded_links_status = _load_concept_links_raw_checked(paths, graph_id)
    if preloaded_links_status != "ok":
        preloaded_links = []
    from_vis_cache: dict[str, bool] = {}

    vis_cache: dict[tuple[str, bool], tuple[bool, dict[str, object] | None]] = {}
    corrs: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    anchors: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    trunks: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    cand_count = 0
    stale_count = 0

    basis_prio = {"correction": 0, "user_principle": 1, "user_statement": 2}

    for kid, title, content, kind, status, ev_scope, cond_j, exc_j, unv_j, upd in rows:
        kid_s = str(kid)
        ok_v, _ = _node_is_visible(
            conn, graph_id, kid_s, effective_rules,
            knowledge_dir=paths.knowledge_dir, allow_superseded=False, cache=vis_cache,
        )
        if not ok_v:
            continue
        title_s = str(title)
        content_s = str(content or "")
        kind_s = str(kind)
        status_s = str(status)
        ev_s = str(ev_scope or "")
        upd_s = str(upd or "")
        conds = json.loads(cond_j or "[]") if isinstance(cond_j, str) else []
        excs = json.loads(exc_j or "[]") if isinstance(exc_j, str) else []
        unv = json.loads(unv_j or "[]") if isinstance(unv_j, str) else []
        layer = infer_knowledge_layer(tp, unv, kind_s, title=title_s)
        sig = prio_sigs.get(kid_s.lower()) or {}
        p_boost, _, _ = compute_priority_adjustment(
            title_s, prefs,
            item_id=kid_s,
            tags=sig.get("tags"),
            block_prefix=str(sig.get("block_prefix") or ""),
            parent_prefix=str(sig.get("parent_prefix") or ""),
        )

        if status_s == "stale":
            stale_count += 1
        if status_s == "candidate":
            cand_count += 1

        # Non-self-reinforcing structural importance hint (reuses single preloaded links list & visibility cache!)
        struct_hint = compute_structural_importance_hint(
            conn, paths, graph_id, kid_s, effective_rules,
            _raw_links=preloaded_links,
            _from_vis_cache=from_vis_cache,
        )

        entry: dict[str, Any] = {"id": kid_s[:8], "t": title_s[:42]}

        # Actionable usage hint strictly from explicit verified fields (zero LLM, zero mid-clause chop)
        when_hint = _extract_first_complete_clause(str(conds[0])) if conds else ""
        limit_hint = _extract_first_complete_clause(str(excs[0])) if excs else ""
        how_hint = ""
        if kind_s in ("manual_correction", "user_principle") and not when_hint:
            how_hint = _extract_first_complete_clause(content_s, max_len=48)
        has_hint = 1 if (when_hint or limit_hint or how_hint) else 0

        def _make_anchor(basis_name: str) -> dict[str, Any]:
            a: dict[str, Any] = {**entry, "basis": basis_name}
            if when_hint:
                a["when"] = when_hint
            if limit_hint:
                a["limit"] = limit_hint
            elif how_hint:
                a["how"] = how_hint
            if not has_hint:
                a["expand"] = True
            return a

        if kind_s == "manual_correction" and status_s == "active":
            corrs.append(((-p_boost, -struct_hint, -has_hint, upd_s == "", -len(upd_s), kid_s[:8]), entry))
            anchors.append(((basis_prio["correction"], -struct_hint, -has_hint, -p_boost, kid_s[:8]), _make_anchor("correction")))
        elif kind_s == "user_principle" and status_s == "active":
            trunks.append(((-10.0 - p_boost - struct_hint * 0.2, -has_hint, kid_s[:8]), {**entry, "l": layer}))
            anchors.append(((basis_prio["user_principle"], -struct_hint, -has_hint, -p_boost, kid_s[:8]), _make_anchor("user_principle")))
        elif status_s == "active" and ev_s == "dialogue_user_statement" and layer == "map":
            trunks.append(((-8.0 - p_boost - struct_hint * 0.2, -has_hint, kid_s[:8]), {**entry, "l": layer}))
            anchors.append(((basis_prio["user_statement"], -struct_hint, -has_hint, -p_boost, kid_s[:8]), _make_anchor("user_statement")))
        elif status_s == "active":
            trunks.append(((-6.0 - p_boost - struct_hint * 0.2 - (1.0 if layer == "map" else 0.0), -has_hint, kid_s[:8]), {**entry, "l": layer}))
        elif layer == "map":
            trunks.append(((-2.0 - p_boost - struct_hint * 0.1, -has_hint, kid_s[:8]), {**entry, "st": "cand"}))

    trunks.sort(key=lambda pair: pair[0])
    corrs.sort(key=lambda pair: pair[0])
    anchors.sort(key=lambda pair: pair[0])

    kept_trunks = [x[1] for x in trunks[:5]]
    kept_corrs = [x[1] for x in corrs[:4]]
    kept_anchors = [x[1] for x in anchors[:4]]

    gaps: list[str] = []
    if cand_count:
        gaps.append(f"candidates_unverified:{cand_count}")
    if stale_count:
        gaps.append(f"stale_items:{stale_count}")

    doc: dict[str, Any] = {
        "ok": True,
        "mode": "domain_map_brief",
        "topic": tp,
        "role": "navigation_hint_not_complete_truth",
        "knowledge_map": {
            "trunks": kept_trunks,
            "corrections": kept_corrs,
            "gaps": gaps,
        },
        "thinking_anchors": kept_anchors,
        "anchors_basis": "explicit_user_principles_corrections_and_statements_only",
    }

    # Trim gently if over max_chars without dropping corrections
    while len(json.dumps(doc, ensure_ascii=False, separators=(",", ":"))) > max_chars:
        if kept_trunks and len(kept_trunks) > 2:
            kept_trunks.pop()
        elif kept_anchors and len(kept_anchors) > 2:
            kept_anchors.pop()
        else:
            break
    return doc


_STRUCTURAL_ROLES = frozenset({"premise", "correction", "background", "limit", "counterexample", "case"})
_STRUCTURAL_BASES = frozenset({"user_confirmed", "case_evidence"})
_PRIORITY_SYMBOL_RE = re.compile(r"[⭐★🌟🔥🔴🟠🟡🟢🔵🟣❗‼️‼▲△◆◇●◉]")
_PRIORITY_TAG_HINTS = ("important", "core", "priority", "key", "must", "重点", "核心", "重要", "必读", "关键")


def compute_structural_importance_hint(
    conn: sqlite3.Connection,
    paths: StoragePaths,
    graph_id: str,
    knowledge_id: str,
    effective_rules: ScopeRules | None,
    *,
    _raw_links: list[dict[str, Any]] | None = None,
    _from_vis_cache: dict[str, bool] | None = None,
) -> float:
    """Compute a tiny, non-self-reinforcing structural importance hint (0.0..1.0).

    Strictly counts deduplicated *independent sources* of incoming `concept_links` with
    `basis in ('user_confirmed', 'case_evidence')` and structural roles (`premise`, `correction`,
    `background`, `limit`, `counterexample`, `case`).

    Safety & conservatism invariants:
    - Reuses authoritative `check_knowledge_visibility(..., require_fresh_sources=True,
      allow_superseded=False, allow_stale_status=False)` on every incoming `from_id`, excluding
      retracted, stale, superseded, quarantined, revoked, or source-broken records.
    - Deduplicates note-backed links by readable primary `source_page`.
    - Conservatively collapses unverified `__dialogue__` links (which lack a proven session/case
      independence key) into a single `"dialogue_unverified"` bucket so splitting one talk into
      multiple dialogue entries cannot inflate importance.
    - Ignores AI retrieval frequency, recency, and `ai_candidate` links.
    - Accepts optional request-scoped `_raw_links` and `_from_vis_cache` to avoid repeated disk I/O.
    """
    from .knowledge import check_knowledge_visibility

    if _raw_links is not None:
        raw_links = _raw_links
    else:
        raw_links, load_status = _load_concept_links_raw_checked(paths, graph_id)
        if load_status != "ok":
            return 0.0
    if not raw_links:
        return 0.0
    kid_l = (knowledge_id or "").strip().lower()
    if not kid_l:
        return 0.0

    vis_cache = _from_vis_cache if _from_vis_cache is not None else {}
    indep_sources: set[str] = set()
    for lk in raw_links:
        t_tgt = str(lk.get("to_target") or "").lower()
        t_kind = str(lk.get("to_kind") or "page")
        if t_kind != "knowledge" or t_tgt != kid_l:
            continue
        if str(lk.get("basis") or "") not in _STRUCTURAL_BASES:
            continue
        if str(lk.get("role") or "") not in _STRUCTURAL_ROLES:
            continue
        from_id = str(lk.get("from_id") or "").lower()
        if not from_id or from_id == kid_l:
            continue

        # Authoritative check: exclude withdrawn / isolated / stale / superseded / revoked / unknown-status items
        if from_id not in vis_cache:
            ok_from, _rf, _mf = check_knowledge_visibility(
                conn,
                graph_id,
                from_id,
                knowledge_dir=paths.knowledge_dir,
                effective_rules=effective_rules,
                require_fresh_sources=True,
                allow_superseded=False,
                allow_stale_status=False,
            )
            if ok_from:
                st_row = conn.execute(
                    "SELECT status FROM knowledge_items WHERE graph_id = ? AND lower(knowledge_id) = ?",
                    (graph_id, from_id),
                ).fetchone()
                ok_from = bool(st_row and str(st_row[0]) in ("active", "candidate"))
            vis_cache[from_id] = bool(ok_from)
        if not vis_cache[from_id]:
            continue

        s_row = conn.execute(
            "SELECT source_page FROM knowledge_sources WHERE graph_id = ? AND lower(knowledge_id) = ? AND role = 'primary' LIMIT 1",
            (graph_id, from_id),
        ).fetchone()
        sp = str(s_row[0] or "") if s_row else ""
        if sp and sp != _DIALOGUE_SOURCE:
            if effective_rules is not None and not can_read_body(classify_page(sp, effective_rules)):
                continue
            indep_sources.add(f"page:{sp}")
        else:
            # Conservative: without verifiable session/case independence metadata, collapse all dialogue links
            # into one bucket (prevents splitting a single explanation into inflated structural weight).
            indep_sources.add("dialogue_unverified")
    if not indep_sources:
        return 0.0
    return round(min(1.0, len(indep_sources) * 0.25), 4)


def discover_candidate_markers(
    conn: sqlite3.Connection,
    paths: StoragePaths,
    graph_id: str,
    effective_rules: ScopeRules | None,
    *,
    max_items: int = 300,
) -> dict[str, Any]:
    """On-demand read-only discovery of repeated symbols/tags on authorized primary blocks.

    NEVER auto-writes `config.json`, NEVER assigns permanent weights, and NEVER scans the whole vault.
    """
    prefs = load_priority_prefs(paths)
    known_markers = set(prefs.markers.keys()) | set(prefs.review_only_tags)
    lim = max(10, min(500, int(max_items)))
    rows = conn.execute(
        """
        SELECT DISTINCT lower(k.knowledge_id), s.source_page, lower(s.source_block_id)
        FROM knowledge_items k
        JOIN knowledge_sources s ON k.graph_id = s.graph_id AND k.knowledge_id = s.knowledge_id
        WHERE k.graph_id = ? AND k.status IN ('active','candidate') AND s.role = 'primary'
          AND s.source_page != '__dialogue__' AND s.source_block_id != ''
        LIMIT ?
        """,
        (graph_id, lim),
    ).fetchall()

    auth_blocks: list[tuple[str, str]] = []
    for _kid, sp, sb in rows:
        sp_s = str(sp or "")
        if effective_rules is not None and not can_read_body(classify_page(sp_s, effective_rules)):
            continue
        auth_blocks.append((sp_s, str(sb)))

    db_p = relation_db_path(paths, graph_id)
    if not auth_blocks or not db_p.is_file():
        return {
            "ok": True,
            "mode": "read_only_candidate_discovery",
            "sampled_blocks": 0,
            "candidate_markers": [],
            "candidate_tags": [],
            "note": "No weights were written. Confirm any marker meaning before adding it to config.json priority_prefs.",
        }

    rconn = open_relation_db(db_p, readonly=True)
    if rconn is None:
        return {"ok": True, "mode": "read_only_candidate_discovery", "sampled_blocks": 0, "candidate_markers": [], "candidate_tags": []}

    sym_counts: dict[str, int] = {}
    tag_counts: dict[str, int] = {}
    matched_blks = 0
    try:
        uniq_bids = list(dict.fromkeys(sb for _, sb in auth_blocks))
        b_ph = ",".join("?" for _ in uniq_bids)
        blk_rows = rconn.execute(
            f"SELECT page_key, line_no, snippet FROM blocks WHERE lower(block_id) IN ({b_ph})",
            tuple(uniq_bids),
        ).fetchall()
        page_lines: set[tuple[str, int]] = set()
        for br in blk_rows:
            pk = str(br["page_key"])
            if effective_rules is not None and not can_read_body(classify_page(pk, effective_rules)):
                continue
            matched_blks += 1
            page_lines.add((pk, int(br["line_no"] or 0)))
            snip = str(br["snippet"] or "")[:96]
            seen_in_blk = set(_PRIORITY_SYMBOL_RE.findall(snip))
            for ch in seen_in_blk:
                if ch not in known_markers:
                    sym_counts[ch] = sym_counts.get(ch, 0) + 1
        if page_lines:
            p_list = list(dict.fromkeys(pk for pk, _ in page_lines))
            tp_ph = ",".join("?" for _ in p_list)
            for tr in rconn.execute(
                f"SELECT page_key, source_line, tag_raw, tag_norm FROM tags WHERE page_key IN ({tp_ph})",
                tuple(p_list),
            ).fetchall():
                if (str(tr["page_key"]), int(tr["source_line"] or 0)) in page_lines:
                    t_raw = str(tr["tag_raw"] or tr["tag_norm"] or "").strip()
                    if not t_raw or t_raw in known_markers:
                        continue
                    t_low = t_raw.lower()
                    if any(h in t_low for h in _PRIORITY_TAG_HINTS) or tag_counts.get(t_raw, 0) >= 0:
                        tag_counts[t_raw] = tag_counts.get(t_raw, 0) + 1
    except sqlite3.DatabaseError:
        pass
    finally:
        rconn.close()

    cand_markers = [
        {"marker": k, "block_count": v, "status": "candidate_unconfirmed"}
        for k, v in sorted(sym_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        if v >= 2
    ][:12]
    cand_tags = [
        {"tag": k, "block_count": v, "status": "candidate_unconfirmed"}
        for k, v in sorted(tag_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        if v >= 2 or any(h in k.lower() for h in _PRIORITY_TAG_HINTS)
    ][:12]
    return {
        "ok": True,
        "mode": "read_only_candidate_discovery",
        "sampled_blocks": matched_blks,
        "candidate_markers": cand_markers,
        "candidate_tags": cand_tags,
        "note": "Candidates only — zero weights applied. Confirm meaning (importance vs review_only_tags) before configuring priority_prefs.",
    }

