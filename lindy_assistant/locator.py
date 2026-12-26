"""Shared subdirectory-safe page locator for Logseq/Tine/Obsidian/Markdown graphs.

Guarantees:
- Uses `lindy_assistant/admission.py` as the SINGLE source of truth for directory & file admission
  (prunes `.git`, `.obsidian`, `.trash`, `.sync`, `.stfolder`, `.stversions`, `.vscode`, `.idea`,
  `.venv`, `__pycache__`, `node_modules`, `$RECYCLE.BIN`, `System Volume Information`, Logseq/Tine
  internal dirs, dot-dirs, dot-files, symlinks/junctions, and Windows cloud placeholders BEFORE descending).
- Supports `pages/`, `journals/`, arbitrary nested subdirectories, and optional custom dirs.
- Handles Chinese, spaces, and special characters in filenames (never skips vault root if dot-prefixed).
- Never silently picks or overwrites duplicate logical page names (explicit collision reporting).
- Deduplicates hardlinks pointing to the same physical inode when `st_nlink > 1`.
- Embeds `admission_hash` in `PageIndex` cache (`version = 2`) so policy changes auto-invalidate stale caches.
"""
from __future__ import annotations

import os
import stat
from dataclasses import dataclass, field
from pathlib import Path

from .admission import (
    AdmissionPolicy,
    AdmissionStats,
    classify_dir_admission,
    classify_file_admission,
    compute_admission_hash,
    detect_suspect_dir_kind,
)


def _is_reparse_or_symlink(path: Path) -> bool:
    """Detect symlinks and Windows directory junctions/reparse points safely."""
    try:
        st = os.lstat(path)
    except OSError:
        return True
    if stat.S_ISLNK(st.st_mode):
        return True
    file_attrs = getattr(st, "st_file_attributes", 0)
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
    return bool(file_attrs & reparse_flag)


def _is_within_root(candidate: Path, root: Path) -> bool:
    norm_cand = os.path.normcase(str(candidate.resolve()))
    norm_root = os.path.normcase(str(root.resolve()))
    return norm_cand == norm_root or norm_cand.startswith(norm_root + os.sep)


@dataclass
class PageIndex:
    graph_dir: Path
    pages: dict[str, Path] = field(default_factory=dict)
    rel_paths: dict[str, str] = field(default_factory=dict)
    collisions: dict[str, list[Path]] = field(default_factory=dict)
    dir_mtimes: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    admission_stats: AdmissionStats = field(default_factory=AdmissionStats)
    admission_hash: str = ""

    def sorted_items(self) -> list[tuple[str, Path]]:
        """Return sorted (logical_page_name, file_path) excluding ambiguous collisions."""
        return sorted(self.pages.items(), key=lambda kv: kv[0])

    def resolve(self, page_name: str) -> tuple[Path | None, str | None]:
        """Resolve a logical page name to a unique file path (with NFC fallback for macOS NFD).

        Returns (path, error_code) where error_code is None on success,
        'ambiguous' on duplicate logical names, or 'not_found' otherwise.
        """
        if page_name in self.collisions:
            return None, "ambiguous"
        path = self.pages.get(page_name)
        if path is not None:
            return path, None
        import unicodedata
        nfc_name = unicodedata.normalize("NFC", page_name)
        nfc_hits: list[Path] = []
        for k, paths_c in self.collisions.items():
            if unicodedata.normalize("NFC", k) == nfc_name:
                return None, "ambiguous"
        for k, p in self.pages.items():
            if unicodedata.normalize("NFC", k) == nfc_name:
                nfc_hits.append(p)
        if len(nfc_hits) == 1:
            return nfc_hits[0], None
        if len(nfc_hits) > 1:
            return None, "ambiguous"
        return None, "not_found"


