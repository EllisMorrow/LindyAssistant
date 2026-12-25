"""Minimal, stdlib-only learned image evidence tracking for Lindy Assistant.

Design invariants:
- Tracks ONLY authorized, note-referenced local image attachments explicitly used for knowledge.
- Stores strictly graph-relative POSIX paths (never private absolute paths).
- Uses SHA-256 streaming hashes (no Pillow, OCR, vision models, or background watchers).
- Rejects external URLs, non-image extensions, path escapes, symlinks, and Windows junctions.
- Deduplicates hashing per relative_path within a single verification pass.
"""
from __future__ import annotations

import hashlib
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote

from .locator import _is_reparse_or_symlink, _is_within_root
from .parser import extract_attachments

IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg", ".tif", ".tiff"})


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class ImageEvidence:
    source_page: str
    relative_path: str
    content_hash: str
    source_block_id: str = ""
    size_bytes: int = 0
    mtime_ns: int = 0
    verified_at: str = ""
    evidence_status: str = "active"


def _has_symlink_component(path: Path, root: Path) -> bool:
    """Reject symlinks/junctions on the target itself OR any intermediate directory inside root."""
    try:
        root_res = root.resolve()
        rel = path.relative_to(root_res)
    except ValueError:
        return True
    cur = root_res
    for part in rel.parts:
        cur = cur / part
        if _is_reparse_or_symlink(cur):
            return True
    return False


def resolve_safe_image_path(
    graph_dir: Path,
    source_page_path: Path | None,
    raw_target: str,
) -> tuple[Path | None, str | None, str | None]:
    """Resolve a Markdown image reference strictly inside graph_dir.

    Returns (abs_path, canonical_rel_posix, error_code).
    """
    target = (raw_target or "").strip()
    if not target or "\x00" in target:
        return None, None, "image_path_empty_or_invalid"
    lower = target.lower()
    if lower.startswith(("http://", "https://", "data:", "file://")):
        return None, None, "image_external_url_forbidden"

    decoded = unquote(target).replace("\\", "/")
    # Strip optional angle brackets or title suffix
    if decoded.startswith("<") and decoded.endswith(">"):
        decoded = decoded[1:-1].strip()
    # Reject absolute POSIX paths, UNC paths, and Windows drive letters
    if decoded.startswith("/") or (len(decoded) >= 2 and decoded[1] == ":" and decoded[0].isalpha()):
        return None, None, "image_absolute_path_forbidden"

    root = graph_dir.resolve()
    candidates: list[Path] = []
    if source_page_path is not None:
        page_res = source_page_path.resolve()
        # 1. Standard Markdown path relative to the actual note file location.
        candidates.append(page_res.parent / decoded)
        # 2. Logseq compatibility: nested pages/ or journals/ notes often write `../assets/...`
        #    relative to the section root (pages/ or journals/) rather than the nested subdir.
        for section in ("pages", "journals"):
            sec_root = root / section
            try:
                page_res.relative_to(sec_root)
            except ValueError:
                continue
            if page_res.parent != sec_root:
                candidates.append(sec_root / decoded)
            break
    # 3. Graph-root relative path (e.g. `assets/foo.png`).
    candidates.append(root / decoded)

    checked_non_image = False
    checked_unsafe = False
    resolved_matches: dict[str, tuple[Path, str]] = {}
    for cand in candidates:
        norm_cand = Path(os.path.normpath(str(cand)))
        try:
            # First check lexical containment (catches `..` escapes even before resolve)
            norm_cand.relative_to(root)
        except ValueError:
            checked_unsafe = True
            continue
        if not norm_cand.exists() and not norm_cand.is_symlink():
            continue
        if _has_symlink_component(norm_cand, root):
            checked_unsafe = True
            continue
        try:
            resolved = norm_cand.resolve()
        except OSError:
            continue
        if not _is_within_root(resolved, root):
            checked_unsafe = True
            continue
        if not resolved.is_file():
            continue
        if resolved.suffix.lower() not in IMAGE_EXTENSIONS:
            checked_non_image = True
            continue
        norm_key = os.path.normcase(str(resolved))
        if norm_key not in resolved_matches:
            rel_posix = resolved.relative_to(root).as_posix()
            resolved_matches[norm_key] = (resolved, rel_posix)

    if len(resolved_matches) > 1:
        return None, None, "image_path_ambiguous"
    if len(resolved_matches) == 1:
        resolved, rel_posix = next(iter(resolved_matches.values()))
        return resolved, rel_posix, None

    if checked_unsafe:
        return None, None, "image_path_unsafe_or_symlink"
    if checked_non_image:
        return None, None, "image_extension_not_allowed"
    return None, None, "image_not_found"


def verify_image_referenced_in_page(
    graph_dir: Path,
    source_page_path: Path,
    page_text: str,
    target_rel_posix: str,
) -> bool:
    """Confirm the authorized source page actually references this exact graph-relative image."""
    for att in extract_attachments(page_text):
        raw_t = att.get("target", "")
        _, att_rel, err = resolve_safe_image_path(graph_dir, source_page_path, raw_t)
        if err is None and att_rel == target_rel_posix:
            return True
    return False


