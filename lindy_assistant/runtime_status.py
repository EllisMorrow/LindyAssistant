"""Unified read-only runtime status collector & opt-in privacy-safe call logger (v0.14.0).

Design & security invariants:
- Pure Python 3.10+ stdlib; ZERO new dependencies, ZERO daemons, ZERO implicit writes.
- Single authoritative source of truth for:
  1. `status` / `status --summary` (compact ~100-200 token chat summary)
  2. `dashboard` (single-file local HTML control panel)
  3. `memory` (single-file read-only Memory Browser)
  4. `runtime-calls` (optional recent invocation history)
- Accurate mutually-exclusive knowledge statistics (`v0.13.1` fix):
  - Counts BOTH `status == 'active'` and `status == 'candidate'` authorized items (never drops candidates!).
  - Keeps `formal_excl_correction`, `correction`, and `candidate` mutually exclusive so they sum
    exactly to `current_total`; `formal` explicitly includes `correction`.
  - Tracks `topics` across all `current_total` authorized items (plus `topics_formal` / `topics_candidate`).
  - Separates `needs_review` (`stale`) and history (`superseded`, `withdrawn`, `isolated`) from `current_total`.
  - Filters strictly by live `ScopeRules` (`exclude` / `catalog_only` never leak into counts or topics!).
  - Honest error state: returns `available: False` with `stats_error` when DB is unreadable — never fakes 0!
- Passes live read-only `conn` + `effective_rules` to `list_checkpoints()` so legitimate tasks are
  never falsely redacted as `restricted_free_text`, while genuinely restricted tasks stay protected.
- Full real paths (`data_root_full`, `cache_root_full`) are populated ONLY when `include_full_paths=True`
  (strictly for the user's private local HTML panel — never in chat summaries, diagnostics, or public exports).
- Optional call log (`<cache_root>/runtime_calls_<instance_id>.jsonl`) is **default OFF**, capped at 200
  sanitized metadata rows, per-instance, and strictly skips writes in read-only / uninitialized environments.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Any

from . import __schema_version__, __version__
from .checkpoints import list_checkpoints
from .graphs import list_graphs
from .knowledge import DISTILLABLE_SCOPES, _is_legacy_unapproved_ai_active, is_dialogue_source
from .local_llm import load_llm_health, load_local_llm_config, resolve_retrieval_mode
from .paths import StoragePaths, inspect_env_state, load_vault_registry, read_instance_id
from .relation_index import get_relation_index_status, load_relation_policy
from .scope import ScopeRules, classify_page, has_unexpected_missing_rules, load_persisted_rules_checked
from .semantic import get_semantic_status
from .tools import load_raw_config, probe_tools

RUNTIME_LOG_CONFIG_KEY = "runtime_log"
MAX_CALL_LOG_ENTRIES = 200
_SAFE_ENUM_RE = re.compile(r"^[A-Za-z0-9_.:/-]{0,64}$")
_CANDIDATE_KINDS = frozenset({"candidate", "ai_inference"})


def _now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _instance_tag(paths: StoragePaths) -> str:
    raw = read_instance_id(paths)
    if raw:
        return re.sub(r"[^A-Za-z0-9_-]", "", raw)[:24] or "inst"
    return hashlib.sha256(str(paths.data_root.resolve()).encode("utf-8")).hexdigest()[:12]


def call_log_path(paths: StoragePaths) -> Path:
    return paths.cache_root / f"runtime_calls_{_instance_tag(paths)}.jsonl"


def is_call_log_enabled(paths: StoragePaths) -> bool:
    raw = load_raw_config(paths)
    sub = raw.get(RUNTIME_LOG_CONFIG_KEY)
    return isinstance(sub, dict) and bool(sub.get("enabled", False))


def set_call_log_enabled(paths: StoragePaths, enabled: bool) -> dict[str, Any]:
    from .fsutil import atomic_write_json, file_lock

    paths.data_root.mkdir(parents=True, exist_ok=True)
    with file_lock(paths.data_root / "config.lock"):
        raw = load_raw_config(paths)
        raw[RUNTIME_LOG_CONFIG_KEY] = {"enabled": bool(enabled), "max_entries": MAX_CALL_LOG_ENTRIES}
        atomic_write_json(paths.config_file, raw)
    return {"ok": True, "enabled": bool(enabled), "max_entries": MAX_CALL_LOG_ENTRIES}


def _clean_token(val: Any, max_len: int = 64) -> str:
    s = str(val or "").strip()[:max_len]
    return s if _SAFE_ENUM_RE.match(s) else "redacted"


def record_runtime_call(
    paths: StoragePaths,
    *,
    component: str,
    action: str,
    backend: str = "",
    model_kind: str = "",
    status: str = "ok",
    elapsed_ms: float | None = None,
    error_kind: str = "",
    result_chars: int | None = None,
    usage_total_tokens: int | None = None,
    read_only: bool = False,
) -> bool:
    """Append one minimal metadata record ONLY when `runtime_log.enabled=true` and writable."""
    if read_only or not paths.data_root.is_dir() or not is_call_log_enabled(paths):
        return False
    rec: dict[str, Any] = {
        "ts": _now_iso(),
        "inst": _instance_tag(paths)[:12],
        "component": _clean_token(component, 32),
        "action": _clean_token(action, 32),
        "backend": _clean_token(backend, 32),
        "model_kind": _clean_token(model_kind, 24),
        "status": _clean_token(status, 24),
    }
    if elapsed_ms is not None:
        rec["elapsed_ms"] = round(max(0.0, float(elapsed_ms)), 1)
    if error_kind:
        rec["error_kind"] = _clean_token(error_kind, 48)
    if result_chars is not None and result_chars >= 0:
        rec["result_chars"] = int(result_chars)
    if usage_total_tokens is not None and usage_total_tokens >= 0:
        rec["total_tokens"] = int(usage_total_tokens)
    try:
        lp = call_log_path(paths)
        lp.parent.mkdir(parents=True, exist_ok=True)
        existing: list[str] = []
        if lp.is_file():
            existing = lp.read_text(encoding="utf-8", errors="replace").splitlines()[-MAX_CALL_LOG_ENTRIES + 1 :]
        existing.append(json.dumps(rec, ensure_ascii=False, separators=(",", ":")))
        tmp = lp.with_suffix(".jsonl.tmp")
        tmp.write_text("\n".join(existing) + "\n", encoding="utf-8")
        tmp.replace(lp)
        return True
    except OSError:
        return False


def read_runtime_calls(paths: StoragePaths, *, limit: int = 40) -> dict[str, Any]:
    """Read-only view of optional recent invocation history (never creates files)."""
    enabled = is_call_log_enabled(paths)
    lp = call_log_path(paths)
    if not lp.is_file():
        return {
            "enabled": enabled,
            "available": False,
            "reason": "disabled_by_default" if not enabled else "no_calls_recorded_yet",
            "count": 0,
            "items": [],
        }
    try:
        lines = lp.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {"enabled": enabled, "available": False, "reason": "read_error", "count": 0, "items": []}
    items: list[dict[str, Any]] = []
    for ln in reversed(lines[-max(1, min(MAX_CALL_LOG_ENTRIES, int(limit))) :]):
        ln = ln.strip()
        if not ln:
            continue
        try:
            obj = json.loads(ln)
            if isinstance(obj, dict):
                items.append(obj)
        except json.JSONDecodeError:
            continue
    return {
        "enabled": enabled,
        "available": True,
        "reason": "" if enabled else "history_retained_logging_now_disabled",
        "count": len(items),
        "items": items,
    }


def _safe_backup_summary(paths: StoragePaths) -> dict[str, Any]:
    if not paths.backups_dir.is_dir():
        return {"count": 0, "latest_name": None, "latest_at": None, "latest_size_bytes": 0, "verified_by_check": False}
    try:
        zips = sorted(
            (p for p in paths.backups_dir.iterdir() if p.is_file() and p.suffix.lower() == ".zip"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
    except OSError:
        return {"count": 0, "latest_name": None, "latest_at": None, "latest_size_bytes": 0, "verified_by_check": False}
    if not zips:
        return {"count": 0, "latest_name": None, "latest_at": None, "latest_size_bytes": 0, "verified_by_check": False}
    st = zips[0].stat()
    dt_s = _dt.datetime.fromtimestamp(st.st_mtime, tz=_dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    return {
        "count": len(zips),
        "latest_name": zips[0].name,
        "latest_at": dt_s,
        "latest_size_bytes": int(st.st_size),
        "verified_by_check": False,  # Existence alone is never claimed as verified restore integrity.
    }


def _blocked_knowledge_ids(
    conn: sqlite3.Connection,
    graph_id: str,
    effective_rules: ScopeRules | None,
) -> set[str]:
    """Return knowledge_ids blocked by live ScopeRules, missing/non-distillable/read_failed
    catalog_state, or changed/missing image_evidence (aligned with `knowledge.py`).

    Single bulk pass (zero N+1 queries) so 10,000+ item graphs remain fast.
    """
    blocked: set[str] = set()
    # Fetch all distinct source pages & image pages once
    src_pages = {
        str(r[0]) for r in conn.execute(
            "SELECT DISTINCT source_page FROM knowledge_sources WHERE graph_id = ?", (graph_id,)
        ).fetchall()
    }
    img_pages = {
        str(r[0]) for r in conn.execute(
            "SELECT DISTINCT source_page FROM image_evidence WHERE graph_id = ?", (graph_id,)
        ).fetchall()
    }
    non_dlg_pages = sorted(p for p in (src_pages | img_pages) if not is_dialogue_source(p))
    cat_map: dict[str, tuple[str, str]] = {}
    for i in range(0, len(non_dlg_pages), 400):
        ch = non_dlg_pages[i : i + 400]
        ph = ",".join("?" for _ in ch)
        for pg, sc, st in conn.execute(
            f"SELECT page, scope_state, status FROM catalog_state WHERE graph_id = ? AND page IN ({ph})",
            (graph_id, *ch),
        ).fetchall():
            cat_map[str(pg)] = (str(sc), str(st))

    hard_blocked_pages: set[str] = set()
    for sp in (src_pages | img_pages):
        if is_dialogue_source(sp):
            if effective_rules is not None and classify_page(sp, effective_rules) == "exclude":
                hard_blocked_pages.add(sp)
            continue
        if effective_rules is not None and classify_page(sp, effective_rules) not in DISTILLABLE_SCOPES:
            hard_blocked_pages.add(sp)
            continue
        cm = cat_map.get(sp)
        if cm is None or cm[0] not in DISTILLABLE_SCOPES or cm[1] == "read_failed":
            hard_blocked_pages.add(sp)

    if hard_blocked_pages:
        plist = sorted(hard_blocked_pages)
        for i in range(0, len(plist), 400):
            ch = plist[i : i + 400]
            ph = ",".join("?" for _ in ch)
            for (kid,) in conn.execute(
                f"SELECT DISTINCT knowledge_id FROM knowledge_sources WHERE graph_id = ? AND source_page IN ({ph})",
                (graph_id, *ch),
            ).fetchall():
                blocked.add(str(kid))
            for (kid,) in conn.execute(
                f"SELECT DISTINCT knowledge_id FROM image_evidence WHERE graph_id = ? AND source_page IN ({ph})",
                (graph_id, *ch),
            ).fetchall():
                blocked.add(str(kid))

    # Block items whose image evidence changed or went missing (matches knowledge.py:4202)
    try:
        for (kid,) in conn.execute(
            "SELECT DISTINCT knowledge_id FROM image_evidence WHERE graph_id = ? AND evidence_status IN ('changed', 'missing')",
            (graph_id,),
        ).fetchall():
            blocked.add(str(kid))
    except sqlite3.DatabaseError:
        pass
    return blocked


def _safe_knowledge_counts(
    paths: StoragePaths,
    graph_id: str | None,
    *,
    effective_rules: ScopeRules | None = None,
    rules_unreadable: bool = False,
    rules_error: str = "",
) -> dict[str, Any]:
    """Authoritative, mutually-exclusive, permission-checked knowledge counts (`v0.13.1` fix).

    - `current_total` = `formal_excl_correction` + `correction` + `candidate`
    - `formal` = `formal_excl_correction` + `correction` (explicitly includes manual corrections)
    - `needs_review` (`stale`) & history (`superseded`, `withdrawn`, `other_status`) are tracked separately.
    - `isolated` rows are intentionally excluded (neither counted nor added to `all_records_total`) to avoid
      disclosing revoked-item counts.
    - `all_records_total` = `current_total` + `stale` + `superseded` + `withdrawn` + `other_status`.
    - Requires at least one `knowledge_sources` row (matches `knowledge.py` provenance invariant).
    - `topics` spans ALL authorized `current_total` items (`active` + `candidate`).
    - Returns `available: False` with `stats_error` on DB/rules failure — NEVER fakes 0!
    """
    out: dict[str, Any] = {
        "available": False,
        "stats_error": "",
        "current_total": 0,
        "formal": 0,
        "formal_excl_correction": 0,
        "correction": 0,
        "correction_legacy": 0,
        "candidate": 0,
        "stale": 0,
        "needs_review": 0,
        "superseded": 0,
        "withdrawn": 0,
        "isolated": 0,
        "other_status": 0,
        "all_records_total": 0,
        "topics": 0,
        "topics_formal": 0,
        "topics_candidate": 0,
        "recent_items": [],
        "scope_note": "authorized_only",
    }
    if not graph_id or not paths.state_db.is_file():
        return out
    if rules_unreadable:
        out["stats_error"] = rules_error or "rules_unreadable"
        return out
    conn = None
    try:
        conn = sqlite3.connect(f"{paths.state_db.resolve().as_uri()}?mode=ro", uri=True)
        blocked_ids = _blocked_knowledge_ids(conn, graph_id, effective_rules)
        rows = conn.execute(
            """
            SELECT ki.knowledge_id, ki.topic, ki.title, ki.kind, ki.status,
                   ki.created_at, ki.updated_at, ki.unverified_notes_json
            FROM knowledge_items ki
            WHERE ki.graph_id = ?
              AND EXISTS (
                SELECT 1 FROM knowledge_sources ks0
                WHERE ks0.knowledge_id = ki.knowledge_id AND ks0.graph_id = ki.graph_id
              )
            """,
            (graph_id,),
        ).fetchall()
        out["available"] = True

        topics_all: set[str] = set()
        topics_formal: set[str] = set()
        topics_cand: set[str] = set()
        recent_pool: list[tuple[str, dict[str, str]]] = []

        for kid, topic, title, kind, st, cat, uat, unv_notes in rows:
            kid_s = str(kid)
            if kid_s in blocked_ids:
                continue
            ks = str(kind or "").strip()
            ss = str(st or "").strip()
            tp_s = str(topic or "").strip()
            ts_eff = str(uat or cat or "").strip()

            if ss == "active":
                is_unapproved_ai = ks == "candidate" or _is_legacy_unapproved_ai_active(ks, ss, unv_notes)
                if ks == "manual_correction":
                    out["correction"] += 1
                    bkt = "correction"
                    if tp_s:
                        topics_all.add(tp_s)
                        topics_formal.add(tp_s)
                elif is_unapproved_ai:
                    out["candidate"] += 1
                    bkt = "candidate"
                    if tp_s:
                        topics_all.add(tp_s)
                        topics_cand.add(tp_s)
                else:
                    out["formal_excl_correction"] += 1
                    bkt = "formal"
                    if tp_s:
                        topics_all.add(tp_s)
                        topics_formal.add(tp_s)
                recent_pool.append((ts_eff, {
                    "id": kid_s[:8],
                    "title": str(title or "")[:80],
                    "topic": tp_s[:48],
                    "bucket": bkt,
                    "ts": ts_eff,
                }))
            elif ss == "candidate":
                out["candidate"] += 1
                if tp_s:
                    topics_all.add(tp_s)
                    topics_cand.add(tp_s)
                recent_pool.append((ts_eff, {
                    "id": kid_s[:8],
                    "title": str(title or "")[:80],
                    "topic": tp_s[:48],
                    "bucket": "candidate",
                    "ts": ts_eff,
                }))
            elif ss == "stale":
                out["stale"] += 1
            elif ss == "superseded":
                out["superseded"] += 1
            elif ss == "withdrawn":
                out["withdrawn"] += 1
            elif ss == "isolated":
                # Do NOT count isolated/revoked records when rules restrict visibility
                continue
            else:
                out["other_status"] += 1

        # Legacy page-level manual_corrections table (tracked separately to avoid double-counting;
        # fail closed against both live ScopeRules and catalog_state!)
        try:
            mc_rows = conn.execute(
                "SELECT page FROM manual_corrections WHERE graph_id = ? AND isolated = 0",
                (graph_id,),
            ).fetchall()
            mc_pages = sorted({str(r[0] or "") for r in mc_rows if r[0]})
            mc_cat: dict[str, str] = {}
            for i in range(0, len(mc_pages), 400):
                ch = mc_pages[i : i + 400]
                ph = ",".join("?" for _ in ch)
                for pg, sc in conn.execute(
                    f"SELECT page, scope_state FROM catalog_state WHERE graph_id = ? AND page IN ({ph})",
                    (graph_id, *ch),
                ).fetchall():
                    mc_cat[str(pg)] = str(sc)
            leg_n = 0
            for (pg,) in mc_rows:
                pg_s = str(pg or "")
                if not pg_s:
                    continue
                if effective_rules is not None and classify_page(pg_s, effective_rules) not in DISTILLABLE_SCOPES:
                    continue
                if mc_cat.get(pg_s) not in DISTILLABLE_SCOPES:
                    continue
                leg_n += 1
            out["correction_legacy"] = leg_n
        except sqlite3.DatabaseError:
            pass

        out["formal"] = out["formal_excl_correction"] + out["correction"]
        out["current_total"] = out["formal"] + out["candidate"]
        out["needs_review"] = out["stale"]
        out["all_records_total"] = (
            out["current_total"]
            + out["stale"]
            + out["superseded"]
            + out["withdrawn"]
            + out["other_status"]
        )
        out["topics"] = len(topics_all)
        out["topics_formal"] = len(topics_formal)
        out["topics_candidate"] = len(topics_cand)

        recent_pool.sort(key=lambda pair: pair[0], reverse=True)
        out["recent_items"] = [it for _ts, it in recent_pool[:6]]
    except sqlite3.DatabaseError as exc:
        out["available"] = False
        out["stats_error"] = type(exc).__name__
    finally:
        if conn is not None:
            conn.close()
    return out


def classify_task_bucket(raw_status: str) -> str:
    """Map exact and custom task statuses to honest user-facing buckets.

    Unknown custom statuses return `other` (never falsely claimed as completed or healthy!).
    """
    st = (raw_status or "").strip().lower()
    if not st:
        return "other"
    if st in ("completed", "done", "closed", "finished"):
        return "completed"
    if st.startswith("paused") or st in ("suspended", "on_hold", "blocked"):
        return "paused"
    if st.startswith(("ready_for_", "waiting", "pending_verify", "review")) or "blind" in st:
        return "waiting_verify"
    if st in ("active", "in_progress", "running", "open") or st.startswith("active_"):
        return "active"
    return "other"


def _safe_tasks_summary(
    paths: StoragePaths,
    graph_id: str | None,
    *,
    effective_rules: ScopeRules | None = None,
) -> dict[str, Any]:
    empty = {
        "count": 0,
        "active_count": 0,
        "paused_count": 0,
        "waiting_verify_count": 0,
        "completed_count": 0,
        "other_count": 0,
        "items": [],
    }
    if not graph_id or not paths.data_root.is_dir():
        return empty
    conn = None
    if paths.state_db.is_file():
        try:
            conn = sqlite3.connect(f"{paths.state_db.resolve().as_uri()}?mode=ro", uri=True)
        except sqlite3.Error:
            conn = None
    try:
        # Pass live read-only `conn` + `effective_rules` so legitimate tasks are NOT falsely redacted!
        raw_tasks = list_checkpoints(paths, graph_id=graph_id, conn=conn, effective_rules=effective_rules)
    finally:
        if conn is not None:
            conn.close()

    items: list[dict[str, Any]] = []
    buckets = {"active": 0, "paused": 0, "waiting_verify": 0, "completed": 0, "other": 0}
    for tk in raw_tasks[:40]:
        raw_st = str(tk.get("status") or "")
        bucket = classify_task_bucket(raw_st)
        buckets[bucket] += 1
        restricted = bool(tk.get("restricted_free_text"))
        topic_s = "" if restricted else str(tk.get("topic") or "").strip()[:64]
        goal_s = "" if restricted else str(tk.get("goal") or "").strip()[:120]
        pause_s = "" if restricted else str(tk.get("pause_reason") or "").strip()[:80]
        next_s = "" if restricted else str(tk.get("next_step") or "").strip()[:100]
        display_name = "" if restricted else (topic_s or (goal_s[:48] if goal_s else ""))
        items.append({
            "task_id": str(tk.get("task_id") or ""),
            "display_name": display_name,
            "status": raw_st or "unknown",
            "status_bucket": bucket,
            "topic": topic_s,
            "goal": goal_s,
            "pause_reason": pause_s,
            "next_step": next_s,
            "updated_at": str(tk.get("updated_at") or ""),
            "pending_count": int(tk.get("pending_count") or 0),
            "completed_count": int(tk.get("completed_count") or 0),
            "study_stage_count": int(tk.get("study_stage_count") or 0),
            "restricted": restricted,
            "empty_meta": (not restricted and not topic_s and not goal_s),
        })
    # Count remaining tasks beyond slice accurately too
    for tk in raw_tasks[40:]:
        buckets[classify_task_bucket(str(tk.get("status") or ""))] += 1
    return {
        "count": len(raw_tasks),
        "active_count": buckets["active"],
        "paused_count": buckets["paused"],
        "waiting_verify_count": buckets["waiting_verify"],
        "completed_count": buckets["completed"],
        "other_count": buckets["other"],
        "items": items,
    }


def _short_path(p: Path) -> str:
    parts = p.parts
    if len(parts) <= 2:
        return p.name or str(p)
    return f"…/{parts[-2]}/{parts[-1]}"


def _extract_last_call_map(calls_data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    seen: dict[str, dict[str, Any]] = {}
    for it in calls_data.get("items") or []:
        comp = str(it.get("component") or "")
        if comp and comp not in seen:
            seen[comp] = it
    return seen


def collect_runtime_status(
    paths: StoragePaths,
    *,
    graph_arg: str | None = None,
    session_ro: bool = False,
    deep_probe: bool = False,
    source_label: str = "default_bootstrap",
    calls_limit: int = 40,
    include_full_paths: bool = False,
) -> dict[str, Any]:
    """Build single authoritative, read-only status snapshot (zero writes, zero LLM calls)."""
    env = inspect_env_state(paths)
    inst_id = env.get("instance_id")
    reg = load_vault_registry()
    norm_dr = os.path.normcase(str(paths.data_root.resolve()))
    alias = next(
        (k for k, v in reg.items() if os.path.normcase(str(Path(os.path.expandvars(v)).expanduser().resolve())) == norm_dr),
        None,
    )

    glist = list_graphs(paths)
    active_graph = None
    graph_missing = False
    if graph_arg:
        active_graph = next((g for g in glist if g.get("name") == graph_arg or g.get("graph_id") == graph_arg), None)
        if active_graph is None:
            graph_missing = True
    else:
        active_graph = next((g for g in glist if g.get("is_default")), glist[0] if glist else None)
    gid = str(active_graph["graph_id"]) if (active_graph and active_graph.get("graph_id")) else None

    # Resolve persisted scope rules ONCE and share across knowledge counts, tasks & relation index
    rules_obj: ScopeRules | None = None
    rules_status = "not_configured"
    rules_unreadable = False
    rules_error = ""
    rel_index_info: dict[str, Any] = {"mode": "unknown", "built": False, "status": "unknown"}
    if graph_missing:
        rules_status = "graph_not_found"
        rules_unreadable = True
        rules_error = "graph_not_found"
    elif gid and paths.state_db.is_file():
        try:
            r_obj, r_st = load_persisted_rules_checked(paths.data_root, gid)
            rules_obj = r_obj
            if r_st == "rules_unreadable":
                rules_status = "unreadable"
                rules_unreadable = True
                rules_error = "rules_unreadable"
            elif r_st == "missing":
                missing_unexpected = False
                _rconn = None
                try:
                    _rconn = sqlite3.connect(f"{paths.state_db.resolve().as_uri()}?mode=ro", uri=True)
                    missing_unexpected = has_unexpected_missing_rules(_rconn, gid)
                except sqlite3.DatabaseError:
                    missing_unexpected = False
                finally:
                    if _rconn is not None:
                        _rconn.close()
                if missing_unexpected:
                    rules_status = "missing_unexpectedly"
                    rules_unreadable = True
                    rules_error = "rules_missing_unexpectedly"
                else:
                    rules_status = "not_configured"
            elif r_obj is not None:
                rules_status = "ok"
            pol = load_relation_policy(paths, gid)
            rst = get_relation_index_status(paths, gid, rules=r_obj, policy=pol)
            r_exists = bool(rst.get("exists"))
            r_raw_st = str(rst.get("status") or ("not_built" if not r_exists else "unknown"))
            rel_index_info = {
                "mode": str(rst.get("index_mode") or pol.index_mode),
                "built": r_exists and r_raw_st != "corrupt",
                "status": r_raw_st if r_exists else "not_built",
            }
        except Exception:
            rules_status = "check_error"
            rules_unreadable = True
            rules_error = "rules_check_error"
            rel_index_info = {"mode": "unknown", "built": False, "status": "check_error"}

    # Authoritative permission-safe knowledge counts & tasks summary
    k_counts = _safe_knowledge_counts(
        paths,
        gid,
        effective_rules=rules_obj,
        rules_unreadable=rules_unreadable,
        rules_error=rules_error,
    )
    tasks_sum = _safe_tasks_summary(paths, gid, effective_rules=rules_obj)
    backup_sum = _safe_backup_summary(paths)
    calls_data = read_runtime_calls(paths, limit=calls_limit)
    last_calls = _extract_last_call_map(calls_data)

    # Semantic model (BGE-M3)
    sem_raw = get_semantic_status(paths, gid)
    sem_st = str(sem_raw.get("semantic_status") or "disabled")
    sem_installed = sem_st in ("ready", "idle", "loaded", "needs_sync", "available", "installed")
    sem_ready = bool(sem_raw.get("runtime_ready") or sem_st in ("ready", "idle", "loaded"))
    sem_lc = last_calls.get("semantic") or last_calls.get("bge_m3")

    # Local LLM
    llm_cfg = load_local_llm_config(paths)
    llm_hl = load_llm_health(paths)
    llm_lc = last_calls.get("local_llm")
    llm_degraded = bool(llm_hl.get("breaker_open") or (llm_hl.get("checked") and llm_hl.get("last_result") == "error"))
    llm_avail: bool | None = None
    if not llm_cfg["configured"]:
        llm_avail = False
    elif llm_hl.get("breaker_open"):
        llm_avail = False
    elif llm_hl.get("checked"):
        llm_avail = llm_hl.get("last_result") == "ok"

    # External tools (dynamic, honest about unconfigured/unprobed tools)
    raw_tools = probe_tools(paths, deep=deep_probe)
    tool_entries: list[dict[str, Any]] = []
    tool_purposes = {
        "tine": ("Read outline notes and links", "读取大纲笔记和引用关系"),
        "caelune": ("Read papers and PDF references", "读取论文和 PDF 资料"),
        "lindy_engine": ("Run structured conditional research", "进行结构化条件研究"),
        "quickkv": ("Query structured catalogs and terms", "查询结构化词库与知识信息"),
    }
    tool_display_names = {
        "tine": ("Tine", "Tine 大纲工具"),
        "caelune": ("Caelune", "文献工具（Caelune）"),
        "lindy_engine": ("Lindy Engine", "林迪引擎"),
        "quickkv": ("QuickKV", "QuickKV 词库"),
    }
    for tname, tinfo in raw_tools.items():
        if not isinstance(tinfo, dict):
            continue
        t_lc = last_calls.get(tname)
        caps = tinfo.get("capabilities") if isinstance(tinfo.get("capabilities"), dict) else {}
        t_checked = bool(deep_probe or caps)
        t_degraded = bool(caps.get("doctor_status") == "timeout" and caps.get("read_available"))
        t_deg_reason = "doctor_timeout_refs_ok" if t_degraded else (str(tinfo.get("note") or "")[:64] if tinfo.get("configured") and not tinfo.get("available") else "")
        p_en, p_zh = tool_purposes.get(tname, ("Optional external tool", "可选外置工具"))
        dn_en, dn_zh = tool_display_names.get(tname, (tname, tname))
        tool_entries.append({
            "name": tname,
            "display_en": dn_en,
            "display_zh": dn_zh,
            "purpose_en": p_en,
            "purpose_zh": p_zh,
            "configured": bool(tinfo.get("configured")),
            "enabled": bool(tinfo.get("configured")),
            "installed": bool(tinfo.get("available")),
            "checked": t_checked,
            "last_check_result": ("ok" if tinfo.get("functional") else ("degraded" if t_degraded else ("error" if t_checked and not tinfo.get("available") else "unchecked"))),
            "available": bool(caps.get("read_available")) if caps else (bool(tinfo.get("available")) if (tinfo.get("configured") and t_checked) else None),
            "last_called": t_lc.get("ts") if t_lc else None,
            "last_call_ok": (t_lc.get("status") == "ok") if t_lc else None,
            "degraded": t_degraded,
            "degraded_reason": t_deg_reason,
        })

    wc_exists = (Path(__file__).resolve().parent.parent / "tools" / "window_capture" / "cli.py").is_file()
    tool_entries.append({
        "name": "window_capture",
        "display_en": "Window Capture",
        "display_zh": "后台截图",
        "purpose_en": "Capture visible app window in background",
        "purpose_zh": "读取当前应用窗口中的可见信息",
        "configured": wc_exists,
        "enabled": wc_exists,
        "installed": wc_exists,
        "checked": False,
        "last_check_result": "unchecked",
        "available": None,
        "last_called": (last_calls.get("window_capture") or {}).get("ts"),
        "last_call_ok": ((last_calls.get("window_capture") or {}).get("status") == "ok") if last_calls.get("window_capture") else None,
        "degraded": False,
        "degraded_reason": "",
    })

    # Overall health & actionable issues
    issues: list[dict[str, str]] = []
    env_st = str(env.get("env_state") or "unknown")
    if env_st == "db_corrupt":
        issues.append({"severity": "error", "code": "db_corrupt", "msg_en": "state.db failed integrity header check.", "msg_zh": "state.db 文件头校验失败，请勿覆盖并检查备份。"})
    elif env_st in ("missing_dir", "empty_dir", "config_only_no_db"):
        issues.append({"severity": "info", "code": env_st, "msg_en": "Vault is not initialized yet.", "msg_zh": "当前知识库尚未初始化。"})
    elif env_st == "unverified_restore":
        issues.append({"severity": "warning", "code": "unverified_restore", "msg_en": "Restored graph binding requires verification.", "msg_zh": "恢复后的图谱绑定尚待核验。"})
    if rules_status in ("unreadable", "missing_unexpectedly", "check_error"):
        issues.append({"severity": "error", "code": f"rules_{rules_status}", "msg_en": f"Scope rules status: {rules_status}", "msg_zh": f"权限规则异常：{rules_status}"})
    if k_counts.get("stats_error"):
        issues.append({"severity": "warning", "code": "stats_unavailable", "msg_en": "Knowledge statistics could not be computed completely.", "msg_zh": "知识统计暂时无法完整读取，请检查数据库或权限规则。"})
    if llm_cfg["enabled"] and llm_hl.get("breaker_open"):
        issues.append({"severity": "warning", "code": "llm_breaker_open", "msg_en": "Local LLM circuit breaker active (fallback enabled).", "msg_zh": "本地语言模型暂不可用，已触发冷却保护并自动降级。"})
    if k_counts["needs_review"] > 0:
        issues.append({"severity": "info", "code": "stale_knowledge", "msg_en": f"{k_counts['needs_review']} item(s) need review.", "msg_zh": f"有 {k_counts['needs_review']} 条待复核知识。"})

    if any(i["severity"] == "error" for i in issues):
        health = "error"
    elif any(i["severity"] == "warning" for i in issues):
        health = "warning"
    elif not env.get("initialized"):
        health = "uninitialized"
    else:
        health = "healthy"

    eff_mode = resolve_retrieval_mode(semantic_used=sem_ready, llm_used=bool(llm_cfg["enabled"] and not llm_hl.get("breaker_open")))

    vault_obj: dict[str, Any] = {
        "alias": alias or paths.data_root.name,
        "instance_id": inst_id or "",
        "instance_short": (inst_id[:8] if inst_id else "uninit"),
        "source": source_label,
        "access_mode": "session_readonly" if session_ro else "read_write",
        "initialized": bool(env.get("initialized")),
        "env_state": env_st,
        "isolation_ok": bool(source_label != "conflict"),
        "data_root_display": _short_path(paths.data_root),
        "cache_root_display": _short_path(paths.cache_root),
        "graph_name": str(active_graph.get("name") or "") if active_graph else "",
        "graph_id_short": (gid[:8] if gid else ""),
        "graph_count": len(glist),
        "binding_verified": bool(active_graph.get("binding_verified", True)) if active_graph else False,
    }
    if include_full_paths:
        # Private local panel only — never emitted by `status --summary` or diagnostic copy!
        vault_obj["data_root_full"] = str(paths.data_root.resolve())
        vault_obj["cache_root_full"] = str(paths.cache_root.resolve())

    return {
        "schema": "lindy.runtime_status/1",
        "generated_at": _now_iso(),
        "health": health,
        "vault": vault_obj,
        "knowledge": k_counts,
        "models": {
            "effective_mode": eff_mode,
            "core_retrieval": {
                "display_en": "Core Retrieval",
                "display_zh": "基础检索",
                "purpose_en": "Find notes by keywords, titles, and links",
                "purpose_zh": "按关键词、标题和知识关系查找资料",
                "configured": True,
                "enabled": True,
                "installed": True,
                "checked": bool(env.get("initialized")),
                "last_check_result": env_st,
                "available": env_st != "db_corrupt",
                "last_called": (last_calls.get("core") or {}).get("ts"),
                "last_call_ok": ((last_calls.get("core") or {}).get("status") == "ok") if last_calls.get("core") else None,
                "degraded": False,
                "degraded_reason": "",
            },
            "bge_m3": {
                "display_en": "Semantic Search (BGE-M3)",
                "display_zh": "语义检索",
                "purpose_en": "Match related ideas even when wording differs",
                "purpose_zh": "即使用词不同，也能找到意思相近的知识",
                "configured": sem_st != "disabled",
                "enabled": sem_st not in ("disabled", "not_installed"),
                "installed": sem_installed,
                "checked": sem_raw.get("runtime_ready") is not None,
                "last_check_result": sem_st,
                "available": sem_ready,
                "active_model": str(sem_raw.get("active_model") or "") if sem_raw.get("active_model") else "",
                "last_called": sem_lc.get("ts") if sem_lc else None,
                "last_call_ok": (sem_lc.get("status") == "ok") if sem_lc else None,
                "degraded": False,
                "degraded_reason": "",
            },
            "local_llm": {
                "display_en": "Local Smart Filter (Local LLM)",
                "display_zh": "本地智能筛选",
                "purpose_en": "Narrow large candidate sets to key evidence",
                "purpose_zh": "对候选资料进一步筛选，减少无关内容",
                "configured": bool(llm_cfg["configured"]),
                "enabled": bool(llm_cfg["enabled"]),
                "mode": str(llm_cfg["mode"]),
                "installed": None,
                "checked": bool(llm_hl.get("checked")),
                "last_check_result": str(llm_hl.get("last_result") or "unknown"),
                "available": llm_avail,
                "model": str(llm_cfg["model"] or ""),
                "endpoint_kind": "loopback" if llm_cfg["configured"] else "",
                "breaker_open": bool(llm_hl.get("breaker_open")),
                "consecutive_failures": int(llm_hl.get("consecutive_failures") or 0),
                "last_called": llm_lc.get("ts") if llm_lc else None,
                "last_call_ok": (llm_lc.get("status") == "ok") if llm_lc else None,
                "degraded": llm_degraded,
                "degraded_reason": str(llm_hl.get("last_error") or "") if llm_degraded else "",
            },
        },
        "tools": tool_entries,
        "tasks": tasks_sum,
        "calls": calls_data,
        "maintenance": {
            "app_version": __version__,
            "schema_version": __schema_version__,
            "db_state": env_st,
            "rules_status": rules_status,
            "relation_index": rel_index_info,
            "backup": backup_sum,
            "call_log_enabled": is_call_log_enabled(paths),
        },
        "issues": issues,
    }


def format_status_summary(status: dict[str, Any], *, lang: str = "zh-CN") -> str:
    """Compact (~100-200 token) plain-text/Markdown summary for chat windows (paths redacted!)."""
    v = status["vault"]
    k = status["knowledge"]
    m = status["models"]
    t = status["tasks"]
    maint = status["maintenance"]
    zh = str(lang).lower().startswith("zh")
    k_str_zh = (
        f"当前知识 {k['current_total']}（正式 {k['formal']} [含纠偏 {k['correction']}] / 候选 {k['candidate']}） · 主题 {k['topics']} · 待复核 {k['needs_review']}"
        if k.get("available")
        else f"知识统计不可用（{k.get('stats_error') or '未初始化'}）"
    )
    k_str_en = (
        f"Knowledge: {k['current_total']} current ({k['formal']} formal [incl. {k['correction']} corr.] / {k['candidate']} cand.) · {k['topics']} topics · {k['needs_review']} review"
        if k.get("available")
        else f"Knowledge stats unavailable ({k.get('stats_error') or 'uninitialized'})"
    )
    if zh:
        lines = [
            f"林迪助手 v{maint['app_version']} · 状态：{status['health']} · 知识库：{v['alias']} ({v['instance_short']}) · 模式：{v['access_mode']}",
            k_str_zh,
            f"检索：{m['effective_mode']}（BGE-M3: {m['bge_m3']['last_check_result']}；本地 LLM: {m['local_llm']['mode']}/{m['local_llm']['last_check_result']}）",
            f"任务：共 {t['count']}（进行中 {t['active_count']}，暂停 {t['paused_count']}，待验 {t['waiting_verify_count']}，完成 {t['completed_count']}） · 关系索引：{maint['relation_index']['mode']}/{maint['relation_index']['status']} · 备份：{maint['backup']['count']} 份",
        ]
        if status["issues"]:
            lines.append("提醒：" + "；".join(i["msg_zh"] for i in status["issues"][:3]))
        return "\n".join(lines)
    lines = [
        f"Lindy Assistant v{maint['app_version']} · health: {status['health']} · vault: {v['alias']} ({v['instance_short']}) · mode: {v['access_mode']}",
        k_str_en,
        f"Retrieval: {m['effective_mode']} (BGE-M3: {m['bge_m3']['last_check_result']}; local LLM: {m['local_llm']['mode']}/{m['local_llm']['last_check_result']})",
        f"Tasks: {t['count']} ({t['active_count']} active, {t['paused_count']} paused, {t['waiting_verify_count']} waiting, {t['completed_count']} done) · index: {maint['relation_index']['mode']}/{maint['relation_index']['status']} · backups: {maint['backup']['count']}",
    ]
    if status["issues"]:
        lines.append("Notes: " + "; ".join(i["msg_en"] for i in status["issues"][:3]))
    return "\n".join(lines)
