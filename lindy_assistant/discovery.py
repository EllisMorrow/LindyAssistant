"""P2.1 core-note guided candidate discovery (zero-Token deterministic program).

Improvements over P2.0:
- Never echoes `exclude` pages (not even in core_pages!)
- Aggregates hits across multiple core notes and ranks BEFORE applying max_candidates
- Distinguishes bytes vs chars vs estimated tokens (marks unknown for catalog_only)
- Records specific link types (page_link, page_embed, block_ref, block_embed, reverse_dep)
"""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from .locator import PageIndex, build_page_index
from .parser import BLOCK_EMBED_RE, PAGE_EMBED_RE, REF_RE
from .scope import ScopeRules, can_catalog, can_read_body, classify_page
from .store import lookup_block_pages

PAGE_LINK_RE = re.compile(r"\[\[([^\]]+)\]\]")


def _estimate_tokens(chars: int) -> int:
    return max(1, (chars + 1) // 2) if chars > 0 else 0


def discover_candidates(
    graph_dir: Path,
    graph_id: str,
    core_pages: list[str],
    rules: ScopeRules,
    conn: sqlite3.Connection,
    max_candidates: int = 30,
    page_index: PageIndex | None = None,
) -> dict[str, object]:
    index = page_index if page_index is not None else build_page_index(graph_dir)
    allowed_core = [c for c in core_pages if can_read_body(classify_page(c, rules))]
    core_set = set(allowed_core)
    agg: dict[str, dict[str, object]] = {}

    def _record(target: str, core: str, link_type: str) -> None:
        target = target.strip()
        if not target or target in core_set:
            return
        t_state = classify_page(target, rules)
        if not can_catalog(t_state):
            # `exclude` is completely invisible!
            return
        if target not in agg:
            agg[target] = {
                "page": target,
                "core_hits": set(),
                "link_types": set(),
                "relation_paths": [],
                "scope_state": t_state,
            }
        entry = agg[target]
        entry["core_hits"].add(core)  # type: ignore[union-attr]
        entry["link_types"].add(link_type)  # type: ignore[union-attr]
        pair = [core, target]
        if pair not in entry["relation_paths"]:  # type: ignore[operator]
            entry["relation_paths"].append(pair)  # type: ignore[union-attr]

    for core in allowed_core:
        p, err = index.resolve(core)
        if err is not None or p is None:
            continue
        try:
            raw = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue

        for target in PAGE_LINK_RE.findall(raw):
            _record(target, core, "page_link")
        for target in PAGE_EMBED_RE.findall(raw):
            _record(target, core, "page_embed")
        for target in lookup_block_pages(conn, graph_id, set(REF_RE.findall(raw))):
            _record(target, core, "block_ref")
        for target in lookup_block_pages(conn, graph_id, set(BLOCK_EMBED_RE.findall(raw))):
            _record(target, core, "block_embed")
        for (src_page,) in conn.execute(
            "SELECT DISTINCT src_page FROM dependencies WHERE graph_id = ? AND dst_page = ?",
            (graph_id, core),
        ).fetchall():
            _record(src_page, core, "reverse_dep")

    # Rank across ALL core pages BEFORE capping max_candidates
    ranked = sorted(
        agg.values(),
        key=lambda e: (-len(e["core_hits"]), -len(e["link_types"]), str(e["page"])),  # type: ignore[arg-type]
    )[:max_candidates]

    candidates = []
    total_est_tokens = 0
    for idx, entry in enumerate(ranked, start=1):
        target = str(entry["page"])
        t_state = str(entry["scope_state"])
        t_path, t_err = index.resolve(target)
        exists = (t_path is not None and t_err is None)
        ambiguous = (t_err == "ambiguous")
        byte_size: int | None = None
        char_count: int | None = None
        est_tokens: int | None = None
        if exists and t_path is not None and can_read_body(t_state):  # type: ignore[arg-type]
            try:
                byte_size = t_path.stat().st_size
                char_count = len(t_path.read_text(encoding="utf-8"))
                est_tokens = _estimate_tokens(char_count)
                total_est_tokens += est_tokens
            except (OSError, UnicodeDecodeError):
                pass
        row = conn.execute(
            "SELECT status, machine_summary FROM catalog_state WHERE graph_id = ? AND page = ?",
            (graph_id, target),
        ).fetchone()
        item_out: dict[str, object] = {
            "index": idx,
            "page": target,
            "exists": exists,
            "core_hit_count": len(entry["core_hits"]),  # type: ignore[arg-type]
            "link_types": sorted(entry["link_types"]),  # type: ignore[arg-type]
            "relation_paths": entry["relation_paths"],
            "recommended_scope": t_state if t_state != "catalog_only" else "progressive",
            "size_bytes": byte_size,
            "char_count": char_count,
            "estimated_tokens": est_tokens,
            "has_existing_knowledge": bool(row and row[1]),
            "changed": bool(row is None or row[0] in ("pending", "stale")),
        }
        if ambiguous:
            item_out["ambiguous"] = True
        candidates.append(item_out)

    safe_warnings = [
        w for w in index.warnings
        if not (
            w.startswith("ambiguous_page:")
            and len(w.split(":", 2)) >= 2
            and not can_catalog(classify_page(w.split(":", 2)[1], rules))
        )
    ]
    return {
        "core_pages": allowed_core,
        "candidate_count": len(candidates),
        "estimated_total_tokens": total_est_tokens,
        "warnings": safe_warnings,
        "candidates": candidates,
    }
