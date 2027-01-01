"""Portable, WAL-safe backup, integrity verification, and safe restore (stdlib only).

Includes ONLY durable knowledge assets:
- state.db (taken via sqlite3.Connection.backup() — WAL-safe online snapshot)
- instance.json
- graphs.json (local paths will be re-bound on a new machine via graph-relocate)
- rules/*.json (persistent authorization/exclusion rules)
- checkpoints/*.json (cross-Agent task progress)

Explicitly EXCLUDES by default:
- config.json (machine-local tool paths and potential credentials)
- USER_TOOLS.md (only included when explicitly opted in via --include-user-tools, with secret scan)
- caches, logs, temp files, derived Markdown (rebuilt from SQLite on demand)
- original user note vaults and attachments
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from . import __schema_version__, __version__
from .fsutil import file_lock
from .paths import REPO_ROOT, StoragePaths, ensure_instance_id, is_inside_repo

BACKUP_FORMAT_VERSION = 1
_PRIVACY_WARNING = (
    "This archive contains personal knowledge, manual corrections, and authorization rules. "
    "Store it privately and NEVER commit it to any Git repository."
)
_PREF_QUERY_ALIASES_ENTRY = "preferences/query_aliases.json"
_PREF_USER_TOOLS_ENTRY = "preferences/USER_TOOLS.md"
_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private_key_block", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("openai_like_key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    (
        "credential_assignment",
        re.compile(
            r"(?i)\b(?:api[_-]?key|access[_-]?token|auth[_-]?token|secret|password|passwd)\b"
            r"\s*[:=]\s*['\"]?(?!<|\$\{|example|placeholder|none|null|xxx)[A-Za-z0-9_./+\-]{8,}"
        ),
    ),
)


def _scan_text_for_secrets(text: str) -> list[dict[str, object]]:
    """Detect obvious credential patterns without ever echoing matched secret values."""
    findings: list[dict[str, object]] = []
    for line_no, line in enumerate(text.splitlines(), 1):
        for label, pat in _SECRET_PATTERNS:
            if pat.search(line):
                findings.append({"line": line_no, "pattern": label})
                break
    return findings


def _sanitize_query_aliases(qa: object) -> dict[str, object] | None:
    """Validate & sanitize legacy flat or scoped query_aliases dicts (never copies extra keys)."""
    if not isinstance(qa, dict):
        raise ValueError("query_aliases_must_be_object")
    cleaned: dict[str, object] = {}
    for k, v in qa.items():
        key = str(k).strip()
        if not key:
            continue
        if isinstance(v, list):
            vals = [str(item).strip() for item in v if isinstance(item, str) and str(item).strip()]
            if vals:
                cleaned[key] = vals
        elif isinstance(v, dict):
            entry: dict[str, object] = {}
            g_raw = v.get("global")
            if isinstance(g_raw, list):
                g_vals = [str(item).strip() for item in g_raw if isinstance(item, str) and str(item).strip()]
                if g_vals:
                    entry["global"] = g_vals
            t_raw = v.get("topics")
            if isinstance(t_raw, dict):
                t_clean: dict[str, list[str]] = {}
                for tk, tv in t_raw.items():
                    tkey = str(tk).strip()
                    if tkey and isinstance(tv, list):
                        t_vals = [str(item).strip() for item in tv if isinstance(item, str) and str(item).strip()]
                        if t_vals:
                            t_clean[tkey] = t_vals
                if t_clean:
                    entry["topics"] = t_clean
            if entry:
                cleaned[key] = entry
    return cleaned or None


def _extract_safe_query_aliases(config_file: Path) -> dict[str, object] | None:
    """Extract ONLY query_aliases from config.json (supports legacy flat list and scoped dicts).

    Never reads/exports tool paths, credentials, or any other config keys.
    """
    if not config_file.is_file():
        return None
    try:
        raw = json.loads(config_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"config_json_unreadable_for_aliases:{type(exc).__name__}") from exc
    if not isinstance(raw, dict):
        return None
    qa = raw.get("query_aliases")
    if qa is None:
        return None
    return _sanitize_query_aliases(qa)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def export_backup(
    paths: StoragePaths,
    out_zip: Path,
    repo_root: Path = REPO_ROOT,
    *,
    include_query_aliases: bool = False,
    include_user_tools: bool = False,
) -> dict[str, object]:
    """Create a verified, WAL-safe portable archive of durable knowledge assets.

    Optional preferences (opt-in only; never packs the full config.json):
    - include_query_aliases: exports only sanitized `query_aliases` to preferences/query_aliases.json
    - include_user_tools: exports USER_TOOLS.md only after secret-pattern scanning
    """
    out_resolved = out_zip.resolve()
    if is_inside_repo(out_resolved, repo_root):
        raise ValueError(f"Refusing to write private backup inside repository: {out_resolved}")

    out_resolved.parent.mkdir(parents=True, exist_ok=True)
    instance_id = ensure_instance_id(paths)

    entries: dict[str, bytes] = {}
    included_preferences: list[str] = []
    skipped_preferences: list[str] = []

    if include_query_aliases:
        qa = _extract_safe_query_aliases(paths.config_file)
        if qa is not None:
            qa_text = json.dumps(qa, ensure_ascii=False, indent=2)
            hits = _scan_text_for_secrets(qa_text)
            if hits:
                raise ValueError(f"query_aliases_contains_secret_like_content:lines={[h['line'] for h in hits]}")
            entries[_PREF_QUERY_ALIASES_ENTRY] = qa_text.encode("utf-8")
            included_preferences.append("query_aliases")
        else:
            skipped_preferences.append("query_aliases:not_present")

    if include_user_tools:
        ut_path = paths.data_root / "USER_TOOLS.md"
        if ut_path.is_file():
            ut_text = ut_path.read_text(encoding="utf-8")
            hits = _scan_text_for_secrets(ut_text)
            if hits:
                summary = ",".join(f"L{h['line']}:{h['pattern']}" for h in hits)
                raise ValueError(f"user_tools_refused_secret_detected:{summary}")
            entries[_PREF_USER_TOOLS_ENTRY] = ut_text.encode("utf-8")
            included_preferences.append("user_tools_md")
        else:
            skipped_preferences.append("user_tools_md:not_present")

    with tempfile.TemporaryDirectory(prefix="lindy_bkp_") as tmp:
        tmp_dir = Path(tmp)

        def _read_durable_jsons() -> dict[str, bytes]:
            snap: dict[str, bytes] = {}
            for name in ("instance.json", "graphs.json"):
                fp = paths.data_root / name
                if fp.is_file():
                    snap[name] = fp.read_bytes()
            for subdir in ("rules", "checkpoints", "concept_links"):
                sdir = paths.data_root / subdir
                if sdir.is_dir():
                    for f in sorted(sdir.glob("*.json")):
                        snap[f"{subdir}/{f.name}"] = f.read_bytes()
            return snap

        # Cross-file consistency retry: verify durable JSON files did not mutate while snapshotting state.db.
        consistent = False
        db_schema_ver: int | None = None
        for _attempt in range(3):
            pre_json = _read_durable_jsons()
            db_bytes: bytes | None = None
            cur_db_ver: int | None = None
            if paths.state_db.is_file():
                snap_path = tmp_dir / "state.db"
                if snap_path.exists():
                    snap_path.unlink()
                src = sqlite3.connect(paths.state_db, timeout=10.0)
                try:
                    dst = sqlite3.connect(snap_path)
                    try:
                        src.backup(dst)
                        vr = dst.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
                        if vr is not None:
                            cur_db_ver = int(vr[0])
                    except sqlite3.Error:
                        cur_db_ver = None
                    finally:
                        dst.close()
                finally:
                    src.close()
                db_bytes = snap_path.read_bytes()
            post_json = _read_durable_jsons()
            if pre_json == post_json:
                if db_bytes is not None:
                    entries["state.db"] = db_bytes
                entries.update(post_json)
                db_schema_ver = cur_db_ver
                consistent = True
                break
        if not consistent:
            raise RuntimeError("backup_concurrent_modification_retry")

    rules_digests = {
        rel: _sha256_bytes(blob)
        for rel, blob in sorted(entries.items())
        if rel.startswith("rules/") and rel.endswith(".json")
    }

    excluded_items = ["config.json", "cache", "logs", "derived_markdown", "original_notes"]
    if "user_tools_md" not in included_preferences:
        excluded_items.append("USER_TOOLS.md")

    manifest: dict[str, object] = {
        "format_version": BACKUP_FORMAT_VERSION,
        "app_version": __version__,
        "schema_version": __schema_version__,
        "db_schema_version": db_schema_ver if db_schema_ver is not None else __schema_version__,
        "instance_id": instance_id,
        "created_at": _now_iso(),
        "privacy_warning": _PRIVACY_WARNING,
        "excluded": excluded_items,
        "rules_digests": rules_digests,
        "files": {
            rel: {"sha256": _sha256_bytes(blob), "size_bytes": len(blob)}
            for rel, blob in sorted(entries.items())
        },
    }
    if included_preferences:
        manifest["included_preferences"] = included_preferences

    # Atomic archive creation
    fd, tmp_zip_name = tempfile.mkstemp(prefix=".lindy_backup_", suffix=".zip.tmp", dir=str(out_resolved.parent))
    tmp_zip = Path(tmp_zip_name)
    try:
        with zipfile.ZipFile(tmp_zip, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            for rel, blob in sorted(entries.items()):
                zf.writestr(rel, blob)
            zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
        import os

        os.close(fd)
        os.replace(str(tmp_zip), str(out_resolved))
    finally:
        if tmp_zip.exists():
            try:
                tmp_zip.unlink()
            except OSError:
                pass

    result: dict[str, object] = {
        "ok": True,
        "archive": str(out_resolved),
        "format_version": BACKUP_FORMAT_VERSION,
        "schema_version": __schema_version__,
        "instance_id": instance_id,
        "file_count": len(entries),
        "included_preferences": included_preferences,
        "privacy_warning": _PRIVACY_WARNING,
    }
    if skipped_preferences:
        result["skipped_preferences"] = skipped_preferences
    return result


def verify_backup(archive_path: Path) -> tuple[bool, dict[str, object]]:
    """Verify backup integrity, checksums, and schema compatibility without extracting to formal data."""
    if not archive_path.is_file():
        return False, {"status": "archive_not_found", "error": str(archive_path)}
    try:
        with zipfile.ZipFile(archive_path, mode="r") as zf:
            names = set(zf.namelist())
            if "manifest.json" not in names:
                return False, {"status": "invalid_archive", "error": "missing_manifest"}
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            if not isinstance(manifest, dict):
                return False, {"status": "invalid_archive", "error": "invalid_manifest"}
            fmt = int(manifest.get("format_version", 0))
            if fmt != BACKUP_FORMAT_VERSION:
                return False, {"status": "unsupported_format_version", "format_version": fmt}
            sver = int(manifest.get("schema_version", 0))
            if sver > __schema_version__:
                return False, {
                    "status": "incompatible_future_schema",
                    "archive_schema": sver,
                    "current_schema": __schema_version__,
                }

            files = manifest.get("files") or {}
            if not isinstance(files, dict):
                return False, {"status": "invalid_archive", "error": "invalid_files_manifest"}

            missing: list[str] = []
            corrupted: list[str] = []
            unsafe: list[str] = []
            for rel, meta in files.items():
                if rel.startswith("/") or ".." in Path(rel).parts or "\\" in rel:
                    unsafe.append(rel)
                    continue
                if rel not in names:
                    missing.append(rel)
                    continue
                blob = zf.read(rel)
                if _sha256_bytes(blob) != meta.get("sha256"):
                    corrupted.append(rel)

            if unsafe or missing or corrupted:
                return False, {
                    "status": "integrity_failed",
                    "unsafe_paths": unsafe,
                    "missing_files": missing,
                    "corrupted_files": corrupted,
                }

            # Verify SQLite file readability when present
            if "state.db" in files:
                with tempfile.TemporaryDirectory(prefix="lindy_ver_") as tmp:
                    db_p = Path(tmp) / "state.db"
                    db_p.write_bytes(zf.read("state.db"))
                    conn = sqlite3.connect(db_p)
                    try:
                        res = conn.execute("PRAGMA integrity_check").fetchone()
                        if not res or res[0] != "ok":
                            return False, {"status": "sqlite_corrupt", "detail": str(res)}
                    finally:
                        conn.close()

            return True, {
                "status": "verified",
                "format_version": fmt,
                "schema_version": sver,
                "app_version": manifest.get("app_version"),
                "instance_id": manifest.get("instance_id"),
                "file_count": len(files),
                "included_preferences": list(manifest.get("included_preferences") or []),
                "created_at": manifest.get("created_at"),
                "privacy_warning": manifest.get("privacy_warning", _PRIVACY_WARNING),
            }
    except (zipfile.BadZipFile, OSError, ValueError, sqlite3.DatabaseError) as exc:
        return False, {"status": "invalid_archive", "error": type(exc).__name__}


def restore_backup(
    archive_path: Path,
    target_data_root: Path,
    *,
    force: bool = False,
    repo_root: Path = REPO_ROOT,
) -> tuple[bool, dict[str, object]]:
    """Safely restore a verified backup into a clean, empty target_data_root.

    By design (P3.1.1), refuses to overwrite any non-empty target directory to prevent
    partial writes, stale leftover files, or incomplete WAL rollbacks. Restore into a
    new empty directory, verify with status/recall/doctor, then switch.
    """
    target = target_data_root.resolve()
    if is_inside_repo(target, repo_root):
        return False, {"status": "refused_inside_repo", "error": str(target)}

    warnings: list[str] = []
    if force:
        warnings.append("deprecated_force_flag_ignored:backup-restore only restores into an empty directory")

    ok, info = verify_backup(archive_path)
    if not ok:
        if warnings:
            info = {**info, "warnings": warnings}
        return False, info

    if target.exists():
        existing_entries = list(target.iterdir())
        if existing_entries:
            out_err: dict[str, object] = {
                "status": "target_not_empty",
                "target": str(target),
                "error": "restore_requires_empty_directory_switch_after_verify",
                "hint": "Choose a new empty directory, verify the restored data, then switch.",
            }
            if warnings:
                out_err["warnings"] = warnings
                out_err["deprecated_flag_ignored"] = (
                    "--force is deprecated and ignored; non-empty directory overwrite is permanently disabled."
                )
            return False, out_err

    target.mkdir(parents=True, exist_ok=True)
    lock_p = target / ".restore.lock"
    rebuild_errors: list[str] = []
    rebuilt_topics = 0
    unverified_graphs: list[str] = []
    restored_preferences: list[str] = []

    with file_lock(lock_p):
        # Extract into staging dir first, then commit into empty target
        with tempfile.TemporaryDirectory(prefix="lindy_rst_") as tmp:
            stage = Path(tmp) / "stage"
            stage.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(archive_path, mode="r") as zf:
                manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
                files = manifest.get("files") or {}
                for rel in files:
                    dest = stage / rel
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(zf.read(rel))

            for rel in files:
                if rel in (_PREF_QUERY_ALIASES_ENTRY, _PREF_USER_TOOLS_ENTRY):
                    continue
                src_f = stage / rel
                dst_f = target / rel
                dst_f.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src_f), str(dst_f))

            # Optional preferences: apply query_aliases safely; stage USER_TOOLS.md for manual review
            qa_stage = stage / _PREF_QUERY_ALIASES_ENTRY
            if qa_stage.is_file():
                try:
                    from .fsutil import atomic_write_json

                    qa_data = json.loads(qa_stage.read_text(encoding="utf-8"))
                    safe_qa = _sanitize_query_aliases(qa_data) if isinstance(qa_data, dict) else None
                    if safe_qa:
                        atomic_write_json(target / "config.json", {"schema_version": 1, "query_aliases": safe_qa})
                        restored_preferences.append("query_aliases")
                except (OSError, json.JSONDecodeError) as exc:
                    rebuild_errors.append(f"query_aliases_restore_error:{type(exc).__name__}")

            ut_stage = stage / _PREF_USER_TOOLS_ENTRY
            if ut_stage.is_file():
                # Never auto-activate as USER_TOOLS.md or treat notes as execution authorization
                imported_ut = target / "USER_TOOLS.imported.md"
                shutil.move(str(ut_stage), str(imported_ut))
                restored_preferences.append("user_tools_imported_pending_review")

        for subdir in ("knowledge", "corrections", "backups"):
            (target / subdir).mkdir(parents=True, exist_ok=True)

        # P3.1.2 Option A: mark EVERY restored graph as unverified in persisted graphs.json!
        # Even if the original path still exists, it might now hold a completely different graph.
        gfile = target / "graphs.json"
        if gfile.is_file():
            try:
                from .fsutil import atomic_write_json

                gdata = json.loads(gfile.read_text(encoding="utf-8"))
                if isinstance(gdata, dict) and isinstance(gdata.get("graphs"), list):
                    for g in gdata["graphs"]:
                        if isinstance(g, dict):
                            g["binding_verified"] = False
                            unverified_graphs.append(str(g.get("name") or g.get("graph_id")))
                    atomic_write_json(gfile, gdata)
            except (OSError, json.JSONDecodeError) as exc:
                rebuild_errors.append(f"graphs_read_error:{type(exc).__name__}")

        # Rebuild derived L2 Markdown views strictly honoring restored persisted rules & schema checks
        restored_db = target / "state.db"
        if restored_db.is_file():
            from .knowledge import render_l2_markdown
            from .scope import has_unexpected_missing_rules, load_persisted_rules_checked

            conn = sqlite3.connect(restored_db, timeout=5.0)
            try:
                ver_row = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
                if ver_row is not None and int(ver_row[0]) > __schema_version__:
                    rebuild_errors.append(f"incompatible_future_schema:{ver_row[0]}")
                else:
                    pairs = conn.execute("SELECT DISTINCT graph_id, topic FROM knowledge_items").fetchall()
                    rules_cache: dict[str, tuple[object, str]] = {}
                    for gid, topic in pairs:
                        if gid not in rules_cache:
                            rules_cache[gid] = load_persisted_rules_checked(target, gid)
                        eff_rules, r_status = rules_cache[gid]
                        if r_status == "rules_unreadable":
                            rebuild_errors.append(f"rules_unreadable:{gid}:{topic}")
                            continue
                        if r_status == "missing" and has_unexpected_missing_rules(conn, gid):
                            rebuild_errors.append(f"rules_missing_unexpectedly:{gid}:{topic}")
                            continue
                        try:
                            render_l2_markdown(conn, target / "knowledge", gid, topic, effective_rules=eff_rules)  # type: ignore[arg-type]
                            rebuilt_topics += 1
                        except Exception as exc:
                            rebuild_errors.append(f"rebuild_failed:{gid}:{topic}:{type(exc).__name__}")
            except (sqlite3.Error, ValueError) as exc:
                rebuild_errors.append(f"sqlite_rebuild_error:{type(exc).__name__}")
            finally:
                conn.close()

    if rebuild_errors:
        return False, {
            "status": "restore_partial_rebuild_failed",
            "target_data_root": str(target),
            "rebuilt_topics": rebuilt_topics,
            "errors": rebuild_errors,
        }

    next_steps = [
        "Run graph-list to inspect restored graphs.",
        "If graph paths changed on the new machine, run graph-relocate --name <NAME> --path <NEW_DIR>.",
        "Reconfigure local tool paths with tool-set if needed.",
    ]
    if "user_tools_imported_pending_review" in restored_preferences:
        next_steps.append(
            "Review USER_TOOLS.imported.md manually (paths & authorization) before renaming it to USER_TOOLS.md; "
            "no tools were auto-enabled."
        )

    out_ok: dict[str, object] = {
        "status": "restored",
        "target_data_root": str(target),
        "instance_id": info.get("instance_id"),
        "schema_version": info.get("schema_version"),
        "file_count": info.get("file_count"),
        "rebuilt_topics": rebuilt_topics,
        "unverified_graphs": unverified_graphs,
        "restored_preferences": restored_preferences,
        "next_steps": next_steps,
    }
    if warnings:
        out_ok["warnings"] = warnings
        out_ok["deprecated_flag_ignored"] = (
            "--force is deprecated and ignored; backup-restore only restores into an empty directory."
        )
    return True, out_ok
