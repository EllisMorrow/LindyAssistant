"""Read-only single-file local Memory Browser HTML generator (v0.14.0).

Design & security invariants:
- Pure Python 3.10+ stdlib; ZERO Node/Electron/React/CDN/ports/external requests/LLM calls.
- Kept strictly separate from the lightweight status `dashboard` so routine status panels
  never embed full knowledge bodies. Generated ONLY on explicit user request (`memory` /
  `dashboard --with-memory`).
- Dynamic SHA-256 `script-src` CSP (`default-src 'none'`), HTML escaping, and safe JSON
  script serialization (`&`, `<`, `>`, U+2028, U+2029).
- Ownership-verified snapshot management: embeds one-way SHA-256 `lindy-owner` metadata bound
  to `(kind, full_instance_id)`. `clean_owned_snapshots()` deletes ONLY verified snapshots
  belonging to the current instance (never loose filename matches, legacy unverified HTML,
  user backups, or other vaults) and supports `dry_run=True`. `write_memory_browser()`
  refuses to overwrite unowned, legacy, or other-instance HTML files.
- Bounded 3-pass SQL loading with stable keyset cursor (`updated_or_created DESC, knowledge_id DESC`):
  1. Pass 1: lightweight metadata query (NO bodies) for authoritative global `counts`/`topics`
     and `authorized_ids_all`.
  2. Pass 2: keyset-filtered, SQL-limited body query in bounded chunks until `eff_max + 1`
     authorized items are collected (never loads 10,000+ bodies for a 2,000-item batch, and
     never misjudges end-of-DB after permission filtering!).
  3. Pass 3: bulk `sources`, `cues`, and `concept_links` loaded ONLY for the selected batch.
  Authorized links/evolution targets outside the current batch are surfaced honestly as
  `unloaded: true` (short ID + copyable continue request) without leaking restricted targets.
- Strictly read-only: offers "Copy request for assistant" instead of direct DB writes/deletes.
- Refuses repo paths, dangling/live symlinks, junctions (ignoring macOS system root symlinks),
  and `--session-readonly` writes.
"""
from __future__ import annotations

import base64
import datetime as _dt
import hashlib
import html
import json
import os
import re
import sqlite3
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import quote as _url_quote

from . import __version__
from .admission import is_reparse_or_symlink_stat
from .context_links import _load_concept_links_raw, load_priority_prefs
from .dashboard import (
    SNAPSHOT_SCHEMA_MEMORY,
    compute_owner_tag,
    snapshot_owner_meta_html,
    verify_snapshot_ownership,
)
from .graphs import list_graphs
from .knowledge import _is_legacy_unapproved_ai_active, is_dialogue_source
from .paths import REPO_ROOT, StoragePaths, inspect_env_state, is_inside_repo, read_instance_id
from .runtime_status import _blocked_knowledge_ids
from .scope import has_unexpected_missing_rules, load_persisted_rules_checked

_DARWIN_SYS_SYMLINKS = frozenset({"/var", "/tmp", "/etc"})
_LOOSE_SNAP_NAME_RE = re.compile(r"^(?:dashboard|memory)_[A-Za-z0-9_-]{1,32}\.html$")
_UUID_RE = re.compile(r"^[0-9a-fA-F-]{8,64}$")
_VALID_STATUS_FILTERS = frozenset({
    "", "current", "all", "formal", "correction", "candidate",
    "needs_review", "superseded", "withdrawn", "other",
})