def build_page_index(
    graph_dir: Path,
    *,
    policy: AdmissionPolicy | None = None,
    is_excluded_fn=None,
) -> PageIndex:
    """Walk `pages/`, `journals/`, and optional custom dirs using unified admission rules."""
    root = graph_dir.resolve()
    pol = policy or AdmissionPolicy()
    adm_hash = compute_admission_hash(pol, vault_format="logseq")
    index = PageIndex(graph_dir=root, admission_hash=adm_hash)
    stats = index.admission_stats
    raw_hits: dict[str, list[Path]] = {}
    visited_dirs: set[tuple[int, int]] = set()
    seen_hardlinks: set[tuple[int, int]] = set()

    def _scan_dir(cur: Path, rel_dir: str, prefix: str, root_section: str) -> None:
        try:
            cur_resolved = cur.resolve()
            if not _is_within_root(cur_resolved, root):
                index.warnings.append(f"escape_blocked:{root_section}")
                return
            st_d = os.stat(cur_resolved)
            dir_key = (st_d.st_dev, st_d.st_ino)
            if dir_key != (0, 0) and dir_key in visited_dirs:
                index.warnings.append(f"dir_cycle_skipped:{cur_resolved.name}")
                return
            visited_dirs.add(dir_key)
            index.dir_mtimes[rel_dir] = st_d.st_mtime_ns
        except OSError:
            return

        subdirs: list[tuple[str, Path, str]] = []
        try:
            with os.scandir(cur_resolved) as it:
                for entry in it:
                    name = entry.name
                    try:
                        st_e = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    rel_child = f"{rel_dir}/{name}"
                    child_excl = bool(is_excluded_fn is not None and (is_excluded_fn(rel_child, name) or is_excluded_fn(rel_child[:-3] if name.lower().endswith(".md") else rel_child, name[:-3] if name.lower().endswith(".md") else name)))
                    if stat.S_ISDIR(st_e.st_mode):
                        ok_d, reason_d = classify_dir_admission(
                            name, rel_child, st_e, vault_format="logseq", policy=pol
                        )
                        if not ok_d:
                            if not child_excl:
                                stats.record_dir_skip(reason_d)
                                if reason_d == "link_dir":
                                    stats.links_skipped += 1
                                    index.warnings.append("link_dir_skipped")
                            continue
                        child_path = cur_resolved / name
                        if not child_excl:
                            suspect_d = detect_suspect_dir_kind(child_path, name, rel_child)
                            if suspect_d == "nested_vault":
                                stats.suspect_nested_vaults.append(rel_child)
                            elif suspect_d == "suspect_backup":
                                stats.suspect_backup_dirs.append(rel_child)
                            elif suspect_d == "ai_export_or_derived":
                                stats.suspect_ai_export_dirs.append(rel_child)
                        subdirs.append((rel_child, child_path, name))
                        continue

                    ok_f, reason_f, suspect_f = classify_file_admission(
                        name, rel_child, st_e, policy=pol
                    )
                    if not child_excl:
                        if suspect_f == "conflict_file":
                            stats.suspect_conflict_files += 1
                        elif suspect_f == "temp_file":
                            stats.suspect_temp_files += 1
                    if not ok_f:
                        if not child_excl:
                            if reason_f != "non_markdown":
                                stats.record_file_skip(reason_f)
                            if reason_f == "link_file":
                                stats.links_skipped += 1
                                index.warnings.append("link_file_skipped")
                            elif reason_f == "cloud_placeholder":
                                stats.cloud_placeholders += 1
                        continue

                    # Deduplicate hardlinks pointing to the same physical inode
                    if getattr(st_e, "st_nlink", 1) > 1 and st_e.st_ino != 0:
                        ik = (st_e.st_dev, st_e.st_ino)
                        if ik in seen_hardlinks:
                            stats.hardlink_duplicates += 1
                            stats.record_file_skip("hardlink_duplicate")
                            continue
                        seen_hardlinks.add(ik)

                    fpath = cur_resolved / name
                    logical = f"{prefix}{fpath.stem}"
                    raw_hits.setdefault(logical, []).append(fpath)
        except OSError:
            return

        for sub_rel, sub_path, _sub_name in sorted(subdirs, key=lambda x: x[0]):
            _scan_dir(sub_path, sub_rel, prefix, root_section)

    def _walk_section(section_name: str, prefix: str) -> None:
        rel_sec = section_name.replace("\\", "/").strip("/")
        if not rel_sec or ".." in rel_sec.split("/") or "." in rel_sec.split("/"):
            return
        # Validate every segment of custom/built-in section against admission rules BEFORE entering!
        cur_p = root
        parts_s = rel_sec.split("/")
        cum: list[str] = []
        for seg in parts_s:
            cum.append(seg)
            cur_p = cur_p / seg
            if not cur_p.is_dir():
                return
            try:
                st_s = os.lstat(cur_p)
            except OSError:
                return
            ok_s, _rs = classify_dir_admission(seg, "/".join(cum), st_s, vault_format="logseq", policy=pol)
            if not ok_s:
                return
        if _is_reparse_or_symlink(cur_p) or not _is_within_root(cur_p, root):
            return
        _scan_dir(cur_p, rel_sec, prefix, section_name)

    page_sections = list(dict.fromkeys(["pages", *pol.extra_page_dirs]))
    journal_sections = list(dict.fromkeys(["journals", *pol.extra_journal_dirs]))
    for ps in page_sections:
        _walk_section(ps, "")
    for js in journal_sections:
        _walk_section(js, "journals/")

    for logical, paths in sorted(raw_hits.items()):
        unique_paths = list(dict.fromkeys(paths))
        if len(unique_paths) == 1:
            p = unique_paths[0]
            index.pages[logical] = p
            try:
                index.rel_paths[logical] = str(p.relative_to(root)).replace("\\", "/")
            except ValueError:
                index.rel_paths[logical] = p.name
        else:
            index.collisions[logical] = unique_paths
            index.warnings.append(f"ambiguous_page:{logical}:{len(unique_paths)}")

    return index


