"""Bounded evolution chain tracing, semantic topic navigation, and 3-layer learning boundaries.

Design invariants:
- Pure Python stdlib; zero new DB tables, zero new dependencies, zero LLM calls.
- Live permission filtering on EVERY node (`check_knowledge_visibility`): restricted/excluded/
  withdrawn/isolated nodes NEVER leak via counts, booleans, titles, IDs, or branch structure.
- `exclude` silence: chain truncation flags trigger ONLY on actual hop/node/char limits among
  authorized nodes — never when stopping at a restricted node.
- Honest semantics: `queried: true` marks the entry node (never `cur: true`); `chain_tail: true`
  marks leaf nodes without claiming they are "most correct"; `date_basis` clarifies record update
  date != event occurrence date; `understanding` is always `unverified_by_program`.
- Zero fake mastery percentages; zero global unprompted warnings on unrelated topics.
"""
from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from pathlib import Path
from typing import Any

from .checkpoints import list_checkpoints, show_checkpoint
from .knowledge import (
    _COMPACT_KIND,
    _compute_short_id_map,
    check_knowledge_visibility,
    infer_knowledge_layer,
    is_dialogue_source,
)
from .paths import StoragePaths
from .scope import ScopeRules, can_read_body, classify_page

DEFAULT_MAX_CHAIN_HOPS = 10
DEFAULT_MAX_CHAIN_NODES = 12

_PARTIAL_SCOPE_MARKERS = ("partial_page", "primary_only", "truncated")
_UNVERIFIED_NOTE_MARKERS = (
    "未读", "未核实", "待核实", "待验证", "争议", "矛盾", "图片", "部分",
    "unread", "unverified", "pending", "discrepancy", "conflict", "partial", "cropped",
)
_CONFLICT_NOTE_MARKERS = ("争议", "矛盾", "冲突", "待验证", "discrepancy", "conflict", "contradict", "pending")


def _short_json_len(obj: object) -> int:
    return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))


def _node_is_visible(
    conn: sqlite3.Connection,
    graph_id: str,
    kid: str,
    effective_rules: ScopeRules | None,
    *,
    knowledge_dir: Path | None,
    allow_superseded: bool = True,
    cache: dict[tuple[str, bool], tuple[bool, dict[str, object] | None]],
) -> tuple[bool, dict[str, object] | None]:
    key = (kid, allow_superseded)
    if key not in cache:
        ok, _reason, meta = check_knowledge_visibility(
            conn,
            graph_id,
            kid,
            knowledge_dir=knowledge_dir,
            effective_rules=effective_rules,
            require_fresh_sources=False,
            allow_superseded=allow_superseded,
            allow_stale_status=True,
        )
        cache[key] = (ok, meta if isinstance(meta, dict) else None)
    return cache[key]


def _fetch_node_row(conn: sqlite3.Connection, graph_id: str, kid: str) -> tuple | None:
    return conn.execute(
        """
        SELECT knowledge_id, topic, title, kind, status, conditions_json, exceptions_json,
               updated_at, revision, supersedes_id, evidence_scope, unverified_notes_json
        FROM knowledge_items
        WHERE graph_id = ? AND knowledge_id = ?
        """,
        (graph_id, kid),
    ).fetchone()


def _format_chain_node(
    row: tuple,
    *,
    direction: str,
    is_queried: bool,
    is_tail: bool,
    depth: int,
) -> dict[str, Any]:
    kid, tp, title, kind, status, cond_j, exc_j, updated_at, rev, _sup, _evs, _unv = row
    conds = json.loads(cond_j or "[]") if isinstance(cond_j, str) else []
    excs = json.loads(exc_j or "[]") if isinstance(exc_j, str) else []
    node: dict[str, Any] = {
        "id": str(kid)[:8],
        "t": str(title)[:48],
        "k": _COMPACT_KIND.get(str(kind), str(kind)),
        "st": str(status),
        "r": int(rev or 1),
        "dir": direction,
        "depth": depth,
    }
    if is_queried:
        node["queried"] = True
    if is_tail:
        node["chain_tail"] = True
    upd = str(updated_at or "")[:10]
    if upd:
        node["d"] = upd
    if conds:
        node["cond"] = len(conds)
    if excs:
        node["exc"] = len(excs)
    return node


