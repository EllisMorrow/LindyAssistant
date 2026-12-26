"""Shared subdirectory-safe page locator for Logseq/Tine graphs.

Guarantees:
- Supports pages/, journals/, and arbitrary nested subdirectories.
- Handles Chinese, spaces, and special characters in filenames.
- Prevents symlink/junction loops (followlinks=False + reparse check) and path escapes.
- Never silently picks or overwrites duplicate logical page names (explicit collision reporting).
- Builds a reusable PageIndex per operation to avoid repeated full directory walks.
"""
from __future__ import annotations

import os
import stat
from dataclasses import dataclass, field
from pathlib import Path


def _is_reparse_or_symlink(path: Path) -> bool:
    """Detect symlinks and Windows directory junctions/reparse points safely."""
    try:
        st = os.lstat(path)
    except OSError:
        return True
    if stat.S_ISLNK(st.st_mode):
        return True
    # Windows NTFS reparse point attribute (covers junctions)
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

    def sorted_items(self) -> list[tuple[str, Path]]:
        """Return sorted (logical_page_name, file_path) excluding ambiguous collisions."""
        return sorted(self.pages.items(), key=lambda kv: kv[0])

    def resolve(self, page_name: str) -> tuple[Path | None, str | None]:
        """Resolve a logical page name to a unique file path.

        Returns (path, error_code) where error_code is None on success,
        'ambiguous' on duplicate logical names, or 'not_found' otherwise.
        """
        if page_name in self.collisions:
            return None, "ambiguous"
        path = self.pages.get(page_name)
        if path is not None:
            return path, None
        return None, "not_found"


def build_page_index(graph_dir: Path) -> PageIndex:
    """Walk pages/ and journals/ recursively without following links/junctions."""
    root = graph_dir.resolve()
    index = PageIndex(graph_dir=root)
    raw_hits: dict[str, list[Path]] = {}
    visited_dirs: set[tuple[int, int]] = set()

    def _walk_section(section_name: str, prefix: str) -> None:
        section_dir = root / section_name
        if not section_dir.is_dir() or _is_reparse_or_symlink(section_dir):
            return
        for dirpath, dirnames, filenames in os.walk(section_dir, topdown=True, followlinks=False):
            cur = Path(dirpath)
            try:
                cur_resolved = cur.resolve()
                if not _is_within_root(cur_resolved, root):
                    dirnames[:] = []
                    index.warnings.append(f"escape_blocked:{section_name}")
                    continue
                st = os.stat(cur_resolved)
                dir_key = (st.st_dev, st.st_ino)
                if dir_key != (0, 0) and dir_key in visited_dirs:
                    dirnames[:] = []
                    index.warnings.append(f"dir_cycle_skipped:{cur_resolved.name}")
                    continue
                visited_dirs.add(dir_key)
                try:
                    rel_d = str(cur_resolved.relative_to(root)).replace("\\", "/")
                    index.dir_mtimes[rel_d] = st.st_mtime_ns
                except ValueError:
                    pass
            except OSError:
                dirnames[:] = []
                continue

            # Prune symlink / junction subdirectories before descending
            safe_dirs: list[str] = []
            for d in sorted(dirnames):
                child = cur / d
                if _is_reparse_or_symlink(child):
                    index.warnings.append(f"link_dir_skipped:{d}")
                    continue
                safe_dirs.append(d)
            dirnames[:] = safe_dirs

            for fname in sorted(filenames):
                if not fname.lower().endswith(".md"):
                    continue
                fpath = cur / fname
                if _is_reparse_or_symlink(fpath):
                    index.warnings.append(f"link_file_skipped:{fname}")
                    continue
                try:
                    resolved_file = fpath.resolve()
                except OSError:
                    continue
                if not _is_within_root(resolved_file, root):
                    index.warnings.append(f"escape_file_blocked:{fname}")
                    continue
                logical = f"{prefix}{fpath.stem}"
                raw_hits.setdefault(logical, []).append(resolved_file)

    _walk_section("pages", "")
    _walk_section("journals", "journals/")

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
        "version": 1,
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


def load_page_index_cache(cache_file: Path, graph_id: str, graph_dir: Path) -> PageIndex | None:
    """Load cached PageIndex if valid for this graph_id & graph_dir (never throws on corrupt cache)."""
    import json

    if not cache_file.is_file():
        return None
    root = graph_dir.resolve()
    try:
        data = json.loads(cache_file.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("version") != 1 or data.get("graph_id") != graph_id:
            return None
        if os.path.normcase(str(Path(str(data.get("graph_dir", ""))).resolve())) != os.path.normcase(str(root)):
            return None
        rel_paths_raw = data.get("rel_paths")
        dir_mtimes_raw = data.get("dir_mtimes")
        collisions_raw = data.get("collisions") or {}
        if not isinstance(rel_paths_raw, dict) or not isinstance(dir_mtimes_raw, dict) or not isinstance(collisions_raw, dict):
            return None
        # Validate directory mtimes: catches ANY added/removed/renamed/duplicate file or new subdir instantly!
        for rel_d, saved_ns in dir_mtimes_raw.items():
            d_path = root / str(rel_d)
            try:
                if d_path.stat().st_mtime_ns != int(saved_ns):
                    return None
            except (OSError, ValueError):
                return None
        root_norm = os.path.normcase(str(root))
        idx = PageIndex(graph_dir=root)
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
) -> tuple[PageIndex, str]:
    """Return (PageIndex, index_source) using cached index when safe, else fresh walk + cache refresh."""
    if not force_fresh:
        cached = load_page_index_cache(cache_file, graph_id, graph_dir)
        if cached is not None:
            if page_name is None:
                return cached, "cache"
            if page_name in cached.collisions:
                return cached, "cache"
            hit = cached.pages.get(page_name)
            if hit is not None and hit.is_file() and _is_within_root(hit, graph_dir) and not _is_reparse_or_symlink(hit):
                return cached, "cache"

    fresh = build_page_index(graph_dir)
    if write_cache:
        save_page_index_cache(cache_file, graph_id, fresh)
    return fresh, "fresh"