def _now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _safe_json_for_script(obj: Any) -> str:
    raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return (
        raw.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _escape_like(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def encode_cursor(sort_ts: str, knowledge_id: str) -> str:
    payload = json.dumps({"t": sort_ts, "id": knowledge_id}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def decode_cursor(cursor: str) -> tuple[str, str] | None:
    raw = (cursor or "").strip()
    if not raw or len(raw) > 256:
        return None
    pad = "=" * ((4 - len(raw) % 4) % 4)
    try:
        parsed = json.loads(base64.urlsafe_b64decode((raw + pad).encode("ascii")).decode("utf-8"))
    except Exception:
        return None
    if not isinstance(parsed, dict):
        return None
    ts = str(parsed.get("t") if parsed.get("t") is not None else "")
    kid = str(parsed.get("id") or "")
    if not kid or len(kid) > 64 or len(ts) > 64:
        return None
    return ts, kid


def default_memory_path(paths: StoragePaths, inst_short: str) -> Path:
    safe_inst = re.sub(r"[^A-Za-z0-9_-]", "", inst_short or "default")[:16] or "default"
    return paths.cache_root / f"memory_{safe_inst}.html"


def _stat_sig(st: os.stat_result) -> tuple[int, int, int, int]:
    return (int(st.st_dev), int(st.st_ino), int(st.st_size), int(st.st_mtime_ns))


def clean_owned_snapshots(
    paths: StoragePaths,
    *,
    dry_run: bool = False,
    repo_root: Path = REPO_ROOT,
) -> dict[str, Any]:
    """Delete ONLY ownership-verified snapshots belonging to THIS exact instance in `cache_root`.

    Never deletes:
    - loose filename matches (`memory_backup.html`, `memory_personal.html`, `dashboard_old.html`)
    - legacy snapshots missing `lindy-owner` metadata
    - other vaults' snapshots or tampered/corrupt metadata files
    - symlinks, Windows junctions, or anything inside a repository
    """
    full_inst = read_instance_id(paths) or ""
    inst_short = full_inst[:8] if full_inst else ""
    out: dict[str, Any] = {
        "ok": True,
        "dry_run": bool(dry_run),
        "instance_short": inst_short,
        "removed_count": 0,
        "removed": [],
        "would_remove_count": 0,
        "would_remove": [],
        "skipped_count": 0,
        "skipped": [],
        "failed_count": 0,
        "failed": [],
    }
    if not full_inst:
        out["reason"] = "uninitialized_instance"
        return out

    cr = Path(os.path.abspath(paths.cache_root))
    for anc in (cr, *cr.parents):
        if os.name == "posix" and str(anc) in _DARWIN_SYS_SYMLINKS:
            continue
        try:
            st_anc = os.lstat(anc)
        except OSError:
            continue
        if is_reparse_or_symlink_stat(st_anc):
            out["ok"] = False
            out["status"] = "unsafe_cache_root"
            out["error"] = "refuse_symlink_or_junction_path"
            return out
    if not cr.is_dir():
        return out
    if is_inside_repo(cr.resolve(), repo_root):
        out["ok"] = False
        out["status"] = "unsafe_cache_root"
        out["error"] = "refuse_clean_inside_repo"
        return out

    safe_inst = re.sub(r"[^A-Za-z0-9_-]", "", inst_short)[:16]
    exact_names = {f"dashboard_{safe_inst}.html", f"memory_{safe_inst}.html"}
    batch_re = re.compile(rf"^memory_{re.escape(safe_inst)}_b[0-9]{{1,6}}\.html$")

    for entry in sorted(cr.iterdir()):
        name = entry.name
        is_exact = name in exact_names or bool(batch_re.match(name))
        is_loose = bool(_LOOSE_SNAP_NAME_RE.match(name))
        if not is_exact and not is_loose:
            continue
        if not is_exact:
            # Never delete files outside this exact instance's canonical names!
            out["skipped"].append({"name": name, "reason": "not_current_instance_name"})
            continue

        ok_own, own_reason, pre_st = verify_snapshot_ownership(
            entry,
            expected_inst_short=inst_short,
            expected_full_instance_id=full_inst,
            expected_kind=None,
        )
        if not ok_own or pre_st is None:
            out["skipped"].append({"name": name, "reason": own_reason})
            continue

        if dry_run:
            out["would_remove"].append(name)
            continue

        # Narrow TOCTOU window: re-verify lstat signature right before unlink
        try:
            cur_st = os.lstat(entry)
        except FileNotFoundError:
            out["skipped"].append({"name": name, "reason": "vanished_before_delete"})
            continue
        except OSError as exc:
            out["failed"].append({"name": name, "error": type(exc).__name__})
            continue
        if is_reparse_or_symlink_stat(cur_st) or _stat_sig(cur_st) != _stat_sig(pre_st):
            out["skipped"].append({"name": name, "reason": "replaced_before_delete"})
            continue
        try:
            entry.unlink()
            out["removed"].append(name)
        except OSError as exc:
            out["failed"].append({"name": name, "error": type(exc).__name__})

    out["removed_count"] = len(out["removed"])
    out["would_remove_count"] = len(out["would_remove"])
    out["skipped_count"] = len(out["skipped"])
    out["failed_count"] = len(out["failed"])
    if out["failed_count"] > 0:
        out["ok"] = False
    return out


def _safe_json_list(raw: Any) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(str(raw))
        if isinstance(parsed, list):
            return [str(x).strip() for x in parsed if str(x).strip()]
    except (json.JSONDecodeError, TypeError):
        pass
    return []


def _classify_bucket(kind_s: str, st_s: str, unv_notes: Any) -> str:
    if st_s == "active":
        if kind_s == "manual_correction":
            return "correction"
        if kind_s == "candidate" or _is_legacy_unapproved_ai_active(kind_s, st_s, unv_notes):
            return "candidate"
        return "formal"
    if st_s == "candidate":
        return "candidate"
    if st_s == "stale":
        return "needs_review"
    if st_s == "superseded":
        return "superseded"
    if st_s == "withdrawn":
        return "withdrawn"
    return "other"


def _status_sql_clause(status_filter: str) -> tuple[str, list[object]]:
    sf = (status_filter or "").strip().lower()
    if sf in ("", "all"):
        return "", []
    if sf == "current":
        return " AND ki.status IN ('active', 'candidate')", []
    if sf == "formal":
        return " AND ki.status = 'active' AND ki.kind != 'manual_correction' AND ki.kind != 'candidate'", []
    if sf == "correction":
        return " AND ki.status = 'active' AND ki.kind = 'manual_correction'", []
    if sf == "candidate":
        return " AND (ki.status = 'candidate' OR (ki.status = 'active' AND ki.kind IN ('candidate', 'ai_inference')))", []
    if sf == "needs_review":
        return " AND ki.status = 'stale'", []
    if sf == "superseded":
        return " AND ki.status = 'superseded'", []
    if sf == "withdrawn":
        return " AND ki.status = 'withdrawn'", []
    if sf == "other":
        return " AND ki.status NOT IN ('active', 'candidate', 'stale', 'superseded', 'withdrawn', 'isolated')", []
    return "", []


def collect_memory_snapshot(
    paths: StoragePaths,
    *,
    graph_arg: str | None = None,
    topic_filter: str = "",
    status_filter: str = "",
    query_text: str = "",
    before_cursor: str = "",
    max_items: int = 2000,
    dashboard_href: str = "",
) -> dict[str, Any]:
    """Collect live-authorized knowledge items via bounded 3-pass keyset SQL loading."""
    env = inspect_env_state(paths)
    inst_id = str(env.get("instance_id") or "")
    inst_short = inst_id[:8] if inst_id else "uninit"
    glist = list_graphs(paths)
    active_graph = None
    graph_missing = False
    if graph_arg:
        active_graph = next((g for g in glist if g.get("name") == graph_arg or g.get("graph_id") == graph_arg), None)
        if active_graph is None:
            graph_missing = True
    else:
        active_graph = next((g for g in glist if g.get("is_default")), glist[0] if glist else None)
    gid = str(active_graph["graph_id"]) if (active_graph and active_graph.get("graph_id")) else ""

    safe_dash_href = (
        _url_quote(Path(dashboard_href).name)
        if dashboard_href and not dashboard_href.lower().startswith("javascript:")
        else ""
    )
    eff_max = max(1, min(5000, int(max_items)))
    sf_norm = (status_filter or "").strip().lower()
    if sf_norm not in _VALID_STATUS_FILTERS:
        sf_norm = "current"
    q_norm = (query_text or "").strip()

    snap: dict[str, Any] = {
        "schema": SNAPSHOT_SCHEMA_MEMORY,
        "app_version": __version__,
        "generated_at": _now_iso(),
        "vault_alias": paths.data_root.name,
        "instance_short": inst_short,
        "graph_name": str(active_graph.get("name") or "") if active_graph else "",
        "dashboard_href": safe_dash_href,
        "available": False,
        "error": "",
        "truncated": False,
        "has_more": False,
        "next_cursor": "",
        "before_cursor": before_cursor,
        "scope_mode": "full_search" if q_norm else "batch",
        "query_text": q_norm,
        "max_items": eff_max,
        "loaded_count": 0,
        "initial_topic": topic_filter,
        "initial_status": sf_norm or "current",
        "counts": {
            "current_total": 0, "formal": 0, "formal_excl_correction": 0,
            "correction": 0, "candidate": 0, "needs_review": 0,
            "superseded": 0, "withdrawn": 0, "other_status": 0,
            "all_records_total": 0, "topics": 0,
        },
        "topics": [],
        "items": [],
    }
    if graph_missing:
        snap["error"] = "graph_not_found"
        return snap
    if not gid or not paths.state_db.is_file():
        snap["error"] = "not_initialized"
        return snap

    cursor_pair: tuple[str, str] | None = None
    if before_cursor:
        cursor_pair = decode_cursor(before_cursor)
        if cursor_pair is None:
            snap["error"] = "invalid_cursor"
            return snap

    rules_obj, r_st = load_persisted_rules_checked(paths.data_root, gid)
    if r_st == "rules_unreadable":
        snap["error"] = "rules_unreadable"
        return snap

    prio_prefs = load_priority_prefs(paths)
    raw_item_prios = dict(prio_prefs.item_priorities or {}) if prio_prefs.enabled else {}

    conn = None
    try:
        conn = sqlite3.connect(f"{paths.state_db.resolve().as_uri()}?mode=ro", uri=True)
        if r_st == "missing" and has_unexpected_missing_rules(conn, gid):
            snap["error"] = "rules_missing_unexpectedly"
            return snap
        blocked_ids = _blocked_knowledge_ids(conn, gid, rules_obj)

        # ---- PASS 1: lightweight metadata ONLY (no bodies/conditions/sources/cues) ----
        meta_rows = conn.execute(
            """
            SELECT ki.knowledge_id, ki.topic, ki.kind, ki.status, ki.unverified_notes_json
            FROM knowledge_items ki
            WHERE ki.graph_id = ? AND ki.status != 'isolated'
              AND EXISTS (
                SELECT 1 FROM knowledge_sources ks0
                WHERE ks0.knowledge_id = ki.knowledge_id AND ks0.graph_id = ki.graph_id
              )
            """,
            (gid,),
        ).fetchall()

        counts = snap["counts"]
        topic_stats: dict[str, dict[str, int]] = {}
        auth_ids_all_lc: dict[str, str] = {}

        for kid, tp, knd, st, unv in meta_rows:
            kid_s = str(kid)
            if kid_s in blocked_ids:
                continue
            auth_ids_all_lc[kid_s.lower()] = kid_s
            tp_s = str(tp or "").strip()
            bkt = _classify_bucket(str(knd or "").strip(), str(st or "").strip(), unv)
            if bkt == "formal":
                counts["formal_excl_correction"] += 1
            elif bkt == "correction":
                counts["correction"] += 1
            elif bkt == "candidate":
                counts["candidate"] += 1
            elif bkt == "needs_review":
                counts["needs_review"] += 1
            elif bkt == "superseded":
                counts["superseded"] += 1
            elif bkt == "withdrawn":
                counts["withdrawn"] += 1
            else:
                counts["other_status"] += 1
            if bkt in ("formal", "correction", "candidate"):
                tp_key = tp_s or "__uncategorized__"
                ts_d = topic_stats.setdefault(tp_key, {"total": 0, "formal": 0, "correction": 0, "candidate": 0})
                ts_d["total"] += 1
                ts_d[bkt] += 1

        counts["formal"] = counts["formal_excl_correction"] + counts["correction"]
        counts["current_total"] = counts["formal"] + counts["candidate"]
        counts["all_records_total"] = (
            counts["current_total"]
            + counts["needs_review"]
            + counts["superseded"]
            + counts["withdrawn"]
            + counts["other_status"]
        )
        counts["topics"] = len([k for k in topic_stats if k != "__uncategorized__"])
        topics_list = [
            {"topic": ("" if k == "__uncategorized__" else k), **v}
            for k, v in sorted(topic_stats.items(), key=lambda kv: (-kv[1]["total"], kv[0]))
        ]

        # ---- PASS 2: bounded keyset body loading (never loads full DB when N is huge!) ----
        base_where = [
            "ki.graph_id = ?",
            "ki.status != 'isolated'",
            "EXISTS (SELECT 1 FROM knowledge_sources ks0 WHERE ks0.knowledge_id = ki.knowledge_id AND ks0.graph_id = ki.graph_id)",
        ]
        base_params: list[object] = [gid]

        if topic_filter == "__uncategorized__":
            base_where.append("TRIM(COALESCE(ki.topic, '')) = ''")
        elif topic_filter and topic_filter != "__ALL__":
            base_where.append("TRIM(COALESCE(ki.topic, '')) = ?")
            base_params.append(topic_filter.strip())

        st_sql, st_params = _status_sql_clause(sf_norm)
        # Note: pass-2 SQL pre-filters coarsely; exact `_classify_bucket` enforces user-approved AI parity!
        if st_sql and sf_norm != "all":
            # Only push exact SQL filter when safe; `formal`/`candidate` handled precisely below too.
            if sf_norm not in ("formal", "candidate"):
                base_where.append(re.sub(r"^\s*AND\s+", "", st_sql))
                base_params.extend(st_params)

        if q_norm:
            pat = f"%{_escape_like(q_norm)}%"
            base_where.append(
                "(ki.title LIKE ? ESCAPE '\\' OR ki.content LIKE ? ESCAPE '\\' "
                "OR ki.topic LIKE ? ESCAPE '\\' OR ki.conditions_json LIKE ? ESCAPE '\\' "
                "OR ki.exceptions_json LIKE ? ESCAPE '\\')"
            )
            base_params.extend([pat, pat, pat, pat, pat])

        cur_ts, cur_id = cursor_pair if cursor_pair is not None else (None, None)
        collected: list[tuple[str, dict[str, Any]]] = []
        target_collect = eff_max + 1
        chunk_lim = max(50, min(500, eff_max * 2))

        while len(collected) < target_collect:
            w_list = list(base_where)
            p_list = list(base_params)
            if cur_ts is not None and cur_id is not None:
                w_list.append(
                    "(COALESCE(NULLIF(ki.updated_at, ''), ki.created_at) < ? "
                    "OR (COALESCE(NULLIF(ki.updated_at, ''), ki.created_at) = ? AND ki.knowledge_id < ?))"
                )
                p_list.extend([cur_ts, cur_ts, cur_id])
            sql = f"""
                SELECT ki.knowledge_id, ki.topic, ki.title, ki.content, ki.kind, ki.status,
                       ki.conditions_json, ki.exceptions_json, ki.created_at, ki.updated_at,
                       ki.revision, ki.supersedes_id, ki.evidence_scope, ki.unverified_notes_json,
                       COALESCE(NULLIF(ki.updated_at, ''), ki.created_at) AS sort_ts
                FROM knowledge_items ki
                WHERE {' AND '.join(w_list)}
                ORDER BY sort_ts DESC, ki.knowledge_id DESC
                LIMIT ?
            """
            p_list.append(chunk_lim)
            batch_rows = conn.execute(sql, p_list).fetchall()
            if not batch_rows:
                break

            for row in batch_rows:
                kid_s = str(row[0])
                sort_ts = str(row[14] or "")
                cur_ts, cur_id = sort_ts, kid_s
                if kid_s in blocked_ids:
                    continue
                kind_s = str(row[4] or "").strip()
                st_s = str(row[5] or "").strip()
                bkt = _classify_bucket(kind_s, st_s, row[13])
                if sf_norm == "formal" and bkt != "formal":
                    continue
                if sf_norm == "candidate" and bkt != "candidate":
                    continue
                if sf_norm == "current" and bkt not in ("formal", "correction", "candidate"):
                    continue

                tp_s = str(row[1] or "").strip()
                tit_s = str(row[2] or "").strip()
                con_s = str(row[3] or "").strip()
                sup_id = str(row[11] or "").strip()
                prio_val = raw_item_prios.get(kid_s)
                collected.append((sort_ts, {
                    "id": kid_s,
                    "short_id": kid_s[:8],
                    "topic": tp_s,
                    "title": tit_s or "(untitled)",
                    "summary": con_s.replace("\n", " ")[:140],
                    "content": con_s,
                    "kind": kind_s,
                    "status": st_s,
                    "bucket": bkt,
                    "src_kind": "note",  # filled in Pass 3
                    "evidence_scope": str(row[12] or "full").strip(),
                    "conditions": _safe_json_list(row[6]),
                    "exceptions": _safe_json_list(row[7]),
                    "sources": [],
                    "cues": {},
                    "links": [],
                    "supersedes_id": sup_id,
                    "supersedes_unloaded": False,
                    "superseded_by": [],
                    "superseded_by_unloaded": [],
                    "priority": prio_val if prio_val is not None else "",
                    "created_at": str(row[8] or ""),
                    "updated_at": str(row[9] or row[8] or ""),
                    "revision": int(row[10] or 1),
                }))
                if len(collected) >= target_collect:
                    break

            if len(batch_rows) < chunk_lim:
                break

        has_more = len(collected) > eff_max
        if has_more:
            collected = collected[:eff_max]
        items_out = [pair[1] for pair in collected]
        next_cursor = encode_cursor(collected[-1][0], collected[-1][1]["id"]) if (has_more and collected) else ""

        # ---- PASS 3: sources, cues, links ONLY for the selected batch IDs ----
        kept_ids = [it["id"] for it in items_out]
        by_id_lc = {it["id"].lower(): it for it in items_out}

        sources_map: dict[str, list[dict[str, Any]]] = {}
        cues_map: dict[str, dict[str, list[str]]] = {}
        sup_by_map: dict[str, list[str]] = {}

        for i in range(0, len(kept_ids), 400):
            ch = kept_ids[i : i + 400]
            ph = ",".join("?" for _ in ch)
            for kid, sp, sb, role in conn.execute(
                f"SELECT knowledge_id, source_page, source_block_id, role FROM knowledge_sources WHERE graph_id = ? AND knowledge_id IN ({ph})",
                (gid, *ch),
            ).fetchall():
                sp_s = str(sp or "")
                is_dlg = is_dialogue_source(sp_s)
                sources_map.setdefault(str(kid), []).append({
                    "page": "对话记录" if is_dlg else sp_s,
                    "is_dialogue": is_dlg,
                    "block_id": str(sb or "")[:36],
                    "role": str(role or "primary"),
                })
            try:
                for kid, ckind, ctext in conn.execute(
                    f"SELECT knowledge_id, cue_kind, cue_text FROM knowledge_cues WHERE graph_id = ? AND status = 'active' AND knowledge_id IN ({ph})",
                    (gid, *ch),
                ).fetchall():
                    cues_map.setdefault(str(kid), {}).setdefault(str(ckind), []).append(str(ctext))
            except sqlite3.DatabaseError:
                pass
            # Also locate authorized children that supersede items in this batch
            for child_id, sup_id in conn.execute(
                f"SELECT knowledge_id, supersedes_id FROM knowledge_items WHERE graph_id = ? AND status != 'isolated' AND supersedes_id IN ({ph})",
                (gid, *ch),
            ).fetchall():
                cid_s = str(child_id)
                if cid_s.lower() in auth_ids_all_lc:
                    sup_by_map.setdefault(str(sup_id), []).append(cid_s)

        for it in items_out:
            kid_s = it["id"]
            srcs = sources_map.get(kid_s, [])
            ev_scope = it.pop("evidence_scope", "full")
            is_dlg_only = (not srcs and ev_scope.startswith("dialogue_")) or (bool(srcs) and all(s["is_dialogue"] for s in srcs))
            it["src_kind"] = "dialogue" if is_dlg_only else ("mixed" if any(s["is_dialogue"] for s in srcs) else "note")
            it["sources"] = srcs[:8]
            it["cues"] = cues_map.get(kid_s, {})

            sup_l = it["supersedes_id"].lower()
            if sup_l:
                if sup_l in by_id_lc:
                    it["supersedes_id"] = by_id_lc[sup_l]["id"]
                elif sup_l in auth_ids_all_lc:
                    # Authorized outside current batch — honest placeholder, never leaks restricted targets!
                    it["supersedes_unloaded"] = True
                else:
                    it["supersedes_id"] = ""

            loaded_children: list[str] = []
            unloaded_children: list[str] = []
            for cid_s in sup_by_map.get(kid_s, []):
                if cid_s.lower() in by_id_lc:
                    loaded_children.append(by_id_lc[cid_s.lower()]["id"])
                elif cid_s.lower() in auth_ids_all_lc:
                    unloaded_children.append(cid_s[:8])
            it["superseded_by"] = loaded_children
            it["superseded_by_unloaded"] = unloaded_children

        # Concept links: ONLY edges touching this batch where BOTH ends are authorized!
        raw_links = _load_concept_links_raw(paths, gid)
        for lnk in raw_links:
            fid_l = str(lnk.get("from_id") or "").lower()
            tid_l = str(lnk.get("to_target") or "").lower()
            role = str(lnk.get("role") or "related")
            if not fid_l or not tid_l or fid_l == tid_l:
                continue
            if fid_l in by_id_lc:
                if tid_l in by_id_lc:
                    dst = by_id_lc[tid_l]
                    by_id_lc[fid_l]["links"].append({"to_id": dst["id"], "title": dst["title"], "role": role, "dir": "out", "unloaded": False})
                elif tid_l in auth_ids_all_lc:
                    real_id = auth_ids_all_lc[tid_l]
                    by_id_lc[fid_l]["links"].append({"to_id": real_id, "short_id": real_id[:8], "title": "", "role": role, "dir": "out", "unloaded": True})
            if tid_l in by_id_lc:
                if fid_l in by_id_lc:
                    src = by_id_lc[fid_l]
                    by_id_lc[tid_l]["links"].append({"to_id": src["id"], "title": src["title"], "role": role, "dir": "in", "unloaded": False})
                elif fid_l in auth_ids_all_lc:
                    real_id = auth_ids_all_lc[fid_l]
                    by_id_lc[tid_l]["links"].append({"to_id": real_id, "short_id": real_id[:8], "title": "", "role": role, "dir": "in", "unloaded": True})

        snap["available"] = True
        snap["topics"] = topics_list
        snap["items"] = items_out
        snap["loaded_count"] = len(items_out)
        snap["has_more"] = has_more
        snap["truncated"] = has_more
        snap["next_cursor"] = next_cursor
    except sqlite3.DatabaseError as exc:
        snap["available"] = False
        snap["error"] = type(exc).__name__
    finally:
        if conn is not None:
            conn.close()
    return snap


def render_memory_browser_html(
    snap: dict[str, Any],
    *,
    default_lang: str = "zh-CN",
    owner_tag: str = "",
) -> str:
    """Render self-contained offline bilingual Memory Browser HTML with SHA-256 CSP."""
    lang = "en" if str(default_lang).lower().startswith("en") else "zh-CN"
    title = html.escape(f"Lindy Memory · {snap.get('vault_alias') or 'Vault'}", quote=True)
    inst_short = str(snap.get("instance_short") or "default")
    owner_meta = snapshot_owner_meta_html("memory", inst_short, owner_tag, SNAPSHOT_SCHEMA_MEMORY)
    payload_js = _safe_json_for_script(snap)

    rendered = f"""<!doctype html>
<html lang="{lang}" data-theme="system">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
{owner_meta}
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src '__SCRIPT_CSP__'; img-src data:; base-uri 'none'; form-action 'none'">
<title>{title}</title>
<style>
:root {{
  color-scheme: light dark;
  --bg: #f6f7f9; --surface: #ffffff; --surface-2: #f0f2f5; --border: #e2e5ea;
  --text: #14181f; --muted: #5d6675; --accent: #2563eb; --accent-soft: #e8f0fe;
  --formal: #15803d; --formal-bg: #dcfce7;
  --corr: #b45309; --corr-bg: #fef3c7;
  --cand: #1d4ed8; --cand-bg: #dbeafe;
  --rev: #be123c; --rev-bg: #ffe4e6;
  --hist: #475569; --hist-bg: #e2e8f0;
  --radius: 12px;
  --shadow: 0 1px 2px rgba(15,23,42,.05), 0 4px 16px rgba(15,23,42,.03);
}}
@media (prefers-color-scheme: dark) {{
  :root[data-theme="system"] {{
    --bg:#0d1117; --surface:#161b22; --surface-2:#1e2530; --border:#2b323d;
    --text:#e6edf3; --muted:#919ca8; --accent:#60a5fa; --accent-soft:#172554;
    --formal:#4ade80; --formal-bg:rgba(34,197,94,.16);
    --corr:#fbbf24; --corr-bg:rgba(245,158,11,.18);
    --cand:#60a5fa; --cand-bg:rgba(59,130,246,.18);
    --rev:#fb7185; --rev-bg:rgba(244,63,94,.18);
    --hist:#94a3b8; --hist-bg:rgba(148,163,184,.16);
    --shadow:0 1px 3px rgba(0,0,0,.4);
  }}
}}
:root[data-theme="dark"] {{
  --bg:#0d1117; --surface:#161b22; --surface-2:#1e2530; --border:#2b323d;
  --text:#e6edf3; --muted:#919ca8; --accent:#60a5fa; --accent-soft:#172554;
  --formal:#4ade80; --formal-bg:rgba(34,197,94,.16);
  --corr:#fbbf24; --corr-bg:rgba(245,158,11,.18);
  --cand:#60a5fa; --cand-bg:rgba(59,130,246,.18);
  --rev:#fb7185; --rev-bg:rgba(244,63,94,.18);
  --hist:#94a3b8; --hist-bg:rgba(148,163,184,.16);
  --shadow:0 1px 3px rgba(0,0,0,.4);
}}
* {{ box-sizing: border-box; }}
body {{
  margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", system-ui, sans-serif;
  background: var(--bg); color: var(--text); font-size: 14px; line-height: 1.55;
}}
.wrap {{ max-width: 1440px; margin: 0 auto; padding: 18px 22px 48px; overflow-x: hidden; }}
header {{
  display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:12px;
  background:var(--surface); border:1px solid var(--border); border-radius:var(--radius);
  padding:14px 18px; box-shadow:var(--shadow); margin-bottom:16px;
}}
.brand {{ display:flex; align-items:center; gap:10px; min-width:0; }}
.brand h1 {{ margin:0; font-size:18px; overflow-wrap:anywhere; }}
.sub {{ color:var(--muted); font-size:12px; }}
.controls {{ display:flex; flex-wrap:wrap; gap:8px; align-items:center; }}
button, select, input {{
  background:var(--surface-2); color:var(--text); border:1px solid var(--border);
  border-radius:8px; padding:6px 10px; font-size:13px;
}}
button {{ cursor:pointer; }}
button:hover, select:hover {{ border-color:var(--accent); }}
button:focus-visible, .item-row:focus-visible {{ outline:2px solid var(--accent); outline-offset:2px; }}
a.btn-link {{
  text-decoration:none; color:var(--accent); background:var(--surface-2);
  border:1px solid var(--border); border-radius:8px; padding:6px 10px; font-size:13px;
}}
.kpis {{ display:grid; grid-template-columns:repeat(6, minmax(0, 1fr)); gap:10px; margin-bottom:14px; }}
@media (max-width: 1024px) {{ .kpis {{ grid-template-columns:repeat(3, minmax(0, 1fr)); }} }}
@media (max-width: 560px) {{ .kpis {{ grid-template-columns:repeat(2, minmax(0, 1fr)); }} }}
.kpi {{
  background:var(--surface); border:1px solid var(--border); border-radius:10px; padding:12px 14px;
  cursor:pointer; text-align:left; box-shadow:var(--shadow); transition:border-color .15s;
  min-width:0; overflow-wrap:anywhere;
}}
.kpi:hover, .kpi.is-active {{ border-color:var(--accent); }}
.kpi .val {{ font-size:22px; font-weight:700; line-height:1.2; }}
.kpi .lbl {{ font-size:12px; color:var(--muted); margin-top:2px; }}
.dist-bar {{ display:flex; height:10px; border-radius:999px; overflow:hidden; background:var(--surface-2); margin-bottom:16px; border:1px solid var(--border); }}
.dist-seg-formal {{ background:var(--formal); }}
.dist-seg-corr {{ background:var(--corr); }}
.dist-seg-cand {{ background:var(--cand); }}
.dist-seg-rev {{ background:var(--rev); }}
.layout {{ display:grid; grid-template-columns:250px minmax(0, 1fr); gap:16px; align-items:start; }}
@media (max-width: 900px) {{ .layout {{ grid-template-columns:minmax(0, 1fr); }} }}
@media (max-width: 640px) {{
  .wrap {{ padding:10px; }}
  header {{ padding:12px; }}
  .brand h1 {{ font-size:16px; }}
  .controls {{ width:100%; }}
  .panel {{ padding:12px; }}
  .filters input[type="search"] {{ flex:1 1 100%; min-width:0; }}
  .filters select, .filters button {{ max-width:100%; }}
}}
.panel {{
  background:var(--surface); border:1px solid var(--border); border-radius:var(--radius);
  padding:14px; box-shadow:var(--shadow); min-width:0; max-width:100%;
}}
.topic-list {{ display:grid; gap:4px; max-height:65vh; overflow-y:auto; }}
.topic-btn {{
  display:flex; justify-content:space-between; align-items:center; gap:8px; width:100%;
  text-align:left; border:1px solid transparent; background:transparent; padding:6px 9px; border-radius:8px; font-size:13px;
}}
.topic-btn:hover, .topic-btn.is-active {{ background:var(--accent-soft); border-color:var(--accent); }}
.topic-name {{ overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
.topic-cnt {{ color:var(--muted); font-size:11.5px; flex-shrink:0; }}
.filters {{ display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin-bottom:12px; }}
.filters input[type="search"] {{ flex:1 1 200px; min-width:140px; }}
.list-meta {{ display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:8px; font-size:12px; color:var(--muted); margin-bottom:10px; }}
.item-row {{
  padding:12px; border:1px solid var(--border); border-radius:10px; margin-bottom:8px;
  cursor:pointer; background:var(--surface-2); transition:border-color .15s;
}}
.item-row:hover {{ border-color:var(--accent); }}
.item-title {{ font-weight:600; font-size:14.5px; margin-bottom:4px; overflow-wrap:anywhere; }}
.item-sum {{ font-size:12.5px; color:var(--muted); overflow-wrap:anywhere; }}
.item-tags {{ display:flex; flex-wrap:wrap; gap:6px; align-items:center; margin-top:6px; font-size:11.5px; }}
.badge {{ display:inline-block; border-radius:999px; padding:2px 8px; font-weight:600; font-size:11.5px; white-space:nowrap; }}
.b-formal {{ background:var(--formal-bg); color:var(--formal); }}
.b-correction {{ background:var(--corr-bg); color:var(--corr); }}
.b-candidate {{ background:var(--cand-bg); color:var(--cand); }}
.b-needs_review {{ background:var(--rev-bg); color:var(--rev); }}
.b-superseded, .b-withdrawn, .b-other {{ background:var(--hist-bg); color:var(--hist); }}
.pager {{ display:flex; flex-wrap:wrap; justify-content:center; align-items:center; gap:10px; margin-top:12px; font-size:13px; }}
.more-box {{
  margin-top:14px; padding:12px 14px; border:1px dashed var(--accent); border-radius:10px;
  background:var(--accent-soft); display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:10px; font-size:12.5px;
}}
.more-box details {{ width:100%; font-size:12px; color:var(--muted); }}
.more-box code {{ overflow-wrap:anywhere; font-family:ui-monospace,SFMono-Regular,Consolas,monospace; }}
.detail-head {{ display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:10px; margin-bottom:12px; }}
.detail-body {{ white-space:pre-wrap; overflow-wrap:anywhere; background:var(--surface-2); border:1px solid var(--border); border-radius:10px; padding:14px; font-size:14px; }}
.detail-sec {{ margin-top:14px; }}
.detail-sec h3 {{ margin:0 0 6px; font-size:13px; color:var(--muted); }}
.detail-sec ul {{ margin:0; padding-left:18px; }}
.link-chip {{ display:inline-block; margin:2px 6px 2px 0; }}
.link-chip.is-unloaded {{ border-style:dashed; color:var(--muted); }}
.empty {{ padding:28px 16px; text-align:center; color:var(--muted); border:1px dashed var(--border); border-radius:10px; }}
.note-bar {{ font-size:12px; color:var(--muted); background:var(--accent-soft); border-radius:8px; padding:7px 12px; margin-bottom:12px; }}
.toast {{ position:fixed; bottom:18px; right:18px; background:var(--text); color:var(--bg); padding:8px 14px; border-radius:8px; font-size:12.5px; opacity:0; pointer-events:none; transition:opacity .2s; }}
.toast.show {{ opacity:.95; }}
.hidden {{ display:none !important; }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div class="brand">
      <svg viewBox="0 0 64 64" width="28" height="28" aria-hidden="true">
        <path d="M9 26.5 55 11 39 54 27.5 36.5 18 45.5 19.5 32.5Z" fill="#f59e0b" stroke="currentColor" stroke-width="3.2" stroke-linejoin="round"/>
        <path d="M19.5 32.5 55 11 27.5 36.5Z" fill="#2563eb" stroke="currentColor" stroke-width="2.6" stroke-linejoin="round"/>
      </svg>
      <div>
        <h1 id="hdr-title"></h1>
        <div class="sub" id="hdr-sub"></div>
      </div>
    </div>
    <div class="controls">
      <a class="btn-link hidden" id="back-dash" href="#"></a>
      <select id="lang-sel" aria-label="Language"><option value="zh-CN">中文</option><option value="en">English</option></select>
      <select id="theme-sel" aria-label="Theme"><option value="system">System</option><option value="light">Light</option><option value="dark">Dark</option></select>
    </div>
  </header>

  <div class="note-bar" id="note-bar"></div>
  <div class="kpis" id="kpi-box"></div>
  <div class="dist-bar" id="dist-bar"></div>

  <div class="layout">
    <aside class="panel">
      <div style="font-weight:600;margin-bottom:8px" id="topics-hdr"></div>
      <div class="topic-list" id="topics-box"></div>
    </aside>

    <main class="panel">
      <div id="list-view">
        <div class="filters">
          <input id="q" type="search">
          <select id="st-sel"></select>
          <select id="src-sel"></select>
          <select id="sort-sel"></select>
          <button id="clear-btn" type="button"></button>
        </div>
        <div class="list-meta" id="list-meta"></div>
        <div id="items-box"></div>
        <div class="pager" id="pager"></div>
        <div id="more-box"></div>
      </div>

      <div id="detail-view" class="hidden"></div>
    </main>
  </div>
</div>
<div class="toast" id="toast"></div>
<script type="application/json" id="lindy-memory-data">{payload_js}</script>
<script>
(function () {{
  "use strict";
  const D = JSON.parse(document.getElementById("lindy-memory-data").textContent || "{{}}");
  const T = {{
    "zh-CN": {{
      title:"林迪助手 · 记忆库", back_dash:"返回控制面板", readonly:"只读本地快照 · 不调用大模型 · 仅展示生成时已授权知识（权限变更后请重新生成）",
      trunc:"当前批次已载入 {{loaded}} 条，仍有更早记录未载入（全库已授权当前总量 {{total}} 条）。搜索仅作用于当前已载入范围；可复制下方请求查看更早批次或执行全库搜索。",
      full_q:"当前视图为全库搜索「{{q}}」结果（已载入 {{loaded}} 条{{more}}）。",
      more_tail:"，仍有更多匹配未载入",
      updated:"更新于", local_snap:"本地快照",
      older_batch:"当前为较早历史批次（已载入 {{loaded}} 条），已到达最早已授权记录。要查看更新记录请重新生成记忆库首页。",
      k_all:"当前知识", k_formal:"正式经验", k_corr:"人工纠偏", k_cand:"候选知识", k_topics:"知识主题", k_rev:"待复核",
      all_topics:"全部主题", uncat:"未分类", topics_hdr:"主题分类",
      search:"搜索当前已载入条目…", clear:"清除筛选",
      st_opts:[["current","当前全部"],["all","含历史全部"],["formal","正式经验"],["correction","人工纠偏"],["candidate","候选知识"],["needs_review","待复核"],["superseded","已替代"],["withdrawn","已撤回"]],
      src_opts:[["all","全部来源"],["note","文档来源"],["dialogue","对话来源"],["mixed","混合来源"]],
      sort_opts:[["updated","最近修订"],["created","最近新增"],["title","标题排序"],["priority","优先级"]],
      buckets:{{formal:"正式经验",correction:"人工纠偏",candidate:"候选知识",needs_review:"待复核",superseded:"已替代",withdrawn:"已撤回",other:"其他"}},
      src_lbl:{{note:"文档",dialogue:"对话",mixed:"混合"}},
      showing:"当前页显示", of:"已载入", total_vault:"全库当前总量", items_unit:"条", prev:"上一页", next:"下一页",
      scope_batch:"搜索范围：当前已载入批次", scope_full:"搜索范围：全库匹配结果内再筛选",
      empty:"当前已载入范围内没有匹配的知识。",
      empty_more:"当前已载入范围内未找到匹配，但仍有更早记录未载入（不代表整个知识库没有）。",
      err_uninit:"当前知识库尚未初始化、规则缺失或暂无可读知识。",
      err_prefix:"无法读取：",
      back_list:"← 返回列表", back_prev:"← 上一条",
      sec_cond:"适用条件", sec_exc:"例外与限制", sec_src:"来源与证据", sec_cues:"触发线索", sec_links:"关联知识", sec_hist:"演进关系", sec_meta:"记录信息",
      copy_req:"复制给助手的审核请求", req_tpl:"请帮我审核/修订这条知识（ID：{{id}}，标题：{{title}}）：",
      copy_next:"复制“查看更早一批”请求", next_tpl:"请打开林迪助手记忆库的下一批更早记录（before-cursor：{{cur}}）：",
      copy_full_search:"复制“全库搜索”请求", full_search_tpl:"请在林迪助手记忆库全库中搜索关键词「{{q}}」并打开结果视图。",
      cli_hint:"命令行参考（可选）",
      unloaded_lnk:"查看未载入关联 #{{id}}", unloaded_req:"请帮我查看关联知识（ID：{{id}}）的详细内容：",
      more_title:"仍有更早的历史记录未载入本页面",
      copied:"已复制到剪贴板", manual_copy:"请手动选中下方文本按 Ctrl/Cmd+C 复制：",
      sup_by:"已被替代", sup_of:"替代旧记录", rev_n:"修订次数", created:"创建时间", revised:"最后修订", prio:"优先级",
      theme_sys:"跟随系统", theme_l:"浅色", theme_d:"深色",
      cue_lbl:{{alias:"别名",phenomenon_cue:"现象线索",confusable:"易混淆"}}
    }},
    "en": {{
      title:"Lindy Assistant · Memory Browser", back_dash:"Back to Panel", readonly:"Read-only local snapshot · Zero LLM calls · Reflects permissions at generation time (regenerate after rule changes)",
      trunc:"Loaded {{loaded}} items in this batch; older authorized items remain unloaded (vault current total: {{total}}). In-page search covers only loaded items — copy the request below for older batches or full-vault search.",
      full_q:"Showing full-vault search results for “{{q}}” ({{loaded}} loaded{{more}}).",
      more_tail:", more matches remain",
      updated:"Updated", local_snap:"Local snapshot",
      older_batch:"Showing an older history batch ({{loaded}} loaded) through the earliest authorized item. Regenerate Memory Browser to return to the latest items.",
      k_all:"Current", k_formal:"Formal", k_corr:"Corrections", k_cand:"Candidates", k_topics:"Topics", k_rev:"To Review",
      all_topics:"All topics", uncat:"Uncategorized", topics_hdr:"Topics",
      search:"Search loaded items…", clear:"Clear",
      st_opts:[["current","Current all"],["all","Include history"],["formal","Formal"],["correction","Corrections"],["candidate","Candidates"],["needs_review","To review"],["superseded","Superseded"],["withdrawn","Withdrawn"]],
      src_opts:[["all","All sources"],["note","Notes"],["dialogue","Dialogue"],["mixed","Mixed"]],
      sort_opts:[["updated","Recently revised"],["created","Recently added"],["title","Title"],["priority","Priority"]],
      buckets:{{formal:"Formal",correction:"Correction",candidate:"Candidate",needs_review:"To review",superseded:"Superseded",withdrawn:"Withdrawn",other:"Other"}},
      src_lbl:{{note:"Note",dialogue:"Dialogue",mixed:"Mixed"}},
      showing:"Page shows", of:"loaded", total_vault:"vault current total", items_unit:"item(s)", prev:"Prev", next:"Next",
      scope_batch:"Search scope: current loaded batch", scope_full:"Search scope: filtering full-vault results",
      empty:"No matches in the currently loaded scope.",
      empty_more:"No match in this loaded batch, but older records are unloaded (this does not mean the whole vault has none).",
      err_uninit:"Vault is uninitialized, rules are unavailable, or no authorized knowledge exists yet.",
      err_prefix:"Unavailable: ",
      back_list:"← Back to list", back_prev:"← Previous item",
      sec_cond:"Conditions", sec_exc:"Exceptions & Limits", sec_src:"Sources & Evidence", sec_cues:"Retrieval Cues", sec_links:"Linked Knowledge", sec_hist:"Evolution", sec_meta:"Record Info",
      copy_req:"Copy review request for assistant", req_tpl:"Please review/revise this knowledge item (ID: {{id}}, title: {{title}}):",
      copy_next:"Copy “load older batch” request", next_tpl:"Please open the next older batch of my Lindy Memory Browser (before-cursor: {{cur}}):",
      copy_full_search:"Copy “full-vault search” request", full_search_tpl:"Please search my entire Lindy Memory Browser for “{{q}}” and open the result view.",
      cli_hint:"CLI reference (optional)",
      unloaded_lnk:"View unloaded link #{{id}}", unloaded_req:"Please show me the details of linked knowledge item (ID: {{id}}):",
      more_title:"Older authorized history items are not loaded in this page",
      copied:"Copied to clipboard", manual_copy:"Select the text below and press Ctrl/Cmd+C to copy:",
      sup_by:"Superseded by", sup_of:"Supersedes", rev_n:"Revisions", created:"Created", revised:"Revised", prio:"Priority",
      theme_sys:"System", theme_l:"Light", theme_d:"Dark",
      cue_lbl:{{alias:"Alias",phenomenon_cue:"Phenomenon cue",confusable:"Confusable"}}
    }}
  }};

  const PAGE_SIZE = 30;
  let lang = document.documentElement.lang === "en" ? "en" : "zh-CN";
  let topicFilter = D.initial_topic || "__ALL__";
  let statusFilter = D.initial_status || "current";
  let page = 1;
  let activeId = "";
  let savedScrollY = 0;
  let historyStack = [];

  const el = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}}[c]));
  const fmtTime = (iso) => {{
    if (!iso) return "-";
    const d = new Date(iso);
    if (isNaN(d.getTime())) return String(iso);
    return d.toLocaleString(lang === "zh-CN" ? "zh-CN" : "en-US", {{year:"numeric",month:"short",day:"numeric",hour:"2-digit",minute:"2-digit",hour12:false}});
  }};
  const toast = (msg) => {{
    const t = el("toast");
    t.textContent = msg; t.classList.add("show");
    clearTimeout(toast._tm); toast._tm = setTimeout(() => t.classList.remove("show"), 2000);
  }};
  const showManualCopy = (txt) => {{
    const existing = document.getElementById("manual-copy-box");
    if (existing) existing.remove();
    const box = document.createElement("div");
    box.id = "manual-copy-box";
    box.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.55);display:flex;align-items:center;justify-content:center;padding:16px;z-index:99";
    const card = document.createElement("div");
    card.style.cssText = "background:var(--surface);color:var(--text);border:1px solid var(--border);border-radius:12px;padding:16px;max-width:520px;width:100%";
    const p = document.createElement("div"); p.style.marginBottom = "8px"; p.textContent = T[lang].manual_copy;
    const ta = document.createElement("textarea"); ta.rows = 4; ta.readOnly = true; ta.style.cssText = "width:100%;font-size:13px"; ta.value = txt;
    const cl = document.createElement("button"); cl.type = "button"; cl.textContent = "OK"; cl.style.marginTop = "10px"; cl.onclick = () => box.remove();
    card.append(p, ta, cl); box.append(card); document.body.append(box); ta.select();
  }};
  const copyTxt = (txt) => {{
    if (navigator.clipboard && navigator.clipboard.writeText) {{
      navigator.clipboard.writeText(txt).then(() => toast(T[lang].copied)).catch(() => showManualCopy(txt));
    }} else {{
      try {{
        const ta = document.createElement("textarea"); ta.value = txt; ta.style.position = "fixed"; ta.style.opacity = "0";
        document.body.appendChild(ta); ta.select();
        const ok = document.execCommand && document.execCommand("copy");
        document.body.removeChild(ta);
        if (ok) toast(T[lang].copied); else showManualCopy(txt);
      }} catch (_e) {{ showManualCopy(txt); }}
    }}
  }};

  const allItems = Array.isArray(D.items) ? D.items : [];
  const byId = Object.create(null);
  allItems.forEach((it) => {{ byId[it.id] = it; }});

  function populateSelects() {{
    const tr = T[lang];
    const th = el("theme-sel");
    th.options[0].textContent = tr.theme_sys; th.options[1].textContent = tr.theme_l; th.options[2].textContent = tr.theme_d;
    const fill = (node, opts, cur) => {{
      node.innerHTML = opts.map(([v, l]) => `<option value="${{esc(v)}}">${{esc(l)}}</option>`).join("");
      node.value = cur;
      if (!node.value && opts.length) node.value = opts[0][0];
    }};
    fill(el("st-sel"), tr.st_opts, statusFilter);
    fill(el("src-sel"), tr.src_opts, el("src-sel").value || "all");
    fill(el("sort-sel"), tr.sort_opts, el("sort-sel").value || "updated");
  }}

  function filteredItems() {{
    const q = (el("q").value || "").trim().toLowerCase();
    const srcF = el("src-sel").value || "all";
    const sortF = el("sort-sel").value || "updated";
    const res = allItems.filter((it) => {{
      if (topicFilter !== "__ALL__") {{
        if ((it.topic || "") !== topicFilter) return false;
      }}
      if (statusFilter === "current") {{
        if (it.bucket !== "formal" && it.bucket !== "correction" && it.bucket !== "candidate") return false;
      }} else if (statusFilter !== "all" && it.bucket !== statusFilter) {{
        return false;
      }}
      if (srcF !== "all" && it.src_kind !== srcF) return false;
      if (q) {{
        const hay = `${{it.title}} ${{it.content}} ${{it.topic}} ${{(it.conditions||[]).join(" ")}} ${{(it.exceptions||[]).join(" ")}}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }}
      return true;
    }});
    res.sort((a, b) => {{
      if (sortF === "created") return String(b.created_at).localeCompare(String(a.created_at));
      if (sortF === "title") return String(a.title).localeCompare(String(b.title));
      if (sortF === "priority") {{
        const pa = a.priority === "" ? -999 : Number(a.priority);
        const pb = b.priority === "" ? -999 : Number(b.priority);
        if (pb !== pa) return pb - pa;
      }}
      const tcmp = String(b.updated_at).localeCompare(String(a.updated_at));
      return tcmp !== 0 ? tcmp : String(b.id).localeCompare(String(a.id));
    }});
    return res;
  }}

  function renderDetail() {{
    const tr = T[lang];
    const it = byId[activeId];
    if (!it) {{ activeId = ""; render(); return; }}
    el("list-view").classList.add("hidden");
    el("detail-view").classList.remove("hidden");
    const conds = (it.conditions || []).map((c) => `<li>${{esc(c)}}</li>`).join("");
    const excs = (it.exceptions || []).map((c) => `<li>${{esc(c)}}</li>`).join("");
    const srcs = (it.sources || []).map((s) => `<li>${{esc(s.page)}}${{s.block_id ? ` <span class="sub">(${{esc(s.block_id.slice(0,8))}})</span>` : ""}} <span class="sub">· ${{esc(s.role)}}</span></li>`).join("");
    const cueLines = [];
    Object.keys(it.cues || {{}}).forEach((k) => {{
      const vals = (it.cues[k] || []).join(" / ");
      if (vals) cueLines.push(`<li><strong>${{esc((tr.cue_lbl && tr.cue_lbl[k]) || k)}}</strong>: ${{esc(vals)}}</li>`);
    }});
    const linksHtml = (it.links || []).map((lk) => {{
      if (lk.unloaded) {{
        const req = tr.unloaded_req.replace("{{id}}", lk.to_id || lk.short_id);
        return `<button type="button" class="link-chip is-unloaded" data-copy-txt="${{esc(req)}}">${{esc(tr.unloaded_lnk.replace("{{id}}", lk.short_id || ""))}} <span class="sub">(${{esc(lk.role)}})</span></button>`;
      }}
      if (!byId[lk.to_id]) return "";
      return `<button type="button" class="link-chip" data-open="${{esc(lk.to_id)}}">${{esc(lk.title)}} <span class="sub">(${{esc(lk.role)}})</span></button>`;
    }}).join("");
    const histHtml = [];
    if (it.supersedes_id && byId[it.supersedes_id]) {{
      histHtml.push(`<div>${{esc(tr.sup_of)}}: <button type="button" data-open="${{esc(it.supersedes_id)}}">${{esc(byId[it.supersedes_id].title)}}</button></div>`);
    }} else if (it.supersedes_unloaded && it.supersedes_id) {{
      const req = tr.unloaded_req.replace("{{id}}", it.supersedes_id);
      histHtml.push(`<div>${{esc(tr.sup_of)}}: <button type="button" class="link-chip is-unloaded" data-copy-txt="${{esc(req)}}">${{esc(tr.unloaded_lnk.replace("{{id}}", it.supersedes_id.slice(0,8)))}}</button></div>`);
    }}
    (it.superseded_by || []).forEach((sid) => {{
      if (byId[sid]) histHtml.push(`<div>${{esc(tr.sup_by)}}: <button type="button" data-open="${{esc(sid)}}">${{esc(byId[sid].title)}}</button></div>`);
    }});
    (it.superseded_by_unloaded || []).forEach((sh) => {{
      const req = tr.unloaded_req.replace("{{id}}", sh);
      histHtml.push(`<div>${{esc(tr.sup_by)}}: <button type="button" class="link-chip is-unloaded" data-copy-txt="${{esc(req)}}">${{esc(tr.unloaded_lnk.replace("{{id}}", sh))}}</button></div>`);
    }});
    const reqTxt = tr.req_tpl.replace("{{id}}", it.id).replace("{{title}}", it.title);

    el("detail-view").innerHTML = `
      <div class="detail-head">
        <div>
          <button type="button" id="btn-back-list">${{esc(tr.back_list)}}</button>
          ${{historyStack.length ? `<button type="button" id="btn-back-prev">${{esc(tr.back_prev)}}</button>` : ""}}
        </div>
        <button type="button" id="btn-copy-req" data-req="${{esc(reqTxt)}}">${{esc(tr.copy_req)}}</button>
      </div>
      <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:8px">
        <span class="badge b-${{esc(it.bucket)}}">${{esc(tr.buckets[it.bucket] || it.bucket)}}</span>
        <span class="badge b-superseded">${{esc(tr.src_lbl[it.src_kind] || it.src_kind)}}</span>
        ${{it.topic ? `<span class="sub"># ${{esc(it.topic)}}</span>` : ""}}
      </div>
      <h2 style="margin:0 0 12px;font-size:20px;overflow-wrap:anywhere">${{esc(it.title)}}</h2>
      <div class="detail-body">${{esc(it.content)}}</div>
      ${{conds ? `<div class="detail-sec"><h3>${{esc(tr.sec_cond)}}</h3><ul>${{conds}}</ul></div>` : ""}}
      ${{excs ? `<div class="detail-sec"><h3>${{esc(tr.sec_exc)}}</h3><ul>${{excs}}</ul></div>` : ""}}
      ${{srcs ? `<div class="detail-sec"><h3>${{esc(tr.sec_src)}}</h3><ul>${{srcs}}</ul></div>` : ""}}
      ${{cueLines.length ? `<div class="detail-sec"><h3>${{esc(tr.sec_cues)}}</h3><ul>${{cueLines.join("")}}</ul></div>` : ""}}
      ${{linksHtml ? `<div class="detail-sec"><h3>${{esc(tr.sec_links)}}</h3><div>${{linksHtml}}</div></div>` : ""}}
      ${{histHtml.length ? `<div class="detail-sec"><h3>${{esc(tr.sec_hist)}}</h3>${{histHtml.join("")}}</div>` : ""}}
      <div class="detail-sec"><h3>${{esc(tr.sec_meta)}}</h3>
        <div class="sub">${{esc(tr.created)}}: ${{esc(fmtTime(it.created_at))}} · ${{esc(tr.revised)}}: ${{esc(fmtTime(it.updated_at))}} · ${{esc(tr.rev_n)}}: ${{esc(it.revision)}}${{it.priority !== "" ? ` · ${{esc(tr.prio)}}: ${{esc(it.priority)}}` : ""}} · ID: <code>${{esc(it.short_id)}}</code></div>
      </div>`;
  }}

  function render() {{
    const tr = T[lang];
    const c = D.counts || {{}};
    const loadedN = D.loaded_count != null ? D.loaded_count : allItems.length;
    document.documentElement.lang = lang;
    el("lang-sel").value = lang;
    el("hdr-title").textContent = tr.title + " · " + (D.vault_alias || "");
    el("hdr-sub").textContent = `${{tr.updated}} ${{fmtTime(D.generated_at)}} · ${{tr.local_snap}} · #${{D.instance_short || ""}}`;
    if (D.dashboard_href) {{ el("back-dash").href = D.dashboard_href; el("back-dash").textContent = tr.back_dash; el("back-dash").classList.remove("hidden"); }}
    if (D.scope_mode === "full_search" && D.query_text) {{
      el("note-bar").textContent = tr.full_q.replace("{{q}}", D.query_text).replace("{{loaded}}", loadedN).replace("{{more}}", D.has_more ? tr.more_tail : "");
    }} else if (D.has_more) {{
      el("note-bar").textContent = tr.trunc.replace("{{loaded}}", loadedN).replace("{{total}}", c.current_total || loadedN);
    }} else if (D.before_cursor) {{
      el("note-bar").textContent = tr.older_batch.replace("{{loaded}}", loadedN);
    }} else {{
      el("note-bar").textContent = tr.readonly;
    }}
    el("q").placeholder = tr.search;
    el("clear-btn").textContent = tr.clear;
    el("topics-hdr").textContent = tr.topics_hdr;

    const kpis = D.available ? [
      ["current", c.current_total || 0, tr.k_all],
      ["formal", c.formal_excl_correction || 0, tr.k_formal],
      ["correction", c.correction || 0, tr.k_corr],
      ["candidate", c.candidate || 0, tr.k_cand],
      ["__TOPICS__", c.topics || 0, tr.k_topics],
      ["needs_review", c.needs_review || 0, tr.k_rev],
    ] : [
      ["current", "—", tr.k_all],
      ["formal", "—", tr.k_formal],
      ["correction", "—", tr.k_corr],
      ["candidate", "—", tr.k_cand],
      ["__TOPICS__", "—", tr.k_topics],
      ["needs_review", "—", tr.k_rev],
    ];
    el("kpi-box").innerHTML = kpis.map(([k, v, l]) => `<button type="button" class="kpi${{statusFilter === k ? " is-active" : ""}}" data-kpi="${{k}}"><div class="val">${{esc(v)}}</div><div class="lbl">${{esc(l)}}</div></button>`).join("");

    const sum = Math.max(1, (c.formal_excl_correction||0) + (c.correction||0) + (c.candidate||0) + (c.needs_review||0));
    el("dist-bar").innerHTML = D.available ? [
      ["formal", c.formal_excl_correction||0], ["corr", c.correction||0], ["cand", c.candidate||0], ["rev", c.needs_review||0]
    ].map(([cls, n]) => n > 0 ? `<div class="dist-seg-${{cls}}" style="width:${{((n/sum)*100).toFixed(2)}}%"></div>` : "").join("") : "";

    const topics = Array.isArray(D.topics) ? D.topics : [];
    el("topics-box").innerHTML = `<button type="button" class="topic-btn${{topicFilter === "__ALL__" ? " is-active" : ""}}" data-topic="__ALL__"><span class="topic-name">${{esc(tr.all_topics)}}</span><span class="topic-cnt">${{D.available ? (c.current_total || 0) : "—"}}</span></button>` +
      topics.map((tp) => `<button type="button" class="topic-btn${{topicFilter === tp.topic ? " is-active" : ""}}" data-topic="${{esc(tp.topic)}}"><span class="topic-name">${{esc(tp.topic || tr.uncat)}}</span><span class="topic-cnt">${{tp.total}}</span></button>`).join("");

    if (activeId) {{ renderDetail(); return; }}
    el("detail-view").classList.add("hidden");
    el("list-view").classList.remove("hidden");

    if (!D.available) {{
      el("list-meta").textContent = "";
      el("items-box").innerHTML = `<div class="empty">${{esc(D.error ? (tr.err_prefix + D.error) : tr.err_uninit)}}</div>`;
      el("pager").innerHTML = "";
      el("more-box").innerHTML = "";
      return;
    }}

    const qCur = (el("q").value || "").trim();
    const hits = filteredItems();
    const totalPages = Math.max(1, Math.ceil(hits.length / PAGE_SIZE));
    if (page > totalPages) page = totalPages;
    const slice = hits.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE);
    const scopeTxt = D.scope_mode === "full_search" ? tr.scope_full : tr.scope_batch;
    el("list-meta").innerHTML = `<span>${{esc(`${{tr.showing}} ${{slice.length}} / ${{hits.length}} ${{tr.items_unit}} · ${{tr.of}} ${{loadedN}} · ${{tr.total_vault}} ${{c.current_total || 0}}`)}}</span><span>${{esc(scopeTxt)}}</span>`;

    if (!slice.length) {{
      const emptyMsg = D.has_more ? tr.empty_more : tr.empty;
      const fsBtn = (qCur && D.has_more)
        ? `<div style="margin-top:10px"><button type="button" data-copy-txt="${{esc(tr.full_search_tpl.replace("{{q}}", qCur))}}">${{esc(tr.copy_full_search)}}</button></div>`
        : "";
      el("items-box").innerHTML = `<div class="empty">${{esc(emptyMsg)}}${{fsBtn}}</div>`;
      el("pager").innerHTML = "";
    }} else {{
      el("items-box").innerHTML = slice.map((it) => `
        <div class="item-row" role="button" tabindex="0" data-open="${{esc(it.id)}}">
          <div class="item-title">${{esc(it.title)}}</div>
          ${{it.summary ? `<div class="item-sum">${{esc(it.summary)}}</div>` : ""}}
          <div class="item-tags">
            <span class="badge b-${{esc(it.bucket)}}">${{esc(tr.buckets[it.bucket] || it.bucket)}}</span>
            ${{it.topic ? `<span class="sub">${{esc(it.topic)}}</span>` : ""}}
            <span class="sub">${{esc(tr.src_lbl[it.src_kind] || it.src_kind)}}</span>
            <span class="sub">${{esc(fmtTime(it.updated_at))}}</span>
          </div>
        </div>`).join("");
      el("pager").innerHTML = totalPages > 1
        ? `<button type="button" id="pg-prev"${{page <= 1 ? " disabled" : ""}}>${{esc(tr.prev)}}</button><span>${{page}} / ${{totalPages}}</span><button type="button" id="pg-next"${{page >= totalPages ? " disabled" : ""}}>${{esc(tr.next)}}</button>`
        : "";
    }}

    if (D.has_more && D.next_cursor) {{
      const nextReq = tr.next_tpl.replace("{{cur}}", D.next_cursor);
      const cliParts = ["memory", "--before-cursor", D.next_cursor];
      if (D.query_text) cliParts.push("--query", D.query_text);
      if (D.initial_topic && D.initial_topic !== "__ALL__") cliParts.push("--topic", D.initial_topic);
      if (D.initial_status && D.initial_status !== "current") cliParts.push("--status", D.initial_status);
      const fsAction = qCur
        ? `<button type="button" data-copy-txt="${{esc(tr.full_search_tpl.replace("{{q}}", qCur))}}">${{esc(tr.copy_full_search)}}</button>`
        : "";
      el("more-box").innerHTML = `<div class="more-box">
        <span><strong>${{esc(tr.more_title)}}</strong></span>
        <div style="display:flex;flex-wrap:wrap;gap:8px">
          <button type="button" data-copy-txt="${{esc(nextReq)}}">${{esc(tr.copy_next)}}</button>
          ${{fsAction}}
        </div>
        <details><summary>${{esc(tr.cli_hint)}}</summary><code>${{esc(cliParts.join(" "))}}</code></details>
      </div>`;
    }} else {{
      el("more-box").innerHTML = "";
    }}
  }}

  el("lang-sel").addEventListener("change", (e) => {{ lang = e.target.value; populateSelects(); render(); }});
  el("theme-sel").addEventListener("change", (e) => {{ document.documentElement.setAttribute("data-theme", e.target.value); }});
  el("q").addEventListener("input", () => {{ page = 1; render(); }});
  el("st-sel").addEventListener("change", (e) => {{ statusFilter = e.target.value; page = 1; render(); }});
  el("src-sel").addEventListener("change", () => {{ page = 1; render(); }});
  el("sort-sel").addEventListener("change", () => {{ page = 1; render(); }});
  el("clear-btn").addEventListener("click", () => {{
    el("q").value = ""; topicFilter = "__ALL__"; statusFilter = "current";
    el("st-sel").value = "current"; el("src-sel").value = "all"; el("sort-sel").value = "updated";
    page = 1; activeId = ""; historyStack = []; render();
  }});
  document.addEventListener("click", (e) => {{
    const cp = e.target.closest("[data-copy-txt]");
    if (cp) {{ copyTxt(cp.getAttribute("data-copy-txt") || ""); return; }}
    const kpi = e.target.closest("[data-kpi]");
    if (kpi) {{
      const k = kpi.getAttribute("data-kpi");
      if (k === "__TOPICS__") {{ topicFilter = "__ALL__"; statusFilter = "current"; }}
      else statusFilter = k;
      el("st-sel").value = statusFilter; activeId = ""; historyStack = []; page = 1; render(); return;
    }}
    const tb = e.target.closest("[data-topic]");
    if (tb) {{ topicFilter = tb.getAttribute("data-topic"); activeId = ""; historyStack = []; page = 1; render(); return; }}
    const op = e.target.closest("[data-open]");
    if (op) {{
      const nid = op.getAttribute("data-open");
      if (!activeId) savedScrollY = window.scrollY || 0;
      else if (activeId !== nid) historyStack.push(activeId);
      activeId = nid; render(); window.scrollTo(0, 0); return;
    }}
    if (e.target.id === "btn-back-list") {{ activeId = ""; historyStack = []; render(); window.scrollTo(0, savedScrollY); return; }}
    if (e.target.id === "btn-back-prev") {{ activeId = historyStack.pop() || ""; render(); return; }}
    if (e.target.id === "btn-copy-req") {{ copyTxt(e.target.getAttribute("data-req") || ""); return; }}
    if (e.target.id === "pg-prev" && page > 1) {{ page--; render(); window.scrollTo(0, 0); return; }}
    if (e.target.id === "pg-next") {{ page++; render(); window.scrollTo(0, 0); return; }}
  }});
  document.addEventListener("keydown", (e) => {{
    if (e.key === "Escape" && activeId) {{
      activeId = ""; historyStack = []; render(); window.scrollTo(0, savedScrollY); return;
    }}
    if (e.key === "Enter" || e.key === " ") {{
      const op = e.target.closest && e.target.closest(".item-row[data-open]");
      if (op) {{
        e.preventDefault();
        if (!activeId) savedScrollY = window.scrollY || 0;
        activeId = op.getAttribute("data-open"); render(); window.scrollTo(0, 0);
      }}
    }}
  }});

  populateSelects();
  render();
}})();
</script>
</body>
</html>
"""
    m_sc = re.search(r"<script>(.*?)</script>", rendered, re.S)
    if m_sc:
        digest = base64.b64encode(hashlib.sha256(m_sc.group(1).encode("utf-8")).digest()).decode("ascii")
        rendered = rendered.replace("__SCRIPT_CSP__", f"sha256-{digest}", 1)
    else:
        rendered = rendered.replace("__SCRIPT_CSP__", "none", 1)
    return rendered


def _validate_safe_out_path(target: Path, repo_root: Path) -> tuple[Path | None, str | None]:
    abs_target = Path(os.path.abspath(target))
    if abs_target.is_symlink():
        return None, "refuse_symlink_output_target"
    for anc in (abs_target, *abs_target.parents):
        if os.name == "posix" and str(anc) in _DARWIN_SYS_SYMLINKS:
            continue
        try:
            st_anc = os.lstat(anc)
        except OSError:
            continue
        if is_reparse_or_symlink_stat(st_anc):
            return None, "refuse_symlink_or_junction_path"
    resolved = abs_target.resolve()
    if is_inside_repo(resolved, repo_root):
        return None, "refuse_memory_inside_repo"
    if resolved.exists() and resolved.is_dir():
        return None, "output_path_is_directory"
    return resolved, None


def write_memory_browser(
    paths: StoragePaths,
    snap: dict[str, Any],
    *,
    out_path: Path | None = None,
    default_lang: str = "zh-CN",
    session_ro: bool = False,
    repo_root: Path = REPO_ROOT,
) -> tuple[bool, dict[str, Any]]:
    """Safely write single-file Memory Browser HTML snapshot (zero writes in read-only mode)."""
    if session_ro:
        return False, {"status": "session_readonly", "error": "session_readonly_blocks_memory_write"}
    target = (out_path if out_path is not None else default_memory_path(paths, str(snap.get("instance_short") or "default"))).expanduser()
    resolved, err = _validate_safe_out_path(target, repo_root)
    if err or resolved is None:
        return False, {"status": "unsafe_output_path", "error": err or "unsafe_output_path"}

    full_inst = read_instance_id(paths) or ""
    inst_short = str(snap.get("instance_short") or (full_inst[:8] if full_inst else "uninit"))
    pre_st = None
    if resolved.exists():
        ok_own, own_reason, pre_st = verify_snapshot_ownership(
            resolved,
            expected_inst_short=inst_short,
            expected_full_instance_id=full_inst,
            expected_kind="memory",
        )
        if not ok_own:
            return False, {
                "status": "unsafe_output_path",
                "error": "refuse_overwrite_unowned_file",
                "reason": own_reason,
                "hint": "Choose a new --out path outside existing user/legacy/other-instance HTML files.",
            }

    owner_tag = compute_owner_tag("memory", full_inst)
    html_text = render_memory_browser_html(snap, default_lang=default_lang, owner_tag=owner_tag)
    tmp_path: Path | None = None
    try:
        resolved.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".lindy_mem_", suffix=".html.tmp", dir=str(resolved.parent))
        tmp_path = Path(tmp_name)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(html_text)
        if pre_st is not None:
            try:
                cur_st = os.lstat(resolved)
                if is_reparse_or_symlink_stat(cur_st) or _stat_sig(cur_st) != _stat_sig(pre_st):
                    tmp_path.unlink(missing_ok=True)
                    return False, {"status": "unsafe_output_path", "error": "target_replaced_during_write"}
            except FileNotFoundError:
                pass
        os.replace(str(tmp_path), str(resolved))
        tmp_path = None
    except OSError as exc:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        return False, {"status": "write_failed", "error": type(exc).__name__}
    return True, {
        "status": "ok",
        "path": str(resolved),
        "bytes": len(html_text.encode("utf-8")),
        "generated_at": snap.get("generated_at"),
        "instance_short": snap.get("instance_short"),
        "item_count": len(snap.get("items") or []),
        "loaded_count": int(snap.get("loaded_count") or len(snap.get("items") or [])),
        "has_more": bool(snap.get("has_more")),
        "next_cursor": str(snap.get("next_cursor") or ""),
        "truncated": bool(snap.get("truncated")),
        "scope_mode": str(snap.get("scope_mode") or "batch"),
    }
