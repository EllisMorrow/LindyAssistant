"""Lightweight cross-Agent task checkpoints for seamless session/client handoff.

Stores compact JSON task state in <data_root>/checkpoints/<task_id>.json with:
- Cooperative file locking + atomic writes (no torn JSON or lost updates).
- Optimistic concurrency via integer `revision` (`expected_rev` check -> conflict error).
- Source staleness check against SQLite `catalog_state` (flags modified completed pages).
- Zero full chat transcripts or bulky note bodies stored.
"""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .fsutil import atomic_write_json, file_lock
from .paths import StoragePaths

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _checkpoints_dir(paths: StoragePaths) -> Path:
    return paths.data_root / "checkpoints"


def _validate_task_id(task_id: str) -> str:
    tid = task_id.strip()
    if not _SAFE_ID_RE.match(tid):
        raise ValueError(f"invalid_task_id:{task_id}")
    return tid


def _task_path(paths: StoragePaths, task_id: str) -> Path:
    return _checkpoints_dir(paths) / f"{_validate_task_id(task_id)}.json"


def _lock_path(paths: StoragePaths, task_id: str) -> Path:
    return _checkpoints_dir(paths) / f"{_validate_task_id(task_id)}.lock"


def save_checkpoint(
    paths: StoragePaths,
    task_id: str,
    *,
    graph_id: str,
    goal: str,
    topic: str = "",
    status: str = "in_progress",
    agent: str = "unknown",
    completed_pages: list[str] | None = None,
    pending_pages: list[str] | None = None,
    knowledge_ids: list[str] | None = None,
    open_questions: list[str] | None = None,
    constraints: list[str] | None = None,
    next_step: str = "",
    expected_rev: int | None = None,
    completed_fingerprints: dict[str, str] | None = None,
    study_stage: dict[str, str] | None = None,
    frontier_remaining: list[str] | None = None,
    pause_reason: str | None = None,
) -> tuple[bool, dict[str, object]]:
    """Create or update a task checkpoint safely with optimistic concurrency."""
    tid = _validate_task_id(task_id)
    tp = _task_path(paths, tid)
    lp = _lock_path(paths, tid)

    def _uniq(items: list[str] | None, existing_items: list[str] | None = None) -> list[str]:
        if items is None:
            return list(existing_items or [])
        return list(dict.fromkeys(str(x).strip() for x in items if str(x).strip()))

    with file_lock(lp):
        existing: dict[str, object] = {}
        if tp.is_file():
            try:
                loaded = json.loads(tp.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    existing = loaded
            except (OSError, json.JSONDecodeError):
                existing = {}

        current_rev = int(existing.get("revision", 0)) if existing else 0
        if current_rev > 0 and expected_rev is None:
            return False, {
                "status": "conflict",
                "error": "expected_rev_required_for_update",
                "task_id": tid,
                "current_rev": current_rev,
                "last_updated_by": existing.get("updated_by", "unknown"),
            }
        if expected_rev is not None and expected_rev != current_rev:
            return False, {
                "status": "conflict",
                "error": "checkpoint_revision_conflict",
                "task_id": tid,
                "expected_rev": expected_rev,
                "current_rev": current_rev,
                "last_updated_by": existing.get("updated_by", "unknown"),
            }

        now = _now_iso()
        merged_fps = dict(existing.get("completed_fingerprints") or {}) if isinstance(existing.get("completed_fingerprints"), dict) else {}
        if completed_fingerprints:
            merged_fps.update({str(k): str(v) for k, v in completed_fingerprints.items()})

        _ALLOWED_STAGES = {"discovered", "skimmed", "partial", "deep_read", "distilled", "verified", "stale", "paused", "unknown_history"}
        merged_stages = dict(existing.get("study_stage") or {}) if isinstance(existing.get("study_stage"), dict) else {}
        if study_stage is not None:
            for k, v in study_stage.items():
                ks, vs = str(k).strip(), str(v).strip().lower()
                if ks and vs in _ALLOWED_STAGES:
                    merged_stages[ks] = vs
        eff_completed = _uniq(completed_pages, existing.get("completed_pages"))  # type: ignore[arg-type]
        completed_set = set(eff_completed)
        raw_pending = _uniq(pending_pages, existing.get("pending_pages"))  # type: ignore[arg-type]
        # When caller reports newly completed pages without explicitly passing pending/frontier,
        # automatically drop those newly completed items so they don't stay stuck as pending.
        newly_done = set(_uniq(completed_pages)) if completed_pages else set()
        if pending_pages is None and newly_done:
            eff_pending = [p for p in raw_pending if p not in completed_set]
        else:
            eff_pending = raw_pending
        raw_frontier = _uniq(frontier_remaining, existing.get("frontier_remaining"))  # type: ignore[arg-type]
        if frontier_remaining is None and newly_done:
            eff_frontier = [p for p in raw_frontier if p not in completed_set][:60]
        else:
            eff_frontier = raw_frontier[:60]
        if pause_reason is not None:
            eff_pause = str(pause_reason).strip()[:80]
        elif str(status).strip().lower() == "completed":
            eff_pause = ""
        else:
            eff_pause = str(existing.get("pause_reason") or "")

        record: dict[str, object] = {
            "task_id": tid,
            "graph_id": graph_id or str(existing.get("graph_id", "")),
            "goal": goal or str(existing.get("goal", "")),
            "topic": topic if topic else str(existing.get("topic", "")),
            "status": status,
            "revision": current_rev + 1,
            "created_at": str(existing.get("created_at") or now),
            "created_by": str(existing.get("created_by") or (agent or "unknown")),
            "updated_at": now,
            "updated_by": agent or "unknown",
            "completed_pages": eff_completed,
            "pending_pages": eff_pending,
            "knowledge_ids": _uniq(knowledge_ids, existing.get("knowledge_ids")),  # type: ignore[arg-type]
            "open_questions": _uniq(open_questions, existing.get("open_questions")),  # type: ignore[arg-type]
            "constraints": _uniq(constraints, existing.get("constraints")),  # type: ignore[arg-type]
            "next_step": next_step if next_step else str(existing.get("next_step", "")),
            "completed_fingerprints": merged_fps,
        }
        if merged_stages:
            record["study_stage"] = merged_stages
        if eff_frontier:
            record["frontier_remaining"] = eff_frontier
        if eff_pause:
            record["pause_reason"] = eff_pause
        atomic_write_json(tp, record)
        return True, record


def _apply_checkpoint_visibility(
    data: dict[str, object],
    paths: StoragePaths,
    *,
    conn: sqlite3.Connection | None = None,
    effective_rules=None,
) -> dict[str, object]:
    """Single authoritative privacy & permission filter shared by `show_checkpoint` and `list_checkpoints`.

    - Persisted rules are ALWAYS the ceiling (caller-supplied `effective_rules` can only narrow).
    - Corrupt or unexpectedly missing persisted rules fail closed (hide ALL pages, IDs & free text).
    - When ANY referenced page loses read access OR ANY referenced `knowledge_id` becomes inaccessible,
      mixed-source free-text fields (`goal`, `topic`, `next_step`, `open_questions`, `constraints`)
      are hidden as neutral placeholders (never relying on fake page-name string replacement).
    - Underlying raw JSON checkpoint file on disk is NEVER mutated.
    """
    from .knowledge import check_knowledge_visibility
    from .scope import (
        can_catalog,
        can_read_body,
        classify_page,
        has_unexpected_missing_rules,
        load_persisted_rules_checked,
        merge_rules,
    )

    out = dict(data)
    gid = str(out.get("graph_id", ""))
    persisted_r, r_status = load_persisted_rules_checked(paths.data_root, gid) if gid else (None, "missing")
    missing_unexpected = (
        r_status == "missing"
        and conn is not None
        and bool(gid)
        and has_unexpected_missing_rules(conn, gid)
    )

    def _hide_free_text(target: dict[str, object]) -> None:
        target["goal"] = "[restricted_free_text]"
        target["topic"] = ""
        target["next_step"] = "[restricted_free_text]"
        target["open_questions"] = []
        target["constraints"] = []
        target["pause_reason"] = ""
        target["restricted_free_text"] = True

    if r_status == "rules_unreadable" or missing_unexpected:
        err_key = "rules_unreadable" if r_status == "rules_unreadable" else "rules_missing_unexpectedly"
        out["completed_pages"] = []
        out["pending_pages"] = []
        out["completed_fingerprints"] = {}
        out["knowledge_ids"] = []
        if "study_stage" in out:
            out["study_stage"] = {}
        if "frontier_remaining" in out:
            out["frontier_remaining"] = []
        _hide_free_text(out)
        out["rules_status"] = err_key
        out["warning"] = err_key
        out["redacted_count"] = 0
        out["stale_sources"] = []
        out["has_stale_sources"] = False
        return out

    if persisted_r is not None and effective_rules is not None:
        rules = merge_rules(persisted_r, effective_rules)
    else:
        rules = persisted_r if persisted_r is not None else effective_rules

    redacted_count = 0
    free_text_restricted = False
    if rules is not None:
        for field_name in ("completed_pages", "pending_pages"):
            orig_list = out.get(field_name) or []
            kept: list[str] = []
            for p in orig_list:
                p_str = str(p)
                st = classify_page(p_str, rules)
                if not can_read_body(st):
                    free_text_restricted = True
                if can_catalog(st):
                    kept.append(p_str)
                else:
                    redacted_count += 1
            out[field_name] = kept
        fps_orig = out.get("completed_fingerprints")
        if isinstance(fps_orig, dict):
            kept_fps: dict[str, str] = {}
            for k, v in fps_orig.items():
                ks = str(k)
                st = classify_page(ks, rules)
                if not can_read_body(st):
                    free_text_restricted = True
                if can_catalog(st):
                    kept_fps[ks] = str(v)
                else:
                    redacted_count += 1
            out["completed_fingerprints"] = kept_fps
        ss_orig = out.get("study_stage")
        if isinstance(ss_orig, dict):
            kept_ss: dict[str, str] = {}
            for k, v in ss_orig.items():
                ks = str(k)
                st = classify_page(ks, rules)
                if not can_read_body(st):
                    free_text_restricted = True
                if can_catalog(st):
                    kept_ss[ks] = str(v)
                else:
                    redacted_count += 1
            out["study_stage"] = kept_ss
        fr_orig = out.get("frontier_remaining")
        if isinstance(fr_orig, list):
            kept_fr: list[str] = []
            for p in fr_orig:
                ps = str(p)
                st = classify_page(ps, rules)
                if not can_read_body(st):
                    free_text_restricted = True
                if can_catalog(st):
                    kept_fr.append(ps)
                else:
                    redacted_count += 1
            out["frontier_remaining"] = kept_fr

    # Validate every referenced knowledge_id against live permissions & withdrawn/isolated state.
    raw_kids = out.get("knowledge_ids") or []
    if isinstance(raw_kids, list) and raw_kids:
        if conn is not None and gid:
            kept_kids: list[str] = []
            for raw_kid in raw_kids:
                kid_s = str(raw_kid).strip()
                if not kid_s:
                    continue
                ok_v, _r, _m = check_knowledge_visibility(
                    conn,
                    gid,
                    kid_s,
                    knowledge_dir=paths.knowledge_dir,
                    effective_rules=rules,
                    require_fresh_sources=False,
                    allow_superseded=True,
                    allow_stale_status=True,
                )
                if ok_v:
                    kept_kids.append(kid_s)
                else:
                    free_text_restricted = True
                    redacted_count += 1
            out["knowledge_ids"] = kept_kids
        else:
            # Cannot verify knowledge_ids without a DB connection (cannot check core_pages removal,
            # revocation, withdrawn, or isolated state). Fail closed without consulting any default DB or env.
            out["knowledge_ids"] = []
            out["knowledge_ids_unverified"] = True
            free_text_restricted = True

    if free_text_restricted:
        _hide_free_text(out)

    stale_sources: list[str] = []
    fps = out.get("completed_fingerprints")
    if conn is not None and gid and isinstance(fps, dict) and fps:
        for page, saved_fp in sorted(fps.items()):
            row = conn.execute(
                "SELECT fingerprint, primary_fingerprint, status, scope_state FROM catalog_state WHERE graph_id = ? AND page = ?",
                (gid, page),
            ).fetchone()
            if row is None or row[3] not in ("core", "progressive") or row[2] in ("stale", "read_failed"):
                stale_sources.append(page)
            elif saved_fp and saved_fp not in (row[0] or "", row[1] or ""):
                stale_sources.append(page)
    out["stale_sources"] = stale_sources
    if redacted_count:
        out["redacted_excluded_refs"] = redacted_count
    return out


def show_checkpoint(
    paths: StoragePaths,
    task_id: str,
    conn: sqlite3.Connection | None = None,
    effective_rules=None,
) -> dict[str, object] | None:
    tp = _task_path(paths, task_id)
    if not tp.is_file():
        return None
    try:
        data = json.loads(tp.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
    except (OSError, json.JSONDecodeError):
        return None
    return _apply_checkpoint_visibility(data, paths, conn=conn, effective_rules=effective_rules)


def list_checkpoints(
    paths: StoragePaths,
    graph_id: str | None = None,
    *,
    conn: sqlite3.Connection | None = None,
    effective_rules=None,
) -> list[dict[str, object]]:
    cdir = _checkpoints_dir(paths)
    if not cdir.is_dir():
        return []
    out: list[dict[str, object]] = []
    for f in sorted(cdir.glob("*.json")):
        try:
            raw_data = json.loads(f.read_text(encoding="utf-8"))
            if not isinstance(raw_data, dict):
                continue
        except (OSError, json.JSONDecodeError):
            continue
        if graph_id and raw_data.get("graph_id") != graph_id:
            continue
        data = _apply_checkpoint_visibility(raw_data, paths, conn=conn, effective_rules=effective_rules)
        entry: dict[str, object] = {
            "task_id": data.get("task_id"),
            "graph_id": data.get("graph_id"),
            "goal": data.get("goal"),
            "topic": data.get("topic"),
            "status": data.get("status"),
            "revision": data.get("revision"),
            "updated_at": data.get("updated_at"),
            "updated_by": data.get("updated_by"),
            "completed_count": len(data.get("completed_pages") or []),
            "pending_count": len(data.get("pending_pages") or []),
            "pause_reason": data.get("pause_reason") or "",
            "study_stage_count": len(data.get("study_stage") or {}) if isinstance(data.get("study_stage"), dict) else 0,
            "next_step": data.get("next_step"),
        }
        if data.get("restricted_free_text"):
            entry["restricted_free_text"] = True
        if data.get("rules_status"):
            entry["rules_status"] = data["rules_status"]
        out.append(entry)
    return out
