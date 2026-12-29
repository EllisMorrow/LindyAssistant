"""Sidecar structured-evidence links and independent freshness tracking.

CRITICAL invariant:
- Core `state.db` schema (`v11`) is NOT modified.
- Structured evidence freshness (`fresh` | `data_updated` | `vocab_changed` |
  `review_suggested`) is STRICTLY separated from knowledge validity (`active` /
  `candidate` / `stale` / `superseded`).
- New events, engine index rebuilds, or QuickKV dictionary renames NEVER mark
  core knowledge items as `stale`. Contradictions surface as `review_suggested`.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..fsutil import atomic_write_json, file_lock

EVIDENCE_FRESHNESS_STATES = (
    "fresh",
    "data_updated",
    "vocab_changed",
    "review_suggested",
    "missing_study",
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _evidence_file(ext_dir: Path, graph_id: str) -> Path:
    return ext_dir / f"evidence_links_{graph_id}.json"


def _load_links(ext_dir: Path, graph_id: str) -> dict[str, list[dict[str, Any]]]:
    fp = _evidence_file(ext_dir, graph_id)
    if not fp.exists():
        return {}
    try:
        raw = json.loads(fp.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_links(ext_dir: Path, graph_id: str, data: dict[str, list[dict[str, Any]]]) -> None:
    ext_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(_evidence_file(ext_dir, graph_id), data)


def attach_structured_evidence(
    *,
    ext_dir: Path,
    graph_id: str,
    knowledge_id: str,
    study_def: dict[str, Any],
    stats_summary: dict[str, Any] | None = None,
    event_refs: list[str] | None = None,
    counterexample_refs: list[str] | None = None,
    index_digest: str = "",
    qkv_catalog_digest: str = "",
    variables: list[str] | None = None,
    relation_status: str = "supporting",  # supporting | mixed | contradicting
) -> dict[str, Any]:
    """Attach a lightweight structured-evidence link to an existing knowledge ID."""
    if not knowledge_id.strip():
        return {"ok": False, "error": "knowledge_id_required"}
    if relation_status not in ("supporting", "mixed", "contradicting"):
        return {"ok": False, "error": f"invalid_relation_status:{relation_status}"}

    entry: dict[str, Any] = {
        "knowledge_id": knowledge_id.strip(),
        "graph_id": graph_id,
        "study_def": study_def,
        "variables": list(variables or []),
        "event_refs": list(event_refs or [])[:50],
        "counterexample_refs": list(counterexample_refs or [])[:20],
        "stats_summary": stats_summary or {},
        "index_digest": index_digest,
        "qkv_catalog_digest": qkv_catalog_digest,
        "relation_status": relation_status,
        "evidence_freshness": "review_suggested" if relation_status == "contradicting" else "fresh",
        "verified_at": _utc_now(),
    }
    ext_dir.mkdir(parents=True, exist_ok=True)
    fp = _evidence_file(ext_dir, graph_id)
    with file_lock(fp.with_suffix(".lock")):
        links = _load_links(ext_dir, graph_id)
        bucket = links.get(knowledge_id.strip(), [])
        # Replace existing identical study_def cleanly instead of duplicating
        study_key = json.dumps(study_def, ensure_ascii=False, sort_keys=True)
        bucket = [
            b for b in bucket
            if json.dumps(b.get("study_def", {}), ensure_ascii=False, sort_keys=True) != study_key
        ]
        bucket.append(entry)
        links[knowledge_id.strip()] = bucket
        _save_links(ext_dir, graph_id, links)

    return {"ok": True, "link": entry, "total_links_for_knowledge": len(bucket)}


def list_structured_evidence(
    ext_dir: Path,
    graph_id: str,
    knowledge_id: str = "",
) -> dict[str, Any]:
    links = _load_links(ext_dir, graph_id)
    if knowledge_id:
        items = links.get(knowledge_id.strip(), [])
        return {"ok": True, "graph_id": graph_id, "knowledge_id": knowledge_id.strip(), "links": items, "count": len(items)}
    all_items: list[dict[str, Any]] = []
    for bucket in links.values():
        all_items.extend(bucket)
    return {"ok": True, "graph_id": graph_id, "links": all_items, "count": len(all_items)}


def check_evidence_freshness(
    *,
    ext_dir: Path,
    graph_id: str,
    current_index_digest: str = "",
    current_qkv_digest: str = "",
) -> dict[str, Any]:
    """Compare linked evidence digests against current index/catalog WITHOUT touching knowledge status."""
    links = _load_links(ext_dir, graph_id)
    report: list[dict[str, Any]] = []
    counts = {s: 0 for s in EVIDENCE_FRESHNESS_STATES}
    for kid, bucket in links.items():
        for b in bucket:
            if b.get("relation_status") == "contradicting":
                state = "review_suggested"
            elif current_qkv_digest and b.get("qkv_catalog_digest") and b["qkv_catalog_digest"] != current_qkv_digest:
                state = "vocab_changed"
            elif current_index_digest and b.get("index_digest") and b["index_digest"] != current_index_digest:
                state = "data_updated"
            else:
                state = "fresh"
            counts[state] = counts.get(state, 0) + 1
            report.append({
                "knowledge_id": kid,
                "evidence_freshness": state,
                "relation_status": b.get("relation_status", "supporting"),
                "verified_at": b.get("verified_at", ""),
                "core_knowledge_marked_stale": False,
            })
    return {
        "ok": True,
        "graph_id": graph_id,
        "counts": counts,
        "items": report,
        "core_knowledge_mutated": False,
    }


def suggest_old_knowledge_links(
    conn: sqlite3.Connection,
    graph_id: str,
    ext_dir: Path,
    *,
    available_keys: list[str],
    limit: int = 20,
) -> dict[str, Any]:
    """Deterministically propose candidate links for existing knowledge (zero LLM calls)."""
    existing = _load_links(ext_dir, graph_id)
    keys_norm = [(k, k.casefold()) for k in available_keys if k.strip()]
    rows = conn.execute(
        """
        SELECT knowledge_id, topic, title, status, kind
        FROM knowledge_items
        WHERE graph_id = ? AND status IN ('active', 'candidate')
        ORDER BY updated_at DESC
        LIMIT 200
        """,
        (graph_id,),
    ).fetchall()
    suggestions: list[dict[str, Any]] = []
    for kid, topic, title, status, kind in rows:
        if str(kid) in existing:
            continue
        hay = f"{topic} {title}".casefold()
        matched_keys = [orig for orig, low in keys_norm if low and low in hay]
        if matched_keys:
            suggestions.append({
                "knowledge_id": str(kid),
                "topic": str(topic),
                "title": str(title),
                "status": str(status),
                "kind": str(kind),
                "matched_keys": matched_keys[:6],
                "link_confidence": "candidate",
            })
            if len(suggestions) >= limit:
                break
    return {
        "ok": True,
        "graph_id": graph_id,
        "count": len(suggestions),
        "suggestions": suggestions,
        "llm_called": False,
    }
