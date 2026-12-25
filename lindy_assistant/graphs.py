"""Local multi-graph registry with path-independent identity recovery.

Stored strictly outside the repository in <data_root>/graphs.json so
--trial and formal environments remain completely isolated.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from .fsutil import atomic_write_json, file_lock
from .locator import build_page_index
from .parser import validate_graph_dir
from .paths import StoragePaths
from .store import compute_graph_id


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


SIGNATURE_VERSION = 2
SIGNATURE_SAMPLE_LIMIT = 128


def _compute_signature_from_keys(all_keys: list[str], sample_limit: int = SIGNATURE_SAMPLE_LIMIT) -> dict[str, object]:
    """Compute a privacy-safe, shift-invariant structural signature (Bottom-k MinHash).

    Uses SHA-256 hashes of logical page keys only (zero plaintext note titles).
    Unlike stride sampling on sorted keys, Bottom-k sampling stays stable when
    pages are added, removed, or reordered anywhere in large (10k+) graphs.
    """
    sorted_keys = sorted(all_keys)
    hashed_12 = sorted(hashlib.sha256(k.encode("utf-8")).hexdigest()[:12] for k in sorted_keys)
    sampled = hashed_12[:sample_limit]
    digest = hashlib.sha256("\n".join(sorted_keys).encode("utf-8")).hexdigest()[:16]
    return {
        "sig_version": SIGNATURE_VERSION,
        "sample_algo": "bottom_k_sha256_v2",
        "page_count": len(sorted_keys),
        "catalog_digest": digest,
        "sample_hashes": sampled,
    }


def compute_graph_signature(graph_dir: Path, sample_limit: int = SIGNATURE_SAMPLE_LIMIT) -> dict[str, object]:
    """Compute a privacy-safe structural signature without writing inside the graph directory."""
    idx = build_page_index(graph_dir)
    return _compute_signature_from_keys(list(idx.pages.keys()), sample_limit=sample_limit)


def _signature_overlap_detail(
    sig_a: dict[str, object],
    sig_b: dict[str, object],
    new_keys: list[str] | None = None,
) -> tuple[float, str]:
    """Compare two graph signatures safely, with legacy v1 stride-signature compatibility.

    Returns (overlap_score, mode_label).
    - Exact catalog_digest match -> (1.0, 'digest_exact').
    - v2 vs v2 -> Jaccard overlap over Bottom-k hash sets ('v2_bottom_k_jaccard').
    - Legacy v1 (no sig_version) with full candidate keys -> containment ratio against
      all candidate page hashes weighted by page_count similarity
      ('v1_legacy_containment_count_ratio'), avoiding stride-shift collapse while still
      rejecting subset and superset impostors.
    """
    if not sig_a or not sig_b:
        return 0.0, "empty"
    if sig_a.get("catalog_digest") and sig_a.get("catalog_digest") == sig_b.get("catalog_digest"):
        return 1.0, "digest_exact"

    ha = list(sig_a.get("sample_hashes") or [])  # type: ignore[arg-type]
    hb = list(sig_b.get("sample_hashes") or [])  # type: ignore[arg-type]
    if not ha or not hb:
        return 0.0, "empty_samples"

    ver_a = int(sig_a.get("sig_version") or 1)  # type: ignore[arg-type]
    if ver_a < 2 and new_keys is not None:
        sample_len = len(ha[0])
        if sample_len < 8:
            return 0.0, "legacy_sample_too_short"
        new_hashes = {hashlib.sha256(k.encode("utf-8")).hexdigest()[:sample_len] for k in new_keys}
        old_set = set(ha)
        matched_ratio = len(old_set & new_hashes) / len(old_set)
        old_count = int(sig_a.get("page_count") or 0)  # type: ignore[arg-type]
        new_count = len(new_keys)
        if old_count <= 0 or new_count <= 0:
            return 0.0, "v1_legacy_missing_count"
        count_ratio = min(old_count, new_count) / max(old_count, new_count)
        return matched_ratio * count_ratio, "v1_legacy_containment_count_ratio"

    set_a = set(ha)
    set_b = set(hb)
    union = set_a | set_b
    if not union:
        return 0.0, "empty_samples"
    return len(set_a & set_b) / len(union), "v2_bottom_k_jaccard" if ver_a >= 2 else "legacy_sample_jaccard"


def _signature_overlap(sig_a: dict[str, object], sig_b: dict[str, object]) -> float:
    score, _ = _signature_overlap_detail(sig_a, sig_b)
    return score


def _registry_path(paths: StoragePaths) -> Path:
    return paths.data_root / "graphs.json"


def load_registry(paths: StoragePaths) -> dict[str, object]:
    rp = _registry_path(paths)
    if not rp.exists():
        return {"version": 1, "default_graph_id": None, "graphs": []}
    try:
        data = json.loads(rp.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("graphs"), list):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"version": 1, "default_graph_id": None, "graphs": []}


def save_registry(paths: StoragePaths, reg: dict[str, object]) -> None:
    rp = _registry_path(paths)
    atomic_write_json(rp, reg)


def _registry_lock(paths: StoragePaths):
    return file_lock(paths.data_root / "graphs.lock")


def _match_entry(graphs: list[dict[str, object]], selector: str) -> dict[str, object] | None:
    sel_norm = selector.strip().lower()
    for g in graphs:
        if str(g.get("graph_id", "")).lower() == sel_norm:
            return g
    for g in graphs:
        if str(g.get("name", "")).lower() == sel_norm:
            return g
    for g in graphs:
        aliases = [str(a).lower() for a in (g.get("aliases") or [])]
        if sel_norm in aliases:
            return g
    return None


def _read_optional_marker_id(graph_dir: Path) -> str | None:
    marker = graph_dir / ".lindy_graph_id"
    if marker.is_file():
        try:
            val = marker.read_text(encoding="utf-8").strip()
            if val and len(val) <= 64:
                return val
        except OSError:
            return None
    return None


def register_graph(
    paths: StoragePaths,
    graph_dir: Path,
    name: str | None = None,
    aliases: list[str] | None = None,
    set_default: bool = False,
) -> dict[str, object]:
    """Register or update a graph in <data_root>/graphs.json without touching the graph."""
    validate_graph_dir(graph_dir)
    resolved = graph_dir.resolve()
    norm_path = os.path.normcase(str(resolved))
    with _registry_lock(paths):
        reg = load_registry(paths)
        graphs: list[dict[str, object]] = reg["graphs"]  # type: ignore[assignment]

        # Check if already registered at this path
        for g in graphs:
            gpath = str(g.get("path", ""))
            if gpath and os.path.normcase(str(Path(gpath).resolve())) == norm_path:
                if g.get("binding_verified") is False:
                    raise ValueError(f"graph_binding_unverified_use_graph_relocate:{g.get('name') or g.get('graph_id')}")
                if name:
                    g["name"] = name
                if aliases is not None:
                    merged = list(dict.fromkeys([*(g.get("aliases") or []), *aliases]))
                    g["aliases"] = merged
                g["signature"] = compute_graph_signature(resolved)
                g["updated_at"] = _now_iso()
                if set_default or not reg.get("default_graph_id"):
                    reg["default_graph_id"] = g["graph_id"]
                save_registry(paths, reg)
                return g

        gid = _read_optional_marker_id(resolved) or compute_graph_id(resolved)
        sig = compute_graph_signature(resolved)
        display_name = name or resolved.name
        entry: dict[str, object] = {
            "graph_id": gid,
            "name": display_name,
            "aliases": list(dict.fromkeys(aliases or [])),
            "path": str(resolved),
            "binding_verified": True,
            "signature": sig,
            "created_at": _now_iso(),
            "updated_at": _now_iso(),
        }
        graphs.append(entry)
        if set_default or not reg.get("default_graph_id"):
            reg["default_graph_id"] = gid
        save_registry(paths, reg)
        return entry


def list_graphs(paths: StoragePaths) -> list[dict[str, object]]:
    reg = load_registry(paths)
    default_id = reg.get("default_graph_id")
    out: list[dict[str, object]] = []
    for g in reg.get("graphs") or []:  # type: ignore[union-attr]
        gpath = Path(str(g.get("path", "")))
        exists = gpath.is_dir()
        valid = False
        if exists:
            try:
                validate_graph_dir(gpath)
                valid = True
            except (FileNotFoundError, ValueError):
                valid = False
        out.append({
            "graph_id": g.get("graph_id"),
            "name": g.get("name"),
            "aliases": g.get("aliases") or [],
            "path": g.get("path"),
            "is_default": (g.get("graph_id") == default_id),
            "binding_verified": bool(g.get("binding_verified", True)),
            "path_exists": exists,
            "available": valid and bool(g.get("binding_verified", True)),
            "page_count": (g.get("signature") or {}).get("page_count"),
        })
    return out


def set_default_graph(paths: StoragePaths, selector: str) -> dict[str, object] | None:
    with _registry_lock(paths):
        reg = load_registry(paths)
        entry = _match_entry(reg.get("graphs") or [], selector)  # type: ignore[arg-type]
        if entry is None:
            return None
        reg["default_graph_id"] = entry["graph_id"]
        entry["updated_at"] = _now_iso()
        save_registry(paths, reg)
        return entry


def remove_graph(paths: StoragePaths, selector: str) -> dict[str, object] | None:
    """Remove a graph registration only (never deletes knowledge DB or original notes)."""
    with _registry_lock(paths):
        reg = load_registry(paths)
        graphs: list[dict[str, object]] = reg.get("graphs") or []  # type: ignore[assignment]
        entry = _match_entry(graphs, selector)
        if entry is None:
            return None
        reg["graphs"] = [g for g in graphs if g.get("graph_id") != entry.get("graph_id")]
        if reg.get("default_graph_id") == entry.get("graph_id"):
            reg["default_graph_id"] = reg["graphs"][0]["graph_id"] if reg["graphs"] else None
        save_registry(paths, reg)
        return entry


def _verify_authorized_content(
    paths: StoragePaths,
    graph_id: str,
    new_idx,
    sample_limit: int = 30,
) -> dict[str, object]:
    """Compare ONLY previously authorized page fingerprints & block IDs from state.db.

    Strictly never reads `exclude` or `catalog_only` pages, and never modifies the graph.
    """
    import re
    import sqlite3

    db_path = paths.state_db
    if not db_path.exists():
        return {"checked": 0, "matched": 0, "content_overlap": None, "block_checked": 0, "block_matched": 0}

    block_id_re = re.compile(r"^\s*id::\s*([0-9a-fA-F-]+)\s*$", re.M)
    conn = sqlite3.connect(db_path, timeout=5.0)
    try:
        rows = conn.execute(
            """
            SELECT page, primary_fingerprint
            FROM catalog_state
            WHERE graph_id = ?
              AND scope_state IN ('core', 'progressive', 'reference')
              AND primary_fingerprint IS NOT NULL
              AND primary_fingerprint != ''
            ORDER BY page
            """,
            (graph_id,),
        ).fetchall()
        if not rows:
            return {"checked": 0, "matched": 0, "content_overlap": None, "block_checked": 0, "block_matched": 0}

        step = max(1, len(rows) // sample_limit)
        sampled = rows[::step][:sample_limit]
        checked = 0
        matched = 0
        block_checked = 0
        block_matched = 0

        for page, old_pfp in sampled:
            checked += 1
            p_path, err = new_idx.resolve(page)
            if err is not None or p_path is None:
                continue
            try:
                raw = p_path.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n")
            except (OSError, UnicodeDecodeError):
                continue
            new_pfp = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
            if new_pfp == old_pfp:
                matched += 1

            # Check known persisted block UUIDs for this authorized page
            expected_bids = {
                r[0]
                for r in conn.execute(
                    "SELECT block_id FROM block_index WHERE graph_id = ? AND page = ?",
                    (graph_id, page),
                ).fetchall()
            }
            if expected_bids:
                found_bids = set(block_id_re.findall(raw))
                block_checked += len(expected_bids)
                block_matched += len(expected_bids & found_bids)
    except sqlite3.Error:
        return {"checked": 0, "matched": 0, "content_overlap": None, "block_checked": 0, "block_matched": 0}
    finally:
        conn.close()

    return {
        "checked": checked,
        "matched": matched,
        "content_overlap": round(matched / checked, 3) if checked > 0 else None,
        "block_checked": block_checked,
        "block_matched": block_matched,
    }


def relocate_graph(
    paths: StoragePaths,
    selector: str,
    new_path: Path,
    force: bool = False,
) -> tuple[bool, dict[str, object]]:
    """Relocate a registered graph while preserving its original graph_id, knowledge, and corrections.

    Uses multi-factor verification:
    1. Structural catalog signature overlap (candidate signal only).
    2. Authorized page content fingerprint & block UUID overlap from state.db (never reads excluded pages).
    3. Original directory existence check (distinguishes real move from an independent copy).
    Refuses silent merge on mismatch or unverified identity unless force=True is explicitly provided.
    """
    validate_graph_dir(new_path)
    resolved = new_path.resolve()
    reg = load_registry(paths)
    graphs: list[dict[str, object]] = reg.get("graphs") or []  # type: ignore[assignment]
    entry = _match_entry(graphs, selector)
    if entry is None:
        return False, {"status": "not_found", "error": f"graph_not_registered:{selector}"}

    gid = str(entry["graph_id"])
    old_path_str = str(entry.get("path", ""))
    old_path = Path(old_path_str) if old_path_str else None
    source_still_exists = bool(
        old_path is not None
        and old_path.is_dir()
        and os.path.normcase(str(old_path.resolve())) != os.path.normcase(str(resolved))
    )

    old_sig = entry.get("signature") if isinstance(entry.get("signature"), dict) else {}
    new_idx = build_page_index(resolved)
    new_keys = list(new_idx.pages.keys())
    new_sig = _compute_signature_from_keys(new_keys)
    sig_overlap, sig_mode = _signature_overlap_detail(old_sig, new_sig, new_keys=new_keys)  # type: ignore[arg-type]
    content_ev = _verify_authorized_content(paths, gid, new_idx)
    content_checked = int(content_ev["checked"])  # type: ignore[arg-type]
    content_overlap = content_ev["content_overlap"]

    evidence: dict[str, object] = {
        "graph_id": gid,
        "name": entry["name"],
        "signature_overlap": round(sig_overlap, 3),
        "signature_mode": sig_mode,
        "content_checked": content_checked,
        "content_matched": content_ev["matched"],
        "content_overlap": content_overlap,
        "block_checked": content_ev["block_checked"],
        "block_matched": content_ev["block_matched"],
        "source_still_exists": source_still_exists,
    }

    if not force:
        if old_sig and sig_overlap < 0.6:
            return False, {
                "status": "identity_mismatch",
                "reason": "structure_mismatch",
                **evidence,
                "error": "refusing_to_merge_uncertain_graph_identity",
            }
        if content_checked > 0 and content_overlap is not None and float(content_overlap) < 0.5:  # type: ignore[arg-type]
            return False, {
                "status": "identity_mismatch",
                "reason": "authorized_content_mismatch",
                **evidence,
                "error": "refusing_to_merge_different_graph_content",
            }
        if source_still_exists:
            return False, {
                "status": "confirmation_required",
                "reason": "source_still_exists_possible_copy",
                **evidence,
                "error": "original_graph_still_exists_confirm_with_force",
            }
        if content_checked == 0:
            return False, {
                "status": "confirmation_required",
                "reason": "title_only_unverified",
                **evidence,
                "error": "title_only_match_requires_explicit_confirmation",
            }

    with _registry_lock(paths):
        reg = load_registry(paths)
        graphs = reg.get("graphs") or []  # type: ignore[assignment]
        entry = _match_entry(graphs, selector)
        if entry is None:
            return False, {"status": "not_found", "error": f"graph_not_registered:{selector}"}
        norm_new = os.path.normcase(str(resolved))
        for other in graphs:
            if other.get("graph_id") == gid:
                continue
            opath = str(other.get("path", ""))
            if opath and os.path.normcase(str(Path(opath).resolve())) == norm_new:
                return False, {
                    "status": "path_conflict",
                    "error": f"path_already_registered_as:{other.get('name')}",
                }
        entry["path"] = str(resolved)
        entry["binding_verified"] = True
        entry["signature"] = new_sig
        entry["updated_at"] = _now_iso()
        save_registry(paths, reg)
    return True, {
        "status": "relocated",
        "path": entry["path"],
        "binding_verified": True,
        **evidence,
    }


def resolve_graph_arg(paths: StoragePaths, graph_arg: str | None) -> tuple[Path | None, str | None, str | None]:
    """Resolve --graph argument (path, name, alias, or id) or fall back to default graph.

    Returns (graph_dir, graph_id, error_code).
    When error_code is None, both graph_dir and graph_id are populated.
    """
    reg = load_registry(paths)
    graphs: list[dict[str, object]] = reg.get("graphs") or []  # type: ignore[assignment]

    def _check_entry(entry: dict[str, object]) -> tuple[Path | None, str | None, str | None]:
        gpath = Path(str(entry.get("path", "")))
        gid = str(entry["graph_id"])
        if entry.get("binding_verified") is False:
            return gpath, gid, "graph_binding_unverified"
        if not gpath.is_dir():
            return gpath, gid, "graph_path_unavailable"
        return gpath.resolve(), gid, None

    if graph_arg is None or not str(graph_arg).strip():
        default_id = reg.get("default_graph_id")
        if not default_id:
            return None, None, "no_default_graph"
        entry = _match_entry(graphs, str(default_id))
        if entry is None:
            return None, None, "default_graph_missing_from_registry"
        return _check_entry(entry)

    # First check if graph_arg matches a registered name/alias/id
    matched = _match_entry(graphs, graph_arg)
    if matched is not None:
        return _check_entry(matched)

    # Otherwise treat as a filesystem path (still honor unverified binding if it matches a registered graph!)
    candidate = Path(os.path.expandvars(graph_arg))
    resolved = candidate.resolve()
    norm_cand = os.path.normcase(str(resolved))
    for g in graphs:
        gpath = str(g.get("path", ""))
        if gpath and os.path.normcase(str(Path(gpath).resolve())) == norm_cand:
            return _check_entry(g)
    return resolved, compute_graph_id(resolved), None


def discover_known_graphs(paths: StoragePaths, probe_caelune: bool = False) -> list[dict[str, object]]:
    """Discover candidate graphs from known config metadata, and optionally Caelune's documented read-only CLI.

    Never scans the whole disk. Tine CLI currently exposes single-graph commands only (no global graph list).
    """
    import subprocess

    candidates: list[dict[str, object]] = []
    seen_paths: set[str] = set()

    def _add(path_str: str, source: str) -> None:
        if not path_str or path_str.startswith("<"):
            return
        p = Path(os.path.expandvars(path_str))
        if not p.is_dir():
            return
        try:
            validate_graph_dir(p)
        except (FileNotFoundError, ValueError):
            return
        norm = os.path.normcase(str(p.resolve()))
        if norm in seen_paths:
            return
        seen_paths.add(norm)
        candidates.append({"path": str(p.resolve()), "name": p.resolve().name, "source": source})

    cfg: dict[str, object] = {}
    if paths.config_file.exists():
        try:
            loaded = json.loads(paths.config_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cfg = loaded
                for key in ("default_graph", "graph_dir", "graph_root"):
                    val = cfg.get(key)
                    if isinstance(val, str):
                        _add(val, f"config:{key}")
                known = cfg.get("known_graphs")
                if isinstance(known, list):
                    for item in known:
                        if isinstance(item, str):
                            _add(item, "config:known_graphs")
        except (OSError, json.JSONDecodeError):
            pass

    if probe_caelune:
        c_val = cfg.get("caelune_mcp_exe")
        if isinstance(c_val, str) and c_val and not c_val.startswith("<"):
            c_exe = Path(os.path.expandvars(c_val))
            if c_exe.is_file():
                try:
                    proc = subprocess.Popen(
                        [str(c_exe), "cli", "status", "--json"],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                    )
                    try:
                        out, _ = proc.communicate(timeout=45.0)
                        if proc.returncode == 0 and out.strip():
                            data = json.loads(out)
                            if isinstance(data, dict):
                                for v in data.get("vaults") or []:
                                    if isinstance(v, dict) and isinstance(v.get("path"), str):
                                        _add(v["path"], "caelune:cli_status")
                    except subprocess.TimeoutExpired:
                        proc.terminate()
                        try:
                            proc.wait(timeout=1.0)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                except (OSError, json.JSONDecodeError):
                    pass

    return candidates
