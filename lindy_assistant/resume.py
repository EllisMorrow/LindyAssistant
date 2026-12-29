"""WP4 dynamic read-only cognitive overview, permission-safe state token, and deterministic 1-hop links.

Design guarantees:
- Pure Python stdlib; ZERO model loading, ZERO disk graph scan, ZERO DB writes (`mode=ro` compatible).
- ZERO new SQLite tables or schema bump (reuses `knowledge_items`, `knowledge_sources`,
  `image_evidence`, `catalog_state`, persisted rules, and checkpoints).
- Strict permission ceiling: excluded, withdrawn, isolated, and dynamically revoked items are
  NEVER included in `state_token`, `maps`, `principles`, `relations`, or `recent_revisions`.
- Explicit epistemic separation: `candidate`, `formal`, `manual_correction`, `historical_view`,
  and `ai_inference` are always clearly labeled; never promotes guesses to formal principles.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

from .checkpoints import list_checkpoints
from .knowledge import (
    _item_sources,
    check_knowledge_visibility,
    infer_knowledge_layer,
    is_dialogue_source,
)
from .paths import StoragePaths, read_instance_id
from .scope import ScopeRules, can_read_body, classify_page, compute_rules_hash

_DAILY_DEFAULT_MAX_CHARS = 1800
_DEEP_DEFAULT_MAX_CHARS = 5000


def _collect_visible_items(
    conn: sqlite3.Connection,
    graph_id: str,
    effective_rules: ScopeRules | None,
    knowledge_dir: Path | None = None,
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """Return `(visible_items, hidden_count_unused)` using live authoritative visibility checks."""
    rows = conn.execute(
        """
        SELECT knowledge_id, topic, title, kind, status, conditions_json, exceptions_json,
               revision, supersedes_id, unverified_notes_json, updated_at, evidence_scope
        FROM knowledge_items
        WHERE graph_id = ? AND status IN ('active', 'candidate')
        ORDER BY updated_at DESC, knowledge_id ASC
        """,
        (graph_id,),
    ).fetchall()
    visible: list[dict[str, object]] = []
    img_rows_all = conn.execute(
        """
        SELECT knowledge_id, relative_path, content_hash, evidence_status
        FROM image_evidence
        WHERE graph_id = ?
        ORDER BY knowledge_id, relative_path
        """,
        (graph_id,),
    ).fetchall()
    imgs_by_kid: dict[str, list[tuple[str, str, str]]] = {}
    for ikid, relp, chash, est in img_rows_all:
        imgs_by_kid.setdefault(str(ikid), []).append((str(relp), str(chash or ""), str(est or "")))

    for r in rows:
        kid = str(r[0])
        ok_vis, _reason, meta = check_knowledge_visibility(
            conn,
            graph_id,
            kid,
            knowledge_dir=knowledge_dir,
            effective_rules=effective_rules,
            require_fresh_sources=False,
            allow_superseded=False,
            allow_stale_status=True,
        )
        if not ok_vis:
            continue
        unv = json.loads(r[9] or "[]") if isinstance(r[9], str) else []
        conds = json.loads(r[5] or "[]") if isinstance(r[5], str) else []
        excs = json.loads(r[6] or "[]") if isinstance(r[6], str) else []
        kind = str(r[3])
        status = str(r[4])
        ev_scope = str(r[11] or "")
        is_legacy_ai = bool(meta.get("legacy_unapproved_ai")) if isinstance(meta, dict) else False
        if not is_legacy_ai and kind == "ai_inference" and status == "active":
            is_legacy_ai = True
        layer = infer_knowledge_layer(str(r[1]), unv, kind, str(r[2]))
        visible.append({
            "knowledge_id": kid,
            "topic": str(r[1]),
            "title": str(r[2]),
            "kind": kind,
            "status": status,
            "layer": layer,
            "conditions_count": len(conds),
            "exceptions_count": len(excs),
            "revision": int(r[7] or 1),
            "supersedes_id": str(r[8] or ""),
            "unverified_notes": unv if isinstance(unv, list) else [],
            "updated_at": str(r[10] or ""),
            "evidence_scope": ev_scope,
            "legacy_unapproved_ai": is_legacy_ai,
            "stale": bool(meta.get("source_stale")) if isinstance(meta, dict) else False,
            "images": imgs_by_kid.get(kid, []),
        })
    return visible, []


def compute_visible_state_token(
    conn: sqlite3.Connection,
    graph_id: str,
    effective_rules: ScopeRules | None,
    *,
    visible_items: list[dict[str, object]] | None = None,
    checkpoints: list[dict[str, object]] | None = None,
    knowledge_dir: Path | None = None,
) -> str:
    """Permission-safe 16-hex token detecting same-count revisions, swaps, withdrawals, and rule changes.

    Only hashes ALREADY-AUTHORIZED visible state; mutations to already-excluded items never alter it.
    """
    if visible_items is None:
        visible_items, _ = _collect_visible_items(conn, graph_id, effective_rules, knowledge_dir=knowledge_dir)
    canon_items = sorted(
        (
            str(it["knowledge_id"]),
            int(it["revision"]),
            str(it["status"]),
            str(it["kind"]),
            str(it["topic"]),
            str(it["updated_at"]),
            bool(it.get("stale")),
            tuple(it.get("images") or ()),
        )
        for it in visible_items
    )
    canon_ckpts = sorted(
        (
            str(c.get("task_id") or ""),
            int(c.get("revision") or 0),
            str(c.get("status") or ""),
            bool(c.get("restricted_free_text")),
        )
        for c in (checkpoints or [])
    )
    payload = {
        "graph_id": graph_id,
        "rules_hash": compute_rules_hash(effective_rules),
        "items": canon_items,
        "checkpoints": canon_ckpts,
    }
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def build_1hop_relations(
    conn: sqlite3.Connection,
    graph_id: str,
    target_ids: list[str],
    effective_rules: ScopeRules | None,
    *,
    knowledge_dir: Path | None = None,
    max_per_item: int = 6,
) -> dict[str, dict[str, object]]:
    """Return deterministic, permission-filtered 1-hop links for the requested authorized knowledge IDs.

    Reuses ONLY existing structural facts (`supersedes_id`, `manual_correction` on same page,
    same `(source_page, source_block_id)` duplicate-source peers, and exception counts).
    Never invents speculative semantic edges or elevates credibility.
    """
    out: dict[str, dict[str, object]] = {}
    if not target_ids:
        return out

    # Pre-check visibility cache so we never leak restricted target or neighbor metadata.
    vis_cache: dict[str, tuple[bool, dict[str, object] | None]] = {}

    def _is_vis(kid: str, *, allow_sup: bool = True) -> bool:
        key = f"{kid}:{int(allow_sup)}"
        if key not in vis_cache:
            ok_v, _r, _m = check_knowledge_visibility(
                conn,
                graph_id,
                kid,
                knowledge_dir=knowledge_dir,
                effective_rules=effective_rules,
                require_fresh_sources=False,
                allow_superseded=allow_sup,
                allow_stale_status=True,
            )
            vis_cache[key] = (ok_v, _m if isinstance(_m, dict) else None)
        return vis_cache[key][0]

    def _brief(row) -> dict[str, object]:
        return {
            "id": str(row[0])[:8],
            "k": str(row[1]),
            "st": str(row[2]),
            "r": int(row[3] or 1),
            "t": str(row[4])[:48],
        }

    for tid in target_ids:
        if not _is_vis(tid, allow_sup=True):
            continue
        trow = conn.execute(
            "SELECT knowledge_id, supersedes_id, exceptions_json FROM knowledge_items WHERE graph_id = ? AND knowledge_id = ?",
            (graph_id, tid),
        ).fetchone()
        if trow is None:
            continue
        links: list[dict[str, object]] = []
        seen_rel: set[tuple[str, str]] = set()

        # 1. Outgoing supersedes
        sup_id = str(trow[1] or "")
        if sup_id and _is_vis(sup_id, allow_sup=True):
            sr = conn.execute(
                "SELECT knowledge_id, kind, status, revision, title FROM knowledge_items WHERE graph_id = ? AND knowledge_id = ?",
                (graph_id, sup_id),
            ).fetchone()
            if sr:
                links.append({"rel": "supersedes", **_brief(sr)})
                seen_rel.add(("supersedes", str(sr[0])))

        # 2. Incoming superseded_by
        in_rows = conn.execute(
            """
            SELECT knowledge_id, kind, status, revision, title
            FROM knowledge_items
            WHERE graph_id = ? AND supersedes_id = ? AND status IN ('active', 'candidate')
            ORDER BY updated_at DESC
            LIMIT 8
            """,
            (graph_id, tid),
        ).fetchall()
        for ir in in_rows:
            ikid = str(ir[0])
            if _is_vis(ikid, allow_sup=False):
                links.append({"rel": "superseded_by", **_brief(ir)})
                seen_rel.add(("superseded_by", ikid))

        # 3. Same-source manual corrections & same-(page, block) duplicate-source peers
        srcs = _item_sources(conn, tid)
        note_pages = sorted({str(s["source_page"]) for s in srcs if not is_dialogue_source(str(s["source_page"]))})
        # Filter to authorized pages only
        if effective_rules is not None:
            note_pages = [p for p in note_pages if can_read_body(classify_page(p, effective_rules))]
        if note_pages:
            ph = ",".join("?" for _ in note_pages)
            corr_rows = conn.execute(
                f"""
                SELECT DISTINCT ki.knowledge_id, ki.kind, ki.status, ki.revision, ki.title
                FROM knowledge_items ki
                JOIN knowledge_sources ks ON ks.knowledge_id = ki.knowledge_id
                WHERE ki.graph_id = ? AND ki.kind = 'manual_correction' AND ki.status = 'active'
                  AND ki.knowledge_id != ? AND ks.source_page IN ({ph})
                ORDER BY ki.updated_at DESC
                LIMIT 6
                """,
                (graph_id, tid, *note_pages),
            ).fetchall()
            for cr in corr_rows:
                ckid = str(cr[0])
                if ("correction", ckid) not in seen_rel and _is_vis(ckid, allow_sup=False):
                    links.append({"rel": "manual_correction", **_brief(cr)})
                    seen_rel.add(("correction", ckid))

        # Same exact (page, non-empty block_id) -> warn non-independent evidence!
        block_pairs = [
            (str(s["source_page"]), str(s["source_block_id"]))
            for s in srcs
            if not is_dialogue_source(str(s["source_page"])) and str(s.get("source_block_id") or "").strip()
        ]
        if effective_rules is not None:
            block_pairs = [(p, b) for p, b in block_pairs if can_read_body(classify_page(p, effective_rules))]
        for bp, bb in block_pairs:
            peer_rows = conn.execute(
                """
                SELECT DISTINCT ki.knowledge_id, ki.kind, ki.status, ki.revision, ki.title
                FROM knowledge_items ki
                JOIN knowledge_sources ks ON ks.knowledge_id = ki.knowledge_id
                WHERE ki.graph_id = ? AND ki.knowledge_id != ? AND ki.status IN ('active', 'candidate')
                  AND ks.source_page = ? AND ks.source_block_id = ?
                ORDER BY ki.updated_at DESC
                LIMIT 6
                """,
                (graph_id, tid, bp, bb),
            ).fetchall()
            for pr in peer_rows:
                pkid = str(pr[0])
                if ("same_source_peer", pkid) not in seen_rel and _is_vis(pkid, allow_sup=False):
                    links.append({"rel": "same_source_non_independent", **_brief(pr)})
                    seen_rel.add(("same_source_peer", pkid))

        # Stable priority order: corrections & superseded_by first, then same-source, then supersedes
        prio = {"manual_correction": 0, "superseded_by": 1, "same_source_non_independent": 2, "supersedes": 3}
        links.sort(key=lambda x: (prio.get(str(x["rel"]), 9), str(x["id"])))
        kept = links[:max_per_item]
        omitted = max(0, len(links) - len(kept))
        exc_list = json.loads(trow[2] or "[]") if isinstance(trow[2], str) else []
        entry: dict[str, object] = {"links": kept}
        if omitted:
            entry["omitted_relations_count"] = omitted
        if exc_list:
            entry["has_exceptions"] = len(exc_list)
        if kept or omitted:
            out[tid] = entry
    return out


def build_dynamic_resume(
    conn: sqlite3.Connection,
    paths: StoragePaths,
    graph_id: str,
    effective_rules: ScopeRules | None,
    *,
    mode: str = "daily",
    max_chars: int | None = None,
    semantic_status: str = "not_installed",
    rules_changed: bool = False,
) -> dict[str, object]:
    """Build a lightweight, live-permission-filtered cognitive overview (`daily` or `deep`)."""
    eff_mode = "deep" if mode == "deep" else "daily"
    budget = max_chars if max_chars is not None else (_DEEP_DEFAULT_MAX_CHARS if eff_mode == "deep" else _DAILY_DEFAULT_MAX_CHARS)
    visible, _ = _collect_visible_items(conn, graph_id, effective_rules, knowledge_dir=paths.knowledge_dir)
    ckpts = list_checkpoints(paths, graph_id=graph_id, conn=conn, effective_rules=effective_rules)
    state_token = compute_visible_state_token(
        conn,
        graph_id,
        effective_rules,
        visible_items=visible,
        checkpoints=ckpts,
        knowledge_dir=paths.knowledge_dir,
    )

    formal_cnt = 0
    cand_cnt = 0
    corr_cnt = 0
    legacy_ai_cnt = 0
    topic_map: dict[str, dict[str, object]] = {}
    maps: list[dict[str, object]] = []
    principles_and_corrections: list[dict[str, object]] = []
    open_issues: list[dict[str, object]] = []

    for it in visible:
        tp = str(it["topic"])
        tm = topic_map.setdefault(tp, {"tp": tp, "total": 0, "formal": 0, "cand": 0, "corr": 0})
        tm["total"] = int(tm["total"]) + 1  # type: ignore[arg-type]
        is_corr = it["kind"] == "manual_correction"
        is_cand = it["status"] == "candidate" or bool(it["legacy_unapproved_ai"])
        if is_corr:
            corr_cnt += 1
            tm["corr"] = int(tm["corr"]) + 1  # type: ignore[arg-type]
        elif is_cand:
            cand_cnt += 1
            tm["cand"] = int(tm["cand"]) + 1  # type: ignore[arg-type]
        else:
            formal_cnt += 1
            tm["formal"] = int(tm["formal"]) + 1  # type: ignore[arg-type]
        if it["legacy_unapproved_ai"]:
            legacy_ai_cnt += 1

        brief: dict[str, object] = {
            "id": str(it["knowledge_id"])[:8],
            "k": str(it["kind"]),
            "st": "c" if is_cand else "f",
            "r": int(it["revision"]),
            "t": str(it["title"]),
        }
        if it["layer"] == "map":
            maps.append(brief)
        if is_corr or (it["kind"] == "user_principle" and not is_cand):
            principles_and_corrections.append(brief)
        unv_notes = it.get("unverified_notes") or []
        has_flag = (
            bool(it["stale"])
            or int(it["revision"]) > 1
            or any(
                isinstance(u, str)
                and any(k in u.lower() for k in ("discrepancy", "unconfirmed", "cropped", "unverified", "pending"))
                for u in unv_notes
            )
        )
        if has_flag:
            fl_entry = dict(brief)
            if it["stale"]:
                fl_entry["stale"] = True
            if int(it["exceptions_count"]) > 0:
                fl_entry["exc"] = int(it["exceptions_count"])
            open_issues.append(fl_entry)

    max_topics = 24 if eff_mode == "deep" else 10
    max_tasks = 6 if eff_mode == "deep" else 2
    max_maps = 10 if eff_mode == "deep" else 5
    max_pc = 12 if eff_mode == "deep" else 5
    max_oi = 16 if eff_mode == "deep" else 6

    topics_list = sorted(topic_map.values(), key=lambda x: (-int(x["total"]), str(x["tp"])))[:max_topics]
    omitted_topics = max(0, len(topic_map) - len(topics_list))

    # Compact checkpoints so restricted placeholder text never crowds out maps/revisions.
    compact_tasks: list[dict[str, object]] = []
    for c in ckpts[:max_tasks]:
        ct: dict[str, object] = {
            "task_id": str(c.get("task_id") or ""),
            "status": str(c.get("status") or ""),
            "r": int(c.get("revision") or 1),
            "updated_at": str(c.get("updated_at") or "")[:10],
            "done": int(c.get("completed_count") or len(c.get("completed_pages") or [])),
            "pend": int(c.get("pending_count") or len(c.get("pending_pages") or [])),
        }
        if c.get("restricted_free_text"):
            ct["restricted"] = True
        elif eff_mode == "deep":
            if c.get("goal"):
                ct["goal"] = str(c.get("goal"))[:80]
            if c.get("next_step"):
                ct["next"] = str(c.get("next_step"))[:80]
        compact_tasks.append(ct)
    omitted_tasks = max(0, len(ckpts) - len(compact_tasks))

    payload: dict[str, object] = {
        "ok": True,
        "mode": eff_mode,
        "role": "dynamic_overview_hint_only_query_before_concluding",
        "graph_id": graph_id,
        "instance_id": read_instance_id(paths),
        "state_token": state_token,
        "semantic_status": semantic_status,
        "rules_changed_rescan_recommended": rules_changed,
        "counts": {
            "total": len(visible),
            "formal": formal_cnt,
            "candidate": cand_cnt,
            "correction": corr_cnt,
            "legacy_unapproved_ai": legacy_ai_cnt,
            "topics": len(topic_map),
        },
        "topics": topics_list,
        "active_tasks": compact_tasks,
        "maps": maps[:max_maps],
        "principles_and_corrections": principles_and_corrections[:max_pc],
        "recent_revisions_and_open_issues": open_issues[:max_oi],
    }

    # Two-phase trimming: first trim surplus down to fair floors (protecting at least 1 map & 1 correction/principle
    # whenever present), then trim to 0 only if budget is still exceeded.
    omitted_sections: dict[str, int] = {}
    if omitted_topics:
        omitted_sections["topics"] = omitted_topics
    if omitted_tasks:
        omitted_sections["active_tasks"] = omitted_tasks
    if len(maps) > max_maps:
        omitted_sections["maps"] = len(maps) - max_maps
    if len(principles_and_corrections) > max_pc:
        omitted_sections["principles_and_corrections"] = len(principles_and_corrections) - max_pc
    if len(open_issues) > max_oi:
        omitted_sections["recent_revisions_and_open_issues"] = len(open_issues) - max_oi

    phase1_floors = [
        ("recent_revisions_and_open_issues", 1),
        ("active_tasks", 1),
        ("topics", 3),
        ("principles_and_corrections", 1),
        ("maps", 1),
    ]
    phase2_order = ("recent_revisions_and_open_issues", "active_tasks", "principles_and_corrections", "maps", "topics")

    def _size(obj: dict[str, object]) -> int:
        return len(json.dumps(obj, ensure_ascii=False))

    while _size(payload) > budget:
        trimmed_any = False
        for key, floor in phase1_floors:
            seq = payload.get(key)
            if isinstance(seq, list) and len(seq) > floor:
                seq.pop()
                omitted_sections[key] = omitted_sections.get(key, 0) + 1
                trimmed_any = True
                break
        if not trimmed_any:
            for key in phase2_order:
                seq = payload.get(key)
                if isinstance(seq, list) and seq:
                    seq.pop()
                    omitted_sections[key] = omitted_sections.get(key, 0) + 1
                    trimmed_any = True
                    break
        if not trimmed_any:
            break

    # Zero-overhead L0 discovery hook for optional structured-research extension (only when enabled!).
    sr_cfg_path = paths.data_root / "structured_research" / "config.json"
    if sr_cfg_path.is_file():
        try:
            sr_raw = json.loads(sr_cfg_path.read_text(encoding="utf-8"))
            sr_mode = str(sr_raw.get("mode", "disabled")) if isinstance(sr_raw, dict) else "disabled"
            if sr_mode != "disabled":
                sr_dir = sr_cfg_path.parent
                sr_studies = sr_dir / "studies.json"
                sr_ev = sr_dir / f"evidence_links_{graph_id}.json"
                sr_ledger = sr_dir / f"capture_ledger_{graph_id}.json"
                studies_cnt = len(json.loads(sr_studies.read_text(encoding="utf-8"))) if sr_studies.is_file() else 0
                pending_idx = 0
                if sr_ledger.is_file():
                    led = json.loads(sr_ledger.read_text(encoding="utf-8"))
                    if isinstance(led, dict):
                        pending_idx = sum(1 for v in led.values() if isinstance(v, dict) and v.get("state") == "index_pending")
                review_cnt = 0
                if sr_ev.is_file():
                    ev_all = json.loads(sr_ev.read_text(encoding="utf-8"))
                    if isinstance(ev_all, dict):
                        for bucket in ev_all.values():
                            if isinstance(bucket, list):
                                review_cnt += sum(1 for b in bucket if isinstance(b, dict) and b.get("evidence_freshness") == "review_suggested")
                allowed_g = sr_raw.get("allowed_graphs") or []
                payload["structured_research"] = {
                    "mode": sr_mode,
                    "graph_enabled": graph_id in allowed_g or "*" in allowed_g,
                    "saved_studies": studies_cnt,
                    "pending_index": pending_idx,
                    "review_suggested": review_cnt,
                    "discovery_hint": (
                        "Use structured-status --discover --schema --json for 1-call modules/groups/roles/examples; "
                        "use structured-research --compare-json with unit_conversions for 1-call comparisons; "
                        "combine with recall --include-candidates for personal experience & corrections."
                    ),
                }
        except (OSError, json.JSONDecodeError):
            pass

    returned_chars = _size(payload)
    payload["budget"] = {
        "budget_basis": "chars_not_exact_tokens",
        "max_chars": budget,
        "returned_chars": returned_chars,
        "budget_exceeded": returned_chars > budget,
        "omitted_sections": omitted_sections,
    }
    return payload