def trace_evolution_chain(
    conn: sqlite3.Connection,
    graph_id: str,
    knowledge_id: str,
    effective_rules: ScopeRules | None,
    *,
    knowledge_dir: Path | None = None,
    max_hops: int = DEFAULT_MAX_CHAIN_HOPS,
    max_nodes: int = DEFAULT_MAX_CHAIN_NODES,
    max_chars: int = 0,
) -> dict[str, Any] | None:
    """Trace bounded, live-permission-filtered `supersedes_id` evolution chain from `knowledge_id`.

    Returns `None` if `knowledge_id` itself is not visible.
    Stops silently at restricted/excluded/withdrawn/isolated/missing nodes (zero side-channel leak).
    """
    eff_hops = max(1, min(int(max_hops or DEFAULT_MAX_CHAIN_HOPS), 25))
    eff_nodes = max(1, min(int(max_nodes or DEFAULT_MAX_CHAIN_NODES), 40))
    vis_cache: dict[tuple[str, bool], tuple[bool, dict[str, object] | None]] = {}

    ok_root, _ = _node_is_visible(
        conn, graph_id, knowledge_id, effective_rules,
        knowledge_dir=knowledge_dir, allow_superseded=True, cache=vis_cache,
    )
    if not ok_root:
        return None
    root_row = _fetch_node_row(conn, graph_id, knowledge_id)
    if root_row is None:
        return None

    rows_by_id: dict[str, tuple] = {knowledge_id: root_row}
    visited: set[str] = {knowledge_id}
    earlier_ids: list[tuple[str, int]] = []  # (id, -hop)
    later_ids: list[tuple[str, int, bool]] = []  # (id, +hop, is_branch)
    branches = 0
    cycle_detected = False
    truncated = False
    truncation_reason = ""

    # 1. Walk backward via `supersedes_id` (bounded by eff_hops & eff_nodes)
    cur_id = knowledge_id
    for hop in range(1, eff_hops + 1):
        cur_row = rows_by_id[cur_id]
        sup_id = str(cur_row[9] or "").strip()
        if not sup_id:
            break
        if sup_id in visited:
            cycle_detected = True
            break
        ok_s, _ = _node_is_visible(
            conn, graph_id, sup_id, effective_rules,
            knowledge_dir=knowledge_dir, allow_superseded=True, cache=vis_cache,
        )
        if not ok_s:
            # Silent stop: NEVER expose restricted/excluded/missing ancestor existence!
            break
        s_row = _fetch_node_row(conn, graph_id, sup_id)
        if s_row is None:
            break
        # Check node budget ONLY AFTER confirming the next ancestor is authorized (zero side-channel).
        if len(visited) >= eff_nodes:
            truncated = True
            truncation_reason = "max_nodes"
            break
        rows_by_id[sup_id] = s_row
        visited.add(sup_id)
        earlier_ids.append((sup_id, -hop))
        cur_id = sup_id
        if hop == eff_hops and str(s_row[9] or "").strip():
            # Only flag truncation if the NEXT visible node actually exists and is authorized.
            nxt_sup = str(s_row[9] or "").strip()
            if nxt_sup not in visited:
                ok_n, _ = _node_is_visible(
                    conn, graph_id, nxt_sup, effective_rules,
                    knowledge_dir=knowledge_dir, allow_superseded=True, cache=vis_cache,
                )
                if ok_n:
                    truncated = True
                    truncation_reason = "max_hops"

    # 2. Walk forward BFS along authorized incoming `supersedes_id` links
    queue: list[tuple[str, int, bool]] = [(knowledge_id, 0, False)]
    visible_children: dict[str, list[str]] = defaultdict(list)
    while queue:
        cid, cdepth, is_br = queue.pop(0)
        raw_ch = conn.execute(
            """
            SELECT knowledge_id FROM knowledge_items
            WHERE graph_id = ? AND supersedes_id = ?
            ORDER BY updated_at ASC, knowledge_id ASC
            """,
            (graph_id, cid),
        ).fetchall()
        if cdepth >= eff_hops:
            # Check if there is at least one authorized unvisited child beyond eff_hops.
            for (ch_id,) in raw_ch:
                ch_s = str(ch_id)
                if ch_s in visited:
                    continue
                ok_c, _ = _node_is_visible(
                    conn, graph_id, ch_s, effective_rules,
                    knowledge_dir=knowledge_dir, allow_superseded=True, cache=vis_cache,
                )
                if ok_c:
                    truncated = True
                    truncation_reason = truncation_reason or "max_hops"
                    break
            continue

        auth_ch: list[str] = []
        for (ch_id,) in raw_ch:
            ch_s = str(ch_id)
            if ch_s in visited:
                if ch_s == knowledge_id or ch_s in dict(earlier_ids):
                    cycle_detected = True
                continue
            ok_c, _ = _node_is_visible(
                conn, graph_id, ch_s, effective_rules,
                knowledge_dir=knowledge_dir, allow_superseded=True, cache=vis_cache,
            )
            if ok_c:
                auth_ch.append(ch_s)

        if len(auth_ch) > 1:
            branches += len(auth_ch) - 1
        for idx, ch_s in enumerate(auth_ch):
            if len(visited) >= eff_nodes:
                truncated = True
                truncation_reason = truncation_reason or "max_nodes"
                break
            c_row = _fetch_node_row(conn, graph_id, ch_s)
            if c_row is None:
                continue
            rows_by_id[ch_s] = c_row
            visited.add(ch_s)
            visible_children[cid].append(ch_s)
            child_is_br = is_br or (idx > 0)
            later_ids.append((ch_s, cdepth + 1, child_is_br))
            queue.append((ch_s, cdepth + 1, child_is_br))

    # Determine visible tail nodes (only nodes with NO authorized forward child).
    tail_set: set[str] = set()
    if not visible_children.get(knowledge_id) and not any(
        d == 1 for _, d, _ in later_ids
    ):
        tail_set.add(knowledge_id)
    for lid, _d, _b in later_ids:
        if not visible_children.get(lid):
            tail_set.add(lid)

    # Order chronologically from earliest visible ancestor -> queried -> later/branches.
    ordered_nodes: list[dict[str, Any]] = []
    for eid, depth in reversed(earlier_ids):
        ordered_nodes.append(_format_chain_node(
            rows_by_id[eid], direction="earlier", is_queried=False, is_tail=False, depth=depth,
        ))
    ordered_nodes.append(_format_chain_node(
        rows_by_id[knowledge_id],
        direction="queried",
        is_queried=True,
        is_tail=(knowledge_id in tail_set and not truncated),
        depth=0,
    ))
    for lid, depth, is_br in later_ids:
        ordered_nodes.append(_format_chain_node(
            rows_by_id[lid],
            direction="branch" if is_br else "later",
            is_queried=False,
            is_tail=(lid in tail_set and not truncated),
            depth=depth,
        ))

    # Optional char-budget trim (keeps queried node + immediate neighbors first).
    if max_chars > 0:
        while len(ordered_nodes) > 1 and _short_json_len(ordered_nodes) > max_chars:
            # Drop farthest non-queried node
            drop_idx = max(
                (i for i, n in enumerate(ordered_nodes) if not n.get("queried")),
                key=lambda i: abs(int(ordered_nodes[i]["depth"])),
            )
            ordered_nodes.pop(drop_idx)
            truncated = True
            truncation_reason = truncation_reason or "max_chars"

    out_earlier = sum(1 for n in ordered_nodes if n["dir"] == "earlier")
    out_later = sum(1 for n in ordered_nodes if n["dir"] in ("later", "branch"))
    out: dict[str, Any] = {
        "chain_len": len(ordered_nodes),
        "earlier": out_earlier,
        "later": out_later,
        "branches": branches,
        "date_basis": "record_updated_not_event_time",
        "tail_note": "chain_tail_neq_most_correct",
        "nodes": ordered_nodes,
    }
    if cycle_detected:
        out["cycle_detected"] = True
    if truncated:
        out["chain_truncated"] = True
        out["truncation_reason"] = truncation_reason
    return out