def sha256_file(path: Path) -> tuple[int, int, str]:
    """Return (size_bytes, mtime_ns, full_sha256_hex) via streaming read."""
    st = path.stat()
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return st.st_size, st.st_mtime_ns, h.hexdigest()


def hash_authorized_image(
    graph_dir: Path,
    source_page_path: Path,
    page_text: str,
    raw_target: str,
) -> tuple[bool, dict[str, object]]:
    """Explicit opt-in helper for hashing one authorized, note-referenced local image."""
    abs_p, rel_posix, err = resolve_safe_image_path(graph_dir, source_page_path, raw_target)
    if err is not None or abs_p is None or rel_posix is None:
        return False, {"error": err or "image_invalid"}
    if not verify_image_referenced_in_page(graph_dir, source_page_path, page_text, rel_posix):
        return False, {"error": "image_not_referenced_in_page", "relative_path": rel_posix}
    try:
        size_b, mtime_ns, digest = sha256_file(abs_p)
    except OSError as exc:
        return False, {"error": f"image_read_failed:{type(exc).__name__}", "relative_path": rel_posix}
    return True, {
        "relative_path": rel_posix,
        "size_bytes": size_b,
        "mtime_ns": mtime_ns,
        "content_hash": digest,
        "verified_at": _now_iso(),
    }


def hash_matches(expected: str, actual_full_hex: str) -> bool:
    exp = (expected or "").strip().lower()
    if len(exp) < 16:
        return False
    return actual_full_hex.lower().startswith(exp)


