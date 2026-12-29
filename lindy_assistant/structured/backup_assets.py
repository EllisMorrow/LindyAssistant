"""Portable backup & conservative merge-restore for durable structured-research assets.

Includes ONLY non-rebuildable user assets:
- studies.json (named reusable study definitions)
- capture_ledger_*.json (idempotency & write-state ledger — prevents duplicate re-writes!)
- evidence_links_*.json (knowledge <-> study/event evidence associations)

Explicitly EXCLUDES:
- config.json (machine-local tool paths, allowed_graphs & permissions — never inherited!)
- research_cache.json / qkv_catalog_cache.json / scope_allowlist_*.txt / engine_index_*.sqlite3
"""
from __future__ import annotations

import hashlib
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..fsutil import atomic_write_json, file_lock

BACKUP_SCHEMA = 1


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _is_durable_asset(name: str) -> bool:
    if name == "studies.json":
        return True
    if name.startswith("capture_ledger_") and name.endswith(".json"):
        return True
    if name.startswith("evidence_links_") and name.endswith(".json"):
        return True
    return False


def export_structured_assets(ext_dir: Path, out_zip: Path) -> dict[str, Any]:
    """Export only durable non-rebuildable structured-research JSON assets with SHA-256 manifest."""
    if not ext_dir.is_dir():
        return {"ok": False, "error": "extension_dir_not_found"}
    entries: dict[str, bytes] = {}
    for fp in sorted(ext_dir.iterdir()):
        if fp.is_file() and _is_durable_asset(fp.name):
            entries[fp.name] = fp.read_bytes()
    manifest = {
        "schema": BACKUP_SCHEMA,
        "kind": "lindy_structured_assets",
        "created_at": _utc_now(),
        "excluded": ["config.json", "research_cache.json", "qkv_catalog_cache.json", "scope_allowlist_*.txt", "engine_index_*.sqlite3"],
        "files": {name: {"bytes": len(raw), "sha256": _sha256(raw)} for name, raw in entries.items()},
    }
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
        for name, raw in entries.items():
            zf.writestr(name, raw)
    return {
        "ok": True,
        "archive": str(out_zip.resolve()),
        "file_count": len(entries),
        "files": sorted(entries.keys()),
        "excluded_config_and_caches": True,
    }


def _merge_studies(existing: dict[str, Any], incoming: dict[str, Any]) -> tuple[dict[str, Any], int, int]:
    """Keep whichever study definition has the newer updated_at (never overwrites newer data)."""
    merged = dict(existing)
    added = skipped_older = 0
    for sid, item in incoming.items():
        if not isinstance(item, dict):
            continue
        cur = merged.get(sid)
        if cur is None:
            merged[sid] = item
            added += 1
        elif str(item.get("updated_at", "")) > str(cur.get("updated_at", "")):
            merged[sid] = item
            added += 1
        else:
            skipped_older += 1
    return merged, added, skipped_older


def _merge_ledger(existing: dict[str, Any], incoming: dict[str, Any]) -> tuple[dict[str, Any], int, int]:
    """Never downgrade an existing indexed/verified entry; add missing historical IDs to prevent re-writes."""
    rank = {"failed": 0, "conflict": 0, "prepared": 1, "validated": 2, "written": 3, "index_pending": 4, "verified": 5, "indexed": 6}
    merged = dict(existing)
    added = kept_existing = 0
    for eid, item in incoming.items():
        if not isinstance(item, dict):
            continue
        cur = merged.get(eid)
        if cur is None:
            merged[eid] = item
            added += 1
        elif rank.get(str(item.get("state", "")), 0) > rank.get(str(cur.get("state", "")), 0):
            merged[eid] = item
            added += 1
        else:
            kept_existing += 1
    return merged, added, kept_existing


def _merge_evidence(existing: dict[str, Any], incoming: dict[str, Any]) -> tuple[dict[str, Any], int, int]:
    """Merge per (knowledge_id, study_def), keeping newer verified_at."""
    merged: dict[str, list[dict[str, Any]]] = {
        k: list(v) for k, v in existing.items() if isinstance(v, list)
    }
    added = kept_newer = 0
    for kid, bucket in incoming.items():
        if not isinstance(bucket, list):
            continue
        cur_bucket = merged.setdefault(kid, [])
        by_key = {
            json.dumps(b.get("study_def", {}), ensure_ascii=False, sort_keys=True): (idx, b)
            for idx, b in enumerate(cur_bucket)
            if isinstance(b, dict)
        }
        for b in bucket:
            if not isinstance(b, dict):
                continue
            sk = json.dumps(b.get("study_def", {}), ensure_ascii=False, sort_keys=True)
            if sk not in by_key:
                cur_bucket.append(b)
                by_key[sk] = (len(cur_bucket) - 1, b)
                added += 1
            else:
                idx, cur_b = by_key[sk]
                if str(b.get("verified_at", "")) > str(cur_b.get("verified_at", "")):
                    cur_bucket[idx] = b
                    by_key[sk] = (idx, b)
                    added += 1
                else:
                    kept_newer += 1
    return merged, added, kept_newer


def restore_structured_assets(archive: Path, ext_dir: Path) -> dict[str, Any]:
    """Verify SHA-256 manifest and conservatively merge durable assets (never inherits config/permissions)."""
    if not archive.is_file():
        return {"ok": False, "error": "archive_not_found"}
    try:
        with zipfile.ZipFile(archive, "r") as zf:
            if zf.testzip() is not None:
                return {"ok": False, "error": "archive_corrupted"}
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            if manifest.get("kind") != "lindy_structured_assets":
                return {"ok": False, "error": "invalid_archive_kind"}
            files_meta = manifest.get("files") or {}
            # Verify ALL checksums before writing a single byte!
            payloads: dict[str, dict[str, Any]] = {}
            for name, meta in files_meta.items():
                if not _is_durable_asset(name):
                    continue  # Strictly ignores config.json or caches even if tampered
                raw = zf.read(name)
                if _sha256(raw) != meta.get("sha256"):
                    return {"ok": False, "error": f"checksum_mismatch:{name}"}
                obj = json.loads(raw.decode("utf-8"))
                if not isinstance(obj, dict):
                    return {"ok": False, "error": f"invalid_json_object:{name}"}
                payloads[name] = obj
    except (OSError, zipfile.BadZipFile, KeyError, json.JSONDecodeError) as exc:
        return {"ok": False, "error": f"archive_read_failed:{exc.__class__.__name__}"}

    ext_dir.mkdir(parents=True, exist_ok=True)
    stats: dict[str, dict[str, int]] = {}
    for name, inc in payloads.items():
        target = ext_dir / name
        with file_lock(target.with_suffix(".lock")):
            cur = json.loads(target.read_text(encoding="utf-8")) if target.is_file() else {}
            if not isinstance(cur, dict):
                cur = {}
            if name == "studies.json":
                merged, a, s = _merge_studies(cur, inc)
            elif name.startswith("capture_ledger_"):
                merged, a, s = _merge_ledger(cur, inc)
            else:
                merged, a, s = _merge_evidence(cur, inc)
            atomic_write_json(target, merged)
            stats[name] = {"merged_or_added": a, "kept_existing_or_newer": s}

    # Invalidate rebuildable research cache so stale stats cannot survive a restore!
    rcache = ext_dir / "research_cache.json"
    if rcache.is_file():
        rcache.unlink()

    return {
        "ok": True,
        "restored_files": stats,
        "permissions_inherited": False,
        "cache_recheck_required": True,
    }