def _read_coverage_map(paths: StoragePaths, graph_id: str) -> dict[str, dict[str, Any]]:
    cov_fp = paths.cache_root / f"read_coverage_{graph_id}.json"
    if not cov_fp.is_file():
        return {}
    try:
        raw = json.loads(cov_fp.read_text(encoding="utf-8"))
        pages = raw.get("pages") if isinstance(raw, dict) else None
        return pages if isinstance(pages, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _load_env_b_topic_evidence(
    paths: StoragePaths,
    graph_id: str,
    topic_kids: set[str],
) -> dict[str, Any] | None:
    """Strictly optional sidecar structured-evidence summary (ZERO external process calls!).

    Returns `None` when structured_research is disabled or absent (zero bytes for Env A).
    """
    sr_dir = paths.data_root / "structured_research"
    cfg_fp = sr_dir / "config.json"
    if not cfg_fp.is_file():
        return None
    try:
        cfg_raw = json.loads(cfg_fp.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(cfg_raw, dict):
        return None
    mode = str(cfg_raw.get("mode", "disabled"))
    if mode == "disabled":
        return None
    allowed_g = cfg_raw.get("allowed_graphs") or []
    graph_enabled = graph_id in allowed_g or "*" in allowed_g
    if not graph_enabled:
        return None

    ev_fp = sr_dir / f"evidence_links_{graph_id}.json"
    linked = 0
    review_cnt = 0
    data_upd = 0
    vocab_chg = 0
    if ev_fp.is_file():
        try:
            ev_raw = json.loads(ev_fp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            ev_raw = {}
        if isinstance(ev_raw, dict):
            for kid, bucket in ev_raw.items():
                if kid not in topic_kids or not isinstance(bucket, list):
                    continue
                for b in bucket:
                    if not isinstance(b, dict):
                        continue
                    linked += 1
                    fr = str(b.get("evidence_freshness") or "")
                    if fr == "review_suggested":
                        review_cnt += 1
                    elif fr == "data_updated":
                        data_upd += 1
                    elif fr == "vocab_changed":
                        vocab_chg += 1
    out: dict[str, Any] = {
        "mode": mode,
        "graph_enabled": True,
        "linked_studies": linked,
        "note": "raw_records_separate_from_understood_knowledge",
    }
    if review_cnt:
        out["review_suggested"] = review_cnt
    if data_upd:
        out["data_updated"] = data_upd
    if vocab_chg:
        out["vocab_changed"] = vocab_chg
    return out


def _compact_extra_gist(conds: list[str], excs: list[str]) -> str:
    """Return ONLY non-redundant condition/exception cues (empty when none exist)."""
    parts: list[str] = []
    if conds:
        parts.append(f"条件:{str(conds[0])[:18]}")
    if excs:
        parts.append(f"例外:{str(excs[0])[:18]}")
    return " · ".join(parts)


def build_topic_nav_and_boundary(
    conn: sqlite3.Connection,
    paths: StoragePaths,
    graph_id: str,
    topic: str,
    effective_rules: ScopeRules | None,
    *,
    include_candidates: bool = True,
    candidates_only: bool = False,
    max_series: int = 8,
    max_chars: int = 2800,
) -> dict[str, Any]:
    """Build semantic topic navigation + 3-layer topic-scoped learning boundary (read-only).

    Never scans unrelated topics or dumps global `catalog_only` counts as topic gaps.
    Never leaks `exclude` items via counts, booleans, titles, IDs, or relationships.
    """
    tp_clean = (topic or "").strip()
    if not tp_clean:
        return {"ok": False, "error": "topic_required_for_nav"}

    statuses = ["candidate"] if candidates_only else (["active", "candidate", "stale"] if include_candidates else ["active", "stale"])
    st_ph = ",".join("?" for _ in statuses)
    raw_rows = conn.execute(
        f"""
        SELECT knowledge_id, topic, title, content, kind, status, conditions_json, exceptions_json,
               updated_at, revision, supersedes_id, evidence_scope, unverified_notes_json
        FROM knowledge_items
        WHERE graph_id = ? AND topic = ? AND status IN ({st_ph})
        ORDER BY CASE WHEN kind='manual_correction' THEN 0 WHEN kind='user_principle' THEN 1 ELSE 2 END,
                 updated_at DESC, knowledge_id ASC
        """,
        (graph_id, tp_clean, *statuses),
    ).fetchall()

    vis_cache: dict[tuple[str, bool], tuple[bool, dict[str, object] | None]] = {}
    items: list[dict[str, Any]] = []
    for row in raw_rows:
        kid = str(row[0])
        ok_v, _ = _node_is_visible(
            conn, graph_id, kid, effective_rules,
            knowledge_dir=paths.knowledge_dir, allow_superseded=False, cache=vis_cache,
        )
        if not ok_v:
            continue
        conds = json.loads(row[6] or "[]")
        excs = json.loads(row[7] or "[]")
        unv = json.loads(row[12] or "[]")
        kind = str(row[4])
        status = str(row[5])
        layer = infer_knowledge_layer(tp_clean, unv, kind, title=str(row[2]))
        items.append({
            "knowledge_id": kid,
            "id": kid[:8],
            "title": str(row[2]),
            "kind": kind,
            "status": status,
            "layer": layer,
            "conditions": conds,
            "exceptions": excs,
            "updated_at": str(row[8] or "")[:10],
            "revision": int(row[9] or 1),
            "supersedes_id": str(row[10] or ""),
            "evidence_scope": str(row[11] or "full"),
            "unverified_notes": unv,
        })

    # Authorized superseded history count in this topic (live permission checked!)
    sup_rows = conn.execute(
        "SELECT knowledge_id FROM knowledge_items WHERE graph_id = ? AND topic = ? AND status = 'superseded'",
        (graph_id, tp_clean),
    ).fetchall()
    auth_sup_cnt = 0
    for (skid,) in sup_rows:
        ok_sup, _ = _node_is_visible(
            conn, graph_id, str(skid), effective_rules,
            knowledge_dir=paths.knowledge_dir, allow_superseded=True, cache=vis_cache,
        )
        if ok_sup:
            auth_sup_cnt += 1

    # Fetch sources & image evidence strictly for visible items
    vis_kids = {it["knowledge_id"] for it in items}
    sources_by_kid: dict[str, list[tuple[str, str]]] = defaultdict(list)
    imgs_by_page: dict[str, list[str]] = defaultdict(list)
    if vis_kids:
        k_list = sorted(vis_kids)
        for i in range(0, len(k_list), 400):
            ch = k_list[i : i + 400]
            ph = ",".join("?" for _ in ch)
            for kid, sp, role in conn.execute(
                f"SELECT knowledge_id, source_page, role FROM knowledge_sources WHERE graph_id = ? AND knowledge_id IN ({ph})",
                (graph_id, *ch),
            ).fetchall():
                sp_s = str(sp)
                if not is_dialogue_source(sp_s) and effective_rules is not None and not can_read_body(classify_page(sp_s, effective_rules)):
                    continue
                sources_by_kid[str(kid)].append((sp_s, str(role)))
            for kid, sp, ev_st in conn.execute(
                f"SELECT knowledge_id, source_page, evidence_status FROM image_evidence WHERE graph_id = ? AND knowledge_id IN ({ph})",
                (graph_id, *ch),
            ).fetchall():
                sp_s = str(sp)
                if effective_rules is not None and not can_read_body(classify_page(sp_s, effective_rules)):
                    continue
                imgs_by_page[sp_s].append(str(ev_st))

    by_id = {it["knowledge_id"]: it for it in items}
    primary_page_of: dict[str, str] = {}
    for kid, sl in sources_by_kid.items():
        prim = next((sp for sp, rl in sl if rl == "primary"), sl[0][0] if sl else "")
        if prim:
            primary_page_of[kid] = prim

    # --- Part A: Semantic experience series (NOT just counts!) ---
    series_list: list[dict[str, Any]] = []
    assigned: set[str] = set()

    # 1. Evolution families connected via explicit `supersedes_id` inside this topic
    adj: dict[str, set[str]] = defaultdict(set)
    for it in items:
        kid = it["knowledge_id"]
        sup = it["supersedes_id"]
        if sup and sup in by_id:
            adj[kid].add(sup)
            adj[sup].add(kid)
    for it in items:
        kid = it["knowledge_id"]
        if kid in assigned or not adj.get(kid):
            continue
        comp: list[str] = []
        stk = [kid]
        while stk:
            cur = stk.pop()
            if cur in assigned:
                continue
            assigned.add(cur)
            comp.append(cur)
            stk.extend(adj.get(cur, ()))
        if len(comp) < 2:
            assigned.discard(kid)
            continue
        # Order roughly earliest -> latest by supersedes parent relation
        comp_set = set(comp)
        roots = [x for x in comp if by_id[x]["supersedes_id"] not in comp_set]
        ordered: list[str] = []
        seen_o: set[str] = set()
        queue = sorted(roots) if roots else [sorted(comp)[0]]
        while queue:
            u = queue.pop(0)
            if u in seen_o:
                continue
            seen_o.add(u)
            ordered.append(u)
            nxts = sorted([v for v in adj[u] if v not in seen_o and by_id[v]["supersedes_id"] == u])
            queue.extend(nxts)
        for x in sorted(comp):
            if x not in seen_o:
                ordered.append(x)
        # Compute visible branch count inside this component (never crown an arbitrary UUID leaf).
        comp_branches = 0
        for u in ordered:
            ch_cnt = sum(1 for v in adj[u] if by_id[v]["supersedes_id"] == u)
            if ch_cnt > 1:
                comp_branches += ch_cnt - 1
        head_it = by_id[ordered[0]]
        if comp_branches > 0:
            ev_entry: dict[str, Any] = {
                "kind": "evolution",
                "label": f"{head_it['title'][:22]}（{comp_branches + 1}分支）",
                "count": len(ordered),
                "branches": comp_branches,
                "ids": [by_id[x]["id"] for x in ordered[:3]],
                "hint": "trace_chain",
            }
            extra_notes = [
                f"{by_id[x]['title'][:12]}:{_compact_extra_gist(by_id[x]['conditions'], by_id[x]['exceptions'])}"
                for x in ordered
                if _compact_extra_gist(by_id[x]["conditions"], by_id[x]["exceptions"])
            ]
            if extra_notes:
                ev_entry["gist"] = "；".join(extra_notes[:2])
        else:
            tail_it = by_id[ordered[-1]]
            ev_entry = {
                "kind": "evolution",
                "label": f"{head_it['title'][:22]} → {tail_it['title'][:22]}",
                "count": len(ordered),
                "ids": [head_it["id"], tail_it["id"]] if len(ordered) >= 2 else [head_it["id"]],
                "hint": "trace_chain",
            }
            ev_gist = _compact_extra_gist(tail_it["conditions"], tail_it["exceptions"])
            if ev_gist:
                ev_entry["gist"] = ev_gist
        series_list.append(ev_entry)

    # 2. Existing `layer:map` navigation anchors
    for it in items:
        kid = it["knowledge_id"]
        if kid in assigned or it["layer"] != "map":
            continue
        assigned.add(kid)
        map_entry: dict[str, Any] = {
            "kind": "map",
            "label": it["title"][:40],
            "count": 1,
            "ids": [it["id"]],
        }
        m_gist = _compact_extra_gist(it["conditions"], it["exceptions"])
        if m_gist:
            map_entry["gist"] = m_gist
        if it["status"] != "active":
            map_entry["st"] = it["status"]
        series_list.append(map_entry)

    # 3. Group remaining items sharing the same authorized primary source page (when >=2)
    by_page_grp: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for it in items:
        kid = it["knowledge_id"]
        if kid in assigned:
            continue
        pp = primary_page_of.get(kid, "")
        if pp and not is_dialogue_source(pp):
            by_page_grp[pp].append(it)
    for pp, grp in sorted(by_page_grp.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        if len(grp) >= 2:
            for it in grp:
                assigned.add(it["knowledge_id"])
            series_list.append({
                "kind": "source_group",
                "label": f"{pp}（{len(grp)}条同源）",
                "gist": "；".join(g["title"][:20] for g in grp[:3]),
                "count": len(grp),
                "ids": [g["id"] for g in grp[:3]],
                "non_independent_note": True,
            })

    # 4. Standalone singletons (manual corrections & principles first)
    for it in items:
        kid = it["knowledge_id"]
        if kid in assigned:
            continue
        assigned.add(kid)
        entry: dict[str, Any] = {
            "kind": _COMPACT_KIND.get(it["kind"], it["kind"]),
            "label": it["title"][:40],
            "ids": [it["id"]],
        }
        s_gist = _compact_extra_gist(it["conditions"], it["exceptions"])
        if s_gist:
            entry["gist"] = s_gist
        if it["status"] != "active":
            entry["st"] = it["status"]
        series_list.append(entry)

    # Cap series cleanly under max_series
    omitted_series = max(0, len(series_list) - max(1, max_series))
    shown_series = series_list[: max(1, max_series)]

    # --- Part B: Authorized 1-hop related topics (shared authorized source page) ---
    auth_note_pages = sorted({
        sp for sl in sources_by_kid.values() for sp, _ in sl if not is_dialogue_source(sp)
    })
    related_topics: list[str] = []
    if auth_note_pages:
        ph = ",".join("?" for _ in auth_note_pages)
        rel_statuses = ["candidate"] if candidates_only else (["active"] if not include_candidates else ["active", "candidate"])
        r_ph = ",".join("?" for _ in rel_statuses)
        rel_rows = conn.execute(
            f"""
            SELECT DISTINCT ki.topic, ki.knowledge_id
            FROM knowledge_items ki
            JOIN knowledge_sources ks ON ks.knowledge_id = ki.knowledge_id AND ks.graph_id = ki.graph_id
            WHERE ki.graph_id = ? AND ki.topic != ? AND ki.status IN ({r_ph})
              AND ks.source_page IN ({ph})
            ORDER BY ki.topic ASC, ki.knowledge_id ASC
            """,
            (graph_id, tp_clean, *rel_statuses, *auth_note_pages),
        ).fetchall()
        seen_rt: set[str] = set()
        for r_tp, r_kid in rel_rows:
            rt_s = str(r_tp)
            if rt_s in seen_rt:
                continue
            ok_r, _ = _node_is_visible(
                conn, graph_id, str(r_kid), effective_rules,
                knowledge_dir=paths.knowledge_dir, allow_superseded=False, cache=vis_cache,
            )
            if ok_r:
                seen_rt.add(rt_s)
                related_topics.append(rt_s)
            if len(related_topics) >= 5:
                break

    # --- Part C: 3-Layer topic-scoped learning boundary (NO fake mastery %, NO global noise!) ---
    cat_info: dict[str, tuple[str, int, str]] = {}
    if auth_note_pages:
        for i in range(0, len(auth_note_pages), 400):
            ch = auth_note_pages[i : i + 400]
            ph = ",".join("?" for _ in ch)
            for pg, st_v, sz, p_fp in conn.execute(
                f"SELECT page, status, size_bytes, primary_fingerprint FROM catalog_state WHERE graph_id = ? AND page IN ({ph})",
                (graph_id, *ch),
            ).fetchall():
                cat_info[str(pg)] = (str(st_v), int(sz or 0), str(p_fp or ""))

    read_cov = _read_coverage_map(paths, graph_id)
    partial_pages: list[str] = []
    stale_pages: list[str] = []
    cov_recorded = 0
    for sp in auth_note_pages:
        cst, _sz, cur_pfp = cat_info.get(sp, ("unknown", 0, ""))
        if cst in ("stale", "read_failed"):
            stale_pages.append(sp)
        rc = read_cov.get(sp)
        if isinstance(rc, dict):
            cov_recorded += 1
            rc_pfp = str(rc.get("primary_fp") or "")
            if rc_pfp and cur_pfp and rc_pfp != cur_pfp and sp not in stale_pages:
                stale_pages.append(sp)
            if rc.get("complete") is False or rc.get("refs_complete") is False:
                partial_pages.append(sp)
    for it in items:
        if any(m in it["evidence_scope"] for m in _PARTIAL_SCOPE_MARKERS):
            pp = primary_page_of.get(it["knowledge_id"], "")
            if pp and pp not in partial_pages and not is_dialogue_source(pp):
                partial_pages.append(pp)

    img_total = sum(len(v) for v in imgs_by_page.values())
    img_changed = sum(1 for v in imgs_by_page.values() for st in v if st in ("changed", "missing"))
    partial_or_unverified: list[str] = []
    unresolved_items: list[str] = []
    for it in items:
        notes_joined = " ".join(str(n) for n in it["unverified_notes"]).lower()
        ev_sc = it["evidence_scope"]
        if any(m in ev_sc for m in _PARTIAL_SCOPE_MARKERS) or any(m in notes_joined for m in _UNVERIFIED_NOTE_MARKERS):
            partial_or_unverified.append(it["title"][:28])
        if it["status"] == "candidate" and any(m in notes_joined for m in _CONFLICT_NOTE_MARKERS):
            unresolved_items.append(it["title"][:28])

    # Authorized checkpoint pending overlap strictly for THIS topic's pages
    ckpts = list_checkpoints(paths, graph_id=graph_id, conn=conn, effective_rules=effective_rules)
    topic_page_set = set(auth_note_pages)
    ckpt_pending_overlap: list[str] = []
    for ck in ckpts[:4]:
        tid = str(ck.get("task_id") or "").strip()
        if not tid:
            continue
        full_ck = show_checkpoint(paths, tid, conn=conn, effective_rules=effective_rules)
        if not isinstance(full_ck, dict):
            continue
        for pp in (full_ck.get("pending_pages") or []):
            pp_s = str(pp)
            if pp_s in topic_page_set and pp_s not in ckpt_pending_overlap:
                ckpt_pending_overlap.append(pp_s)

    dialogue_cnt = sum(1 for it in items if any(is_dialogue_source(sp) for sp, _ in sources_by_kid.get(it["knowledge_id"], [])))
    has_raw_cases = any(it["kind"] == "case" for it in items)
    summary_only_hint = bool(items) and all(it["layer"] == "map" or it["status"] == "candidate" for it in items) and not has_raw_cases

    boundary: dict[str, Any] = {
        "evidence": {
            "source_pages": len(auth_note_pages),
            "dialogue_items": dialogue_cnt,
            "read_coverage_pages_known": cov_recorded if cov_recorded > 0 else "unknown",
            "partial_pages": partial_pages[:5],
            "stale_or_failed_pages": stale_pages[:5],
            "tracked_img_evidence": img_total,
            "img_changed_or_missing": img_changed,
            "has_raw_cases": has_raw_cases,
            "summary_only_hint": summary_only_hint,
        },
        "gaps": {
            "pending_candidates": sum(1 for it in items if it["status"] == "candidate"),
            "partial_or_unverified": partial_or_unverified[:5],
            "unresolved_items": unresolved_items[:3],
            "checkpoint_pending_overlap": ckpt_pending_overlap[:5],
            "scope_completeness": "unknown",
        },
        "understanding": {
            "status": "unverified_by_program",
            "note": "counts_and_hashes_neq_full_read_or_mastery",
        },
    }
    if img_total == 0:
        boundary["evidence"]["img_note"] = "zero_tracked_neq_no_images"
    if cov_recorded == 0:
        boundary["evidence"]["read_cov_note"] = "no_cache_neq_unread"

    counts = {
        "formal": sum(1 for it in items if it["status"] == "active" and it["kind"] != "manual_correction"),
        "candidate": sum(1 for it in items if it["status"] == "candidate"),
        "correction": sum(1 for it in items if it["kind"] == "manual_correction"),
        "stale": sum(1 for it in items if it["status"] == "stale"),
        "superseded_history": auth_sup_cnt,
    }

    out: dict[str, Any] = {
        "ok": True,
        "mode": "topic_nav",
        "role": "navigation_and_boundary_hint_not_complete_truth",
        "topic": tp_clean,
        "counts": counts,
        "series": shown_series,
        "omitted_series": omitted_series,
        "boundary": boundary,
    }
    if related_topics:
        out["related_topics"] = related_topics
    if auth_sup_cnt > 0:
        out["history_hint"] = f"{auth_sup_cnt} superseded item(s); use --include-superseded to inspect read-only"

    sr_ev = _load_env_b_topic_evidence(paths, graph_id, vis_kids)
    if sr_ev is not None:
        out["structured_evidence"] = sr_ev

    # Enforce char budget cleanly without hiding understanding status or unknown scope.
    while shown_series and _short_json_len(out) > max_chars:
        shown_series.pop()
        out["omitted_series"] = int(out["omitted_series"]) + 1
        out["truncated"] = True
    if omitted_series > 0:
        out["truncated"] = True
    return out


def recall_superseded_history(
    conn: sqlite3.Connection,
    graph_id: str,
    effective_rules: ScopeRules | None,
    *,
    knowledge_dir: Path | None = None,
    topic: str | None = None,
    query: str | None = None,
    target_ids: list[str] | None = None,
    limit: int = 10,
    max_chars: int = 4000,
    compact: bool = True,
) -> list[dict[str, Any]]:
    """Read-only retrieval of authorized `status='superseded'` historical entries.

    NEVER alters DB status, NEVER mixes into active `items`/`candidates`, and enforces live
    `check_knowledge_visibility(..., allow_superseded=True)` on EVERY row (so revoked/excluded/
    withdrawn/isolated sources never leak even via historical lookup).
    """
    clauses = ["graph_id = ?", "status = 'superseded'"]
    params: list[object] = [graph_id]
    if topic and topic.strip():
        clauses.append("topic = ?")
        params.append(topic.strip())
    rows = conn.execute(
        f"""
        SELECT knowledge_id, topic, title, content, kind, status, conditions_json, exceptions_json,
               updated_at, revision, supersedes_id, evidence_scope, unverified_notes_json
        FROM knowledge_items
        WHERE {' AND '.join(clauses)}
        ORDER BY updated_at DESC, knowledge_id ASC
        LIMIT 200
        """,
        tuple(params),
    ).fetchall()

    norm_targets = [str(x).strip().lower() for x in (target_ids or []) if str(x).strip()]
    q_cf = (query or "").strip().casefold()
    vis_cache: dict[tuple[str, bool], tuple[bool, dict[str, object] | None]] = {}
    auth_rows: list[tuple] = []
    for row in rows:
        kid = str(row[0])
        if norm_targets and not any(kid.lower().startswith(nt) for nt in norm_targets):
            continue
        ok_v, _ = _node_is_visible(
            conn, graph_id, kid, effective_rules,
            knowledge_dir=knowledge_dir, allow_superseded=True, cache=vis_cache,
        )
        if ok_v:
            auth_rows.append(row)
    short_id_map = _compute_short_id_map([str(r[0]) for r in auth_rows], min_len=8)
    out: list[dict[str, Any]] = []
    used = 0
    for row in auth_rows:
        kid = str(row[0])
        tp, title, content = str(row[1]), str(row[2]), str(row[3])
        conds = json.loads(row[6] or "[]")
        excs = json.loads(row[7] or "[]")
        if q_cf and not norm_targets:
            hay = f"{tp}\n{title}\n{content}\n{' '.join(conds)}\n{' '.join(excs)}".casefold()
            if q_cf not in hay:
                continue
        src_row = conn.execute(
            "SELECT source_page FROM knowledge_sources WHERE graph_id = ? AND knowledge_id = ? ORDER BY CASE WHEN role='primary' THEN 0 ELSE 1 END LIMIT 1",
            (graph_id, kid),
        ).fetchone()
        sp = str(src_row[0]) if src_row else ""
        if compact:
            item: dict[str, Any] = {
                "id": short_id_map.get(kid, kid[:8]),
                "t": title,
                "c": content,
                "k": _COMPACT_KIND.get(str(row[4]), str(row[4])),
                "st": "superseded",
                "tp": tp,
                "s": sp,
                "r": int(row[9] or 1),
                "d": str(row[8] or "")[:10],
                "date_basis": "record_updated_not_event_time",
            }
            if conds:
                item["cond"] = conds
            if excs:
                item["exc"] = excs
        else:
            item = {
                "knowledge_id": kid,
                "topic": tp,
                "title": title,
                "content": content,
                "kind": str(row[4]),
                "status": "superseded",
                "source_page": sp,
                "revision": int(row[9] or 1),
                "updated_at": str(row[8] or ""),
                "date_basis": "record_updated_not_event_time",
                "supersedes_id": str(row[10] or ""),
                "conditions": conds,
                "exceptions": excs,
            }
        sz = _short_json_len(item)
        if out and max_chars > 0 and used + sz > max_chars:
            break
        out.append(item)
        used += sz
        if len(out) >= max(1, limit):
            break
    return out