def verify_tracked_images_for_graph(
    conn: sqlite3.Connection,
    graph_dir: Path,
    graph_id: str,
    rules,
    *,
    force_recheck: bool = False,
) -> dict[str, object]:
    """Verify ONLY tracked image_evidence rows for active/candidate/stale/correction items.

    - Normal mode (force_recheck=False): stat()-only fast path; hashes ONLY if size/mtime changed.
    - Force mode (force_recheck=True): hashes EVERY tracked image (catches same-size + same-mtime edits).
    - Deduplicates disk reads/hashes per relative_path in a single call.
    - Never reads unlearned images, excluded pages' images, or symlinks/escapes.
    - Never touches `isolated` or `superseded` knowledge items.
    """
    from .scope import can_read_body, classify_page

    rows = conn.execute(
        """
        SELECT ie.knowledge_id, ie.source_page, ie.relative_path,
               ie.size_bytes, ie.mtime_ns, ie.content_hash, ie.evidence_status,
               k.topic, k.kind, k.status
        FROM image_evidence ie
        JOIN knowledge_items k ON ie.knowledge_id = k.knowledge_id
        WHERE ie.graph_id = ? AND k.status NOT IN ('isolated', 'superseded', 'withdrawn')
        ORDER BY ie.relative_path, ie.knowledge_id
        """,
        (graph_id,),
    ).fetchall()

    if not rows:
        return {
            "tracked_files": 0,
            "hashed_files": 0,
            "unchanged_files": 0,
            "mtime_only_files": 0,
            "changed_files": 0,
            "missing_files": 0,
            "staled_knowledge_ids": set(),
            "restored_image_knowledge_ids": set(),
            "affected_topics": set(),
            "warnings": [],
        }

    root = graph_dir.resolve()
    now_ts = _now_iso()
    # Raw per-path disk caches (NEVER cache per-row verdict, so two items sharing a path
    # with different historical saved hashes are each checked against their own snapshot!).
    stat_cache: dict[str, tuple[str, Path | None, int, int]] = {}
    hash_cache: dict[str, tuple[int, int, str] | None] = {}
    unchanged_paths: set[str] = set()
    mtime_only_paths: set[str] = set()
    changed_paths: set[str] = set()
    missing_paths: set[str] = set()
    warnings: list[str] = []
    staled_kids: set[str] = set()
    restored_kids: set[str] = set()
    affected_topics: set[str] = set()

    for kid, sp, rel_p, saved_sz, saved_mt, saved_hash, saved_est, topic, kind, k_status in rows:
        if not can_read_body(classify_page(sp, rules)):
            continue
        if rel_p not in stat_cache:
            cand = Path(os.path.normpath(str(root / rel_p.replace("/", os.sep))))
            try:
                cand.relative_to(root)
                safe = (
                    cand.exists()
                    and not _has_symlink_component(cand, root)
                    and _is_within_root(cand.resolve(), root)
                    and cand.resolve().is_file()
                    and cand.resolve().suffix.lower() in IMAGE_EXTENSIONS
                )
            except ValueError:
                safe = False
            if not safe:
                stat_cache[rel_p] = ("missing", None, 0, 0)
            else:
                abs_p = cand.resolve()
                try:
                    st = abs_p.stat()
                    stat_cache[rel_p] = ("ok", abs_p, st.st_size, st.st_mtime_ns)
                except OSError:
                    stat_cache[rel_p] = ("missing", None, 0, 0)

        disk_state, abs_p, cur_sz, cur_mt = stat_cache[rel_p]
        if disk_state == "missing" or abs_p is None:
            missing_paths.add(rel_p)
            if saved_est != "missing":
                conn.execute(
                    "UPDATE image_evidence SET evidence_status = 'missing', verified_at = ? WHERE knowledge_id = ? AND graph_id = ? AND relative_path = ?",
                    (now_ts, kid, graph_id, rel_p),
                )
                affected_topics.add(topic)
            warnings.append(f"image_missing:{rel_p}")
            if kind != "manual_correction" and k_status in ("active", "candidate"):
                conn.execute(
                    "UPDATE knowledge_items SET status = 'stale' WHERE knowledge_id = ? AND status IN ('active', 'candidate')",
                    (kid,),
                )
                staled_kids.add(kid)
                affected_topics.add(topic)
            continue

        need_hash = (
            force_recheck
            or (cur_sz != saved_sz)
            or (cur_mt != saved_mt)
            or (saved_est != "active")
            or (rel_p in hash_cache)
        )
        if not need_hash:
            unchanged_paths.add(rel_p)
            continue

        if rel_p not in hash_cache:
            try:
                hash_cache[rel_p] = sha256_file(abs_p)
            except OSError:
                hash_cache[rel_p] = None
        hres = hash_cache[rel_p]
        if hres is None:
            missing_paths.add(rel_p)
            if saved_est != "missing":
                conn.execute(
                    "UPDATE image_evidence SET evidence_status = 'missing', verified_at = ? WHERE knowledge_id = ? AND graph_id = ? AND relative_path = ?",
                    (now_ts, kid, graph_id, rel_p),
                )
                affected_topics.add(topic)
            warnings.append(f"image_missing:{rel_p}")
            if kind != "manual_correction" and k_status in ("active", "candidate"):
                conn.execute(
                    "UPDATE knowledge_items SET status = 'stale' WHERE knowledge_id = ? AND status IN ('active', 'candidate')",
                    (kid,),
                )
                staled_kids.add(kid)
                affected_topics.add(topic)
            continue

        h_sz, h_mt, cur_hash = hres
        if cur_hash == saved_hash:
            if h_mt != saved_mt or h_sz != saved_sz:
                mtime_only_paths.add(rel_p)
            else:
                unchanged_paths.add(rel_p)
            # Content identical! Update mtime/size silently — NO stale, NO revision bump!
            conn.execute(
                "UPDATE image_evidence SET size_bytes = ?, mtime_ns = ?, evidence_status = 'active', verified_at = ? WHERE knowledge_id = ? AND graph_id = ? AND relative_path = ?",
                (h_sz, h_mt, now_ts, kid, graph_id, rel_p),
            )
            if saved_est != "active":
                affected_topics.add(topic)
                if k_status == "stale":
                    restored_kids.add(kid)
        else:
            changed_paths.add(rel_p)
            conn.execute(
                "UPDATE image_evidence SET evidence_status = 'changed', verified_at = ? WHERE knowledge_id = ? AND graph_id = ? AND relative_path = ?",
                (now_ts, kid, graph_id, rel_p),
            )
            warnings.append(f"image_changed:{rel_p}")
            if kind != "manual_correction" and k_status in ("active", "candidate"):
                conn.execute(
                    "UPDATE knowledge_items SET status = 'stale' WHERE knowledge_id = ? AND status IN ('active', 'candidate')",
                    (kid,),
                )
                staled_kids.add(kid)
            affected_topics.add(topic)

    return {
        "tracked_files": len(stat_cache),
        "hashed_files": sum(1 for v in hash_cache.values() if v is not None),
        "unchanged_files": len(unchanged_paths),
        "mtime_only_files": len(mtime_only_paths),
        "changed_files": len(changed_paths),
        "missing_files": len(missing_paths),
        "staled_knowledge_ids": staled_kids,
        "restored_image_knowledge_ids": restored_kids,
        "affected_topics": affected_topics,
        "warnings": list(dict.fromkeys(warnings)),
    }


def list_item_image_evidence(conn: sqlite3.Connection, knowledge_id: str) -> list[dict[str, object]]:
    """Return tracked image evidence metadata for one knowledge item (safe if table empty)."""
    try:
        rows = conn.execute(
            """
            SELECT source_page, source_block_id, relative_path, size_bytes, mtime_ns,
                   content_hash, verified_at, evidence_status
            FROM image_evidence
            WHERE knowledge_id = ?
            ORDER BY relative_path
            """,
            (knowledge_id,),
        ).fetchall()
    except sqlite3.Error:
        return []
    return [
        {
            "source_page": r[0],
            "source_block_id": r[1],
            "relative_path": r[2],
            "size_bytes": r[3],
            "mtime_ns": r[4],
            "content_hash": r[5],
            "verified_at": r[6],
            "evidence_status": r[7],
        }
        for r in rows
    ]