def resolve_page_path(graph_dir: Path, page_name: str, index: PageIndex | None = None) -> tuple[Path | None, str | None]:
    """Resolve logical page name using an existing PageIndex or a fast direct lookup + fallback scan."""
    if index is not None:
        return index.resolve(page_name)

    return build_page_index(graph_dir).resolve(page_name)


def save_page_index_cache(cache_file: Path, graph_id: str, index: PageIndex) -> None:
    """Persist PageIndex metadata inside <cache_root> for fast subsequent reads."""
    import time

    from .fsutil import atomic_write_json

    payload = {
        "version": 2,
        "admission_hash": index.admission_hash or compute_admission_hash(vault_format="logseq"),
        "graph_id": graph_id,
        "graph_dir": str(index.graph_dir),
        "built_at": time.time(),
        "rel_paths": index.rel_paths,
        "dir_mtimes": index.dir_mtimes,
        "collisions": {
            k: [str(p.relative_to(index.graph_dir)).replace("\\", "/") for p in v]
            for k, v in index.collisions.items()
        },
        "warnings": index.warnings,
    }
    try:
        atomic_write_json(cache_file, payload)
    except OSError:
        pass


def load_page_index_cache(
    cache_file: Path,
    graph_id: str,
    graph_dir: Path,
    *,
    policy: AdmissionPolicy | None = None,
) -> PageIndex | None:
    """Load cached PageIndex if valid for this graph_id, graph_dir & admission_hash."""
    import json

    if not cache_file.is_file():
        return None
    root = graph_dir.resolve()
    expected_adm = compute_admission_hash(policy, vault_format="logseq")
    try:
        data = json.loads(cache_file.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("version") != 2 or data.get("graph_id") != graph_id:
            return None
        if data.get("admission_hash") != expected_adm:
            return None
        if os.path.normcase(str(Path(str(data.get("graph_dir", ""))).resolve())) != os.path.normcase(str(root)):
            return None
        rel_paths_raw = data.get("rel_paths")
        dir_mtimes_raw = data.get("dir_mtimes")
        collisions_raw = data.get("collisions") or {}
        if not isinstance(rel_paths_raw, dict) or not isinstance(dir_mtimes_raw, dict) or not isinstance(collisions_raw, dict):
            return None
        for rel_d, saved_ns in dir_mtimes_raw.items():
            d_path = root / str(rel_d)
            try:
                if d_path.stat().st_mtime_ns != int(saved_ns):
                    return None
            except (OSError, ValueError):
                return None
        root_norm = os.path.normcase(str(root))
        idx = PageIndex(graph_dir=root, admission_hash=expected_adm)
        idx.dir_mtimes = {str(k): int(v) for k, v in dir_mtimes_raw.items()}
        for logical, rel in rel_paths_raw.items():
            rel_s = str(rel).replace("/", os.sep)
            if os.path.isabs(rel_s) or ".." in Path(rel_s).parts:
                return None
            full = Path(os.path.normpath(os.path.join(str(root), rel_s)))
            full_norm = os.path.normcase(str(full))
            if full_norm == root_norm or full_norm.startswith(root_norm + os.sep):
                idx.pages[str(logical)] = full
                idx.rel_paths[str(logical)] = str(rel)
        for logical, rels in collisions_raw.items():
            if isinstance(rels, list):
                idx.collisions[str(logical)] = [Path(os.path.normpath(os.path.join(str(root), str(r)))) for r in rels]
        idx.warnings = [str(w) for w in (data.get("warnings") or [])]
        return idx
    except (OSError, json.JSONDecodeError, ValueError):
        return None


def resolve_with_cache(
    graph_dir: Path,
    graph_id: str,
    cache_file: Path,
    page_name: str | None = None,
    force_fresh: bool = False,
    *,
    write_cache: bool = True,
    policy: AdmissionPolicy | None = None,
) -> tuple[PageIndex, str]:
    """Return (PageIndex, index_source) using cached index when safe, else fresh walk + cache refresh."""
    if not force_fresh:
        cached = load_page_index_cache(cache_file, graph_id, graph_dir, policy=policy)
        if cached is not None:
            if page_name is None:
                return cached, "cache"
            if page_name in cached.collisions:
                return cached, "cache"
            hit = cached.pages.get(page_name)
            if hit is not None and hit.is_file() and _is_within_root(hit, graph_dir) and not _is_reparse_or_symlink(hit):
                return cached, "cache"

    fresh = build_page_index(graph_dir, policy=policy)
    if write_cache:
        save_page_index_cache(cache_file, graph_id, fresh)
    return fresh, "fresh"
