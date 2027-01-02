"""Pure-stdlib research material preparation, deduplication & incremental coverage (v0.6.0).

Design guarantees:
- Pure Python 3.10+ stdlib; ZERO new SQLite tables or schema bump, ZERO LLM/semantic calls.
- Strict permission ceiling: `exclude` is NEVER read, stored, counted, hinted, or cached;
  `catalog_only` bodies NEVER enter output, `shared_blocks`, or the coverage cache.
- Zero-private-text coverage cache (`<cache_root>/read_coverage_<graph_id>.json`): stores
  ONLY SHA-256 hashes of logical blocks + `primary_fp` for already-authorized pages;
  deleting it safely falls back to `first_read` / `full_fallback`.
- Honest semantics: returning text NEVER marks knowledge as learned, verified, or formal.
  Incremental focused diffs fall back to full text whenever >40% blocks changed, anchors
  shifted heavily, or the page has no prior baseline.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .fsutil import atomic_write_text
from .images import resolve_safe_image_path
from .knowledge import check_knowledge_visibility
from .locator import PageIndex
from .parser import (
    BLOCK_EMBED_RE,
    PAGE_EMBED_RE,
    REF_RE,
    extract_attachments,
    extract_outline_summary,
    parse_markdown_outline,
)
from .paths import StoragePaths
from .relation_index import (
    RelationIndexPolicy,
    build_read_relation_hints,
    open_relation_db,
    relation_db_path,
    resolve_target_in_index,
)
from .scope import ScopeRules, can_read_body, classify_page
from .store import lookup_block_pages

_FENCE_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})(.*)$")
_HEADING_RE = re.compile(r"^[ ]{0,3}(#{1,6})[ \t]+(.+?)(?:[ \t]+#+[ \t]*)?$")
_LOGSEQ_ID_RE = re.compile(r"^[ \t]*id::[ \t]*([0-9a-fA-F-]+)[ \t]*$")
_BULLET_RE = re.compile(r"^([ \t]*)(?:[-*+]|\d+[.)])[ \t]+")
_TABLE_ROW_RE = re.compile(r"^[ \t]*\|.*\|[ \t]*$")
_OBS_BID_RE = re.compile(r"(?:^|[ \t])\^([A-Za-z0-9][A-Za-z0-9_-]*)[ \t]*$")
_COVERAGE_VERSION = 1


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha12(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


@dataclass
class LogicalBlock:
    anchor: str
    heading_path: str
    start_line: int
    end_line: int
    text: str
    sha12: str
    has_block_id: bool = False


def split_markdown_blocks(raw: str) -> list[LogicalBlock]:
    """Split Markdown into boundary-safe logical blocks (preserving fences, tables, bullets, headings).

    Never cuts inside a fenced code block, table, or top-level bullet + its indented sub-bullets/`id::` lines.
    """
    lines = raw.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    n = len(lines)
    blocks: list[LogicalBlock] = []
    headings: list[tuple[int, str]] = []
    i = 0
    ord_by_heading: dict[str, int] = {}

    def _cur_hpath() -> str:
        return " > ".join(t for _, t in headings)

    def _emit(start_idx: int, end_idx: int, hpath: str, explicit_id: str = "") -> None:
        chunk_lines = lines[start_idx:end_idx]
        text = "\n".join(chunk_lines)
        if not text.strip():
            return
        if explicit_id:
            anchor = f"id:{explicit_id.casefold()}"
            has_id = True
        else:
            cnt = ord_by_heading.get(hpath, 0)
            ord_by_heading[hpath] = cnt + 1
            anchor = f"h:{_sha12(hpath)}:{cnt}"
            has_id = False
        blocks.append(
            LogicalBlock(
                anchor=anchor,
                heading_path=hpath,
                start_line=start_idx + 1,
                end_line=end_idx,
                text=text,
                sha12=_sha12(text),
                has_block_id=has_id,
            )
        )

    while i < n:
        ln = lines[i]
        if not ln.strip():
            i += 1
            continue

        # 1. Heading line
        hm = _HEADING_RE.match(ln)
        if hm:
            lvl = len(hm.group(1))
            title = hm.group(2).strip()
            while headings and headings[-1][0] >= lvl:
                headings.pop()
            headings.append((lvl, title))
            _emit(i, i + 1, _cur_hpath())
            i += 1
            continue

        # 2. Fenced code block (keep intact!)
        fm = _FENCE_RE.match(ln)
        if fm and not (fm.group(1)[0] == "`" and "`" in fm.group(2)):
            marker_ch = fm.group(1)[0]
            marker_len = len(fm.group(1))
            start = i
            i += 1
            while i < n:
                cfm = _FENCE_RE.match(lines[i])
                if cfm and cfm.group(1)[0] == marker_ch and len(cfm.group(1)) >= marker_len and not cfm.group(2).strip():
                    i += 1
                    break
                i += 1
            _emit(start, i, _cur_hpath())
            continue

        # 3. Markdown table (keep contiguous rows intact!)
        if _TABLE_ROW_RE.match(ln):
            start = i
            i += 1
            while i < n and _TABLE_ROW_RE.match(lines[i]):
                i += 1
            _emit(start, i, _cur_hpath())
            continue

        # 4. Top-level bullet (keep indented children, `id::`, and nested fences together!)
        bm = _BULLET_RE.match(ln)
        if bm:
            base_indent = len(bm.group(1).expandtabs(2))
            start = i
            found_id = ""
            om = _OBS_BID_RE.search(ln)
            if om:
                found_id = om.group(1)
            i += 1
            in_fence: tuple[str, int] | None = None
            while i < n:
                cur_l = lines[i]
                if in_fence is not None:
                    cfm = _FENCE_RE.match(cur_l)
                    if cfm and cfm.group(1)[0] == in_fence[0] and len(cfm.group(1)) >= in_fence[1] and not cfm.group(2).strip():
                        in_fence = None
                    i += 1
                    continue
                if not cur_l.strip():
                    break
                l_ind = len(cur_l[: len(cur_l) - len(cur_l.lstrip(" \t"))].expandtabs(2))
                if l_ind <= base_indent and (_BULLET_RE.match(cur_l) or _HEADING_RE.match(cur_l)):
                    break
                if l_ind <= base_indent and not _LOGSEQ_ID_RE.match(cur_l):
                    break
                cfm = _FENCE_RE.match(cur_l)
                if cfm and not (cfm.group(1)[0] == "`" and "`" in cfm.group(2)):
                    in_fence = (cfm.group(1)[0], len(cfm.group(1)))
                idm = _LOGSEQ_ID_RE.match(cur_l)
                if idm and not found_id:
                    found_id = idm.group(1)
                i += 1
            _emit(start, i, _cur_hpath(), explicit_id=found_id)
            continue

        # 5. Paragraph (until blank line / heading / fence / table / bullet)
        start = i
        found_id = ""
        om = _OBS_BID_RE.search(ln)
        if om:
            found_id = om.group(1)
        i += 1
        while i < n:
            cur_l = lines[i]
            if not cur_l.strip() or _HEADING_RE.match(cur_l) or _BULLET_RE.match(cur_l) or _TABLE_ROW_RE.match(cur_l):
                break
            if _FENCE_RE.match(cur_l):
                break
            idm = _LOGSEQ_ID_RE.match(cur_l)
            if idm and not found_id:
                found_id = idm.group(1)
            om2 = _OBS_BID_RE.search(cur_l)
            if om2 and not found_id:
                found_id = om2.group(1)
            i += 1
        _emit(start, i, _cur_hpath(), explicit_id=found_id)

    return blocks


def slice_markdown_boundary_safe_info(raw: str, offset: int = 0, limit_chars: int = 0) -> tuple[str, int, bool, bool]:
    """Slice `raw[offset:]` respecting Markdown block/fence/table boundaries whenever possible.

    Always makes forward progress (never stalls on a single block larger than `limit_chars`).
    Returns `(chunk_text, next_offset, has_more, split_mid_block)`.
    """
    norm = raw.replace("\r\n", "\n").replace("\r", "\n")
    total = len(norm)
    start = max(0, min(offset, total))
    if limit_chars <= 0 or start + limit_chars >= total:
        return norm[start:], total, False, False

    raw_end = start + limit_chars
    # Compute safe block end offsets (cumulative line boundaries outside fences/tables)
    lines = norm.split("\n")
    safe_ends: list[int] = []
    pos = 0
    in_fence: tuple[str, int] | None = None
    in_table = False
    for idx, ln in enumerate(lines):
        line_end = pos + len(ln) + (1 if idx < len(lines) - 1 else 0)
        fm = _FENCE_RE.match(ln)
        if in_fence is not None:
            if fm and fm.group(1)[0] == in_fence[0] and len(fm.group(1)) >= in_fence[1] and not fm.group(2).strip():
                in_fence = None
                safe_ends.append(line_end)
            pos = line_end
            continue
        if fm and not (fm.group(1)[0] == "`" and "`" in fm.group(2)):
            in_fence = (fm.group(1)[0], len(fm.group(1)))
            pos = line_end
            continue
        is_tbl = bool(_TABLE_ROW_RE.match(ln))
        if in_table and not is_tbl:
            safe_ends.append(pos)
            in_table = False
        elif is_tbl:
            in_table = True
            pos = line_end
            continue
        if not ln.strip():
            safe_ends.append(line_end)
        elif idx + 1 < len(lines) and _HEADING_RE.match(lines[idx + 1]):
            safe_ends.append(line_end)
        pos = line_end

    # Choose the latest safe boundary strictly inside (start, raw_end] (preferring >= 50% of budget)
    min_good = start + max(1, limit_chars // 2)
    candidates = [e for e in safe_ends if start < e <= raw_end]
    chosen = None
    split_mid_block = False
    if candidates:
        good = [e for e in candidates if e >= min_good]
        chosen = good[-1] if good else candidates[-1]
    if chosen is None or chosen <= start:
        # Single giant block: break cleanly at a newline if available, else hard cut
        nl = norm.rfind("\n", start + 1, raw_end + 1)
        chosen = nl + 1 if nl > start else raw_end
        split_mid_block = True
    return norm[start:chosen], chosen, chosen < total, split_mid_block


def slice_markdown_boundary_safe(raw: str, offset: int = 0, limit_chars: int = 0) -> tuple[str, int, bool]:
    """Backward-compatible 3-tuple wrapper returning `(chunk_text, next_offset, has_more)`."""
    chunk, next_off, has_more, _ = slice_markdown_boundary_safe_info(raw, offset=offset, limit_chars=limit_chars)
    return chunk, next_off, has_more


def _coverage_path(paths: StoragePaths, graph_id: str) -> Path:
    return paths.cache_root / f"read_coverage_{graph_id}.json"


def load_read_coverage(paths: StoragePaths, graph_id: str) -> dict[str, dict[str, object]]:
    cp = _coverage_path(paths, graph_id)
    if not cp.is_file():
        return {}
    try:
        obj = json.loads(cp.read_text(encoding="utf-8"))
        if isinstance(obj, dict) and obj.get("version") == _COVERAGE_VERSION and isinstance(obj.get("pages"), dict):
            return obj["pages"]  # type: ignore[return-value]
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        pass
    return {}


def save_read_coverage(
    paths: StoragePaths,
    graph_id: str,
    pages_map: dict[str, dict[str, object]],
    rules: ScopeRules,
) -> None:
    """Persist hash-only coverage cache strictly for currently authorized pages."""
    filtered = {
        k: v
        for k, v in pages_map.items()
        if can_read_body(classify_page(k, rules)) and isinstance(v, dict)
    }
    payload = {
        "version": _COVERAGE_VERSION,
        "graph_id": graph_id,
        "updated_at": _now_iso(),
        "pages": filtered,
    }
    cp = _coverage_path(paths, graph_id)
    cp.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(cp, json.dumps(payload, ensure_ascii=False, separators=(",", ":")))


def _check_page_images(
    conn: sqlite3.Connection | None,
    graph_dir: Path,
    graph_id: str,
    page_name: str,
    page_path: Path,
    raw: str,
    rules: ScopeRules,
) -> list[dict[str, object]]:
    """Classify each image referenced in `raw` against existing `image_evidence` (zero vision calls)."""
    atts = extract_attachments(raw)
    if not atts or not can_read_body(classify_page(page_name, rules)):
        return []
    ev_by_rel: dict[str, list[tuple[str, int, int, str, str]]] = {}
    if conn is not None:
        try:
            for relp, sz, mtime, chash, est, ver_at in conn.execute(
                """
                SELECT relative_path, size_bytes, mtime_ns, content_hash, evidence_status, verified_at
                FROM image_evidence
                WHERE graph_id = ? AND source_page = ?
                ORDER BY CASE WHEN evidence_status = 'active' THEN 0 ELSE 1 END, verified_at DESC
                """,
                (graph_id, page_name),
            ).fetchall():
                ev_by_rel.setdefault(str(relp), []).append((str(chash), int(sz or 0), int(mtime or 0), str(est or ""), str(ver_at or "")))
        except sqlite3.OperationalError:
            ev_by_rel = {}

    out: list[dict[str, object]] = []
    seen: set[str] = set()
    for a in atts:
        raw_t = str(a.get("target") or "").strip() if isinstance(a, dict) else str(a).strip()
        if not raw_t or raw_t in seen:
            continue
        seen.add(raw_t)
        if raw_t.lower().startswith(("http://", "https://", "data:")):
            out.append({"target": raw_t, "status": "external_url"})
            continue
        abs_p, rel_p, err = resolve_safe_image_path(graph_dir, page_path, raw_t)
        if err or abs_p is None or rel_p is None:
            out.append({"target": raw_t, "status": err or "unresolved"})
            continue
        if not abs_p.is_file():
            out.append({"path": rel_p, "status": "missing"})
            continue
        try:
            st = abs_p.stat()
        except OSError:
            out.append({"path": rel_p, "status": "unreadable"})
            continue
        evs = ev_by_rel.get(rel_p)
        if not evs:
            out.append({"path": rel_p, "status": "unverified", "size_bytes": st.st_size})
            continue
        chash, sz, mtime, est, ver_at = evs[0]
        if est == "active" and sz == st.st_size and mtime == st.st_mtime_ns:
            out.append({"path": rel_p, "status": "verified_unchanged", "sha16": chash[:16], "verified_at": ver_at})
        else:
            out.append({"path": rel_p, "status": "changed_recheck", "prev_status": est, "sha16": chash[:16]})
    return out


def _collect_existing_knowledge(
    conn: sqlite3.Connection | None,
    graph_id: str,
    page_names: list[str],
    rules: ScopeRules,
    knowledge_dir: Path | None,
) -> dict[str, list[dict[str, object]]]:
    """Return permission-filtered compact knowledge summaries grouped by authorized source page."""
    out: dict[str, list[dict[str, object]]] = {}
    if conn is None or not page_names:
        return out
    allowed = [p for p in page_names if can_read_body(classify_page(p, rules))]
    if not allowed:
        return out
    ph = ",".join("?" for _ in allowed)
    try:
        rows = conn.execute(
            f"""
            SELECT DISTINCT s.source_page, k.knowledge_id, k.title, k.kind, k.status, k.revision,
                   k.conditions_json, k.exceptions_json
            FROM knowledge_sources s
            JOIN knowledge_items k ON k.knowledge_id = s.knowledge_id
            WHERE s.graph_id = ? AND s.source_page IN ({ph}) AND k.status IN ('active', 'candidate', 'stale')
            ORDER BY k.updated_at DESC, k.knowledge_id ASC
            """,
            (graph_id, *allowed),
        ).fetchall()
    except sqlite3.OperationalError:
        return out

    stale_pages: set[str] = set()
    try:
        for (sp_st,) in conn.execute(
            f"SELECT page FROM catalog_state WHERE graph_id = ? AND page IN ({ph}) AND status = 'stale'",
            (graph_id, *allowed),
        ).fetchall():
            stale_pages.add(str(sp_st))
    except sqlite3.OperationalError:
        stale_pages = set()

    vis_cache: dict[str, bool] = {}
    for sp, kid, title, kind, status, rev, cond_j, exc_j in rows:
        kid_s = str(kid)
        if kid_s not in vis_cache:
            ok_v, _, _ = check_knowledge_visibility(
                conn,
                graph_id,
                kid_s,
                knowledge_dir=knowledge_dir,
                effective_rules=rules,
                require_fresh_sources=False,
                allow_superseded=False,
                allow_stale_status=True,
            )
            vis_cache[kid_s] = ok_v
        if not vis_cache[kid_s]:
            continue
        conds = json.loads(cond_j or "[]") if isinstance(cond_j, str) else []
        excs = json.loads(exc_j or "[]") if isinstance(exc_j, str) else []
        sp_s = str(sp)
        rec: dict[str, object] = {
            "id": kid_s[:8],
            "full_id": kid_s,
            "title": str(title),
            "kind": str(kind),
            "status": str(status),
            "rev": int(rev or 1),
            "cond_count": len(conds),
            "exc_count": len(excs),
        }
        if sp_s in stale_pages:
            rec["source_stale"] = True
        out.setdefault(sp_s, []).append(rec)
    return out


def _compute_incremental_blocks(
    raw: str,
    prev_entry: dict[str, object] | None,
) -> tuple[str, list[dict[str, object]], int, list[list[str]]]:
    """Compute minimal changed blocks vs hash-only cache, with safe full fallback.

    Returns `(diff_mode, blocks_to_return, removed_count, new_hash_list)`.
    """
    cur_blocks = split_markdown_blocks(raw)
    new_hashes = [[b.anchor, b.sha12] for b in cur_blocks]
    if not prev_entry or not isinstance(prev_entry.get("block_hashes"), list):
        return "first_read", [], 0, new_hashes
    prev_list = prev_entry["block_hashes"]
    if len(prev_list) < 3 or len(cur_blocks) < 3:
        return "full_fallback", [], 0, new_hashes
    prev_map: dict[str, str] = {}
    for pair in prev_list:
        if isinstance(pair, list) and len(pair) == 2:
            prev_map[str(pair[0])] = str(pair[1])
    if not prev_map:
        return "full_fallback", [], 0, new_hashes

    matched_anchors = sum(1 for b in cur_blocks if b.anchor in prev_map)
    if matched_anchors * 2 < len(prev_map):
        # Major reorder or anchor shift -> honest full fallback!
        return "full_fallback", [], 0, new_hashes

    changed = [b for b in cur_blocks if prev_map.get(b.anchor) != b.sha12]
    removed = sum(1 for a in prev_map if all(b.anchor != a for b in cur_blocks))
    if len(changed) == 0 and removed == 0:
        return "unchanged_skip", [], 0, new_hashes
    if len(changed) * 10 > len(cur_blocks) * 4:
        # >40% blocks changed -> full fallback is cleaner and safer than huge diff!
        return "full_fallback", [], removed, new_hashes

    # Attach heading context so changed blocks stay self-contained
    out_blocks: list[dict[str, object]] = []
    for b in changed:
        item: dict[str, object] = {
            "line_range": f"{b.start_line}-{b.end_line}",
            "text": b.text,
        }
        if b.heading_path:
            item["heading"] = b.heading_path
        if b.anchor.startswith("id:"):
            item["block_id"] = b.anchor[3:]
        item["change"] = "modified" if b.anchor in prev_map else "added"
        out_blocks.append(item)
    return "focused_blocks", out_blocks, removed, new_hashes


def _filter_focused_blocks(raw: str, query: str) -> list[dict[str, object]]:
    """Select blocks matching query terms (case-insensitive) plus heading context."""
    terms = [t.casefold() for t in re.split(r"[\s,，;；/]+", (query or "").strip()) if len(t) >= 2]
    if not terms:
        return []
    blocks = split_markdown_blocks(raw)
    hits: list[dict[str, object]] = []
    for b in blocks:
        low = (b.heading_path + "\n" + b.text).casefold()
        if any(t in low for t in terms):
            item: dict[str, object] = {"line_range": f"{b.start_line}-{b.end_line}", "text": b.text}
            if b.heading_path:
                item["heading"] = b.heading_path
            if b.anchor.startswith("id:"):
                item["block_id"] = b.anchor[3:]
            hits.append(item)
    return hits


def _parse_cursor(cursor: str | None) -> tuple[int, int]:
    if not cursor:
        return 0, 0
    parts = str(cursor).split(":", 1)
    try:
        pidx = max(0, int(parts[0]))
        coff = max(0, int(parts[1])) if len(parts) > 1 else 0
        return pidx, coff
    except ValueError:
        return 0, 0


_SENSITIVE_NEG_RE = re.compile(r"(?:\b(?:not|never|no|avoid|don't|do\s+not|cannot|forbidden|stop|disable|false|wrong)\b|不要|禁止|不得|不能|切勿|严禁|勿|并非|不是|避免|取消|失效|反转|纠错|纠正|错误|改判)", re.IGNORECASE)
_SENSITIVE_COND_RE = re.compile(r"(?:\b(?:if|unless|except|only\s+if|when|until|otherwise|however|but|instead|after|before)\b|如果|除非|否则|仅当|只有|前提|条件|例外|反例|但是|然而|改为|改成|变为|变成)", re.IGNORECASE)
_SENSITIVE_NUM_DATE_RE = re.compile(r"(?:\d{4}[-/年.]\d{1,2}[-/月.]\d{1,2}|\d+(?:\.\d+)?\s*(?:%|cm|mm|m|kg|g|mg|ml|l|ms|s|sec|min|h|hr|hours?|days?|weeks?|months?|years?|℃|°C|px|MB|GB|KB|天|小时|分钟|秒|周|月|年|度|厘米|毫米|克|毫升|倍)|(?<!\w)\d+(?:\.\d+)?(?!\w))", re.IGNORECASE)


def _detect_sensitive_edit_signals(text: str) -> list[str]:
    signals: list[str] = []
    if _SENSITIVE_NEG_RE.search(text):
        signals.append("negation_or_correction")
    if _SENSITIVE_COND_RE.search(text):
        signals.append("condition_or_exception")
    if _SENSITIVE_NUM_DATE_RE.search(text):
        signals.append("number_unit_or_date")
    return signals


def _extract_ref_usage_context(raw: str, bid_key: str) -> str:
    """Extract a concise parent/line context snippet where `((bid_key))` is referenced."""
    lines = raw.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    needle = f"(({bid_key}))"
    for idx, ln in enumerate(lines):
        if needle in ln.casefold():
            cur_ind = len(ln[: len(ln) - len(ln.lstrip(" \t"))].expandtabs(2))
            parent_line = ""
            for pidx in range(idx - 1, -1, -1):
                pl = lines[pidx]
                if not pl.strip():
                    continue
                p_ind = len(pl[: len(pl) - len(pl.lstrip(" \t"))].expandtabs(2))
                if p_ind < cur_ind:
                    parent_line = pl.strip()[:80]
                    break
            cur_clean = ln.strip()[:80]
            if parent_line and cur_clean == f"- {needle}" or cur_clean == needle:
                return parent_line
            if parent_line:
                return f"{parent_line} -> {cur_clean}"[:120]
            return cur_clean
    return ""


def _goal_hash(goal: str, query: str) -> str:
    norm = re.sub(r"\s+", " ", (goal or query or "").strip().casefold())
    return _sha12(norm) if norm else ""


def prepare_research_batch(
    paths: StoragePaths,
    graph_dir: Path,
    graph_id: str,
    requested_pages: list[str],
    rules: ScopeRules,
    page_index: PageIndex,
    *,
    mode: str = "deep",
    query: str = "",
    goal: str = "",
    force_full: bool = False,
    coverage_status_only: bool = False,
    expand: bool = False,
    resolve_aliases: bool = False,
    discover_depth: int = 0,
    max_pages: int = 20,
    max_chars: int = 0,
    cursor: str | None = None,
    compact: bool = True,
    read_only: bool = False,
    policy: RelationIndexPolicy | None = None,
) -> dict[str, object]:
    """Unified batch research material prep with dedup, coverage, image status & budget cursor."""
    ro_conn: sqlite3.Connection | None = None
    rel_conn: sqlite3.Connection | None = None
    if paths.state_db.exists():
        try:
            ro_conn = sqlite3.connect(f"{paths.state_db.resolve().as_uri()}?mode=ro", uri=True)
        except sqlite3.Error:
            ro_conn = None
    if resolve_aliases:
        rel_db_p = relation_db_path(paths, graph_id)
        if rel_db_p.is_file():
            rel_conn = open_relation_db(rel_db_p, readonly=True)

    try:
        coverage_cache = load_read_coverage(paths, graph_id)
        cov_dirty = False
        # Prune revoked/excluded/deleted keys immediately so coverage cache stays clean!
        revoked_cov_keys = [k for k in list(coverage_cache.keys()) if not can_read_body(classify_page(k, rules))]
        if revoked_cov_keys:
            for rk in revoked_cov_keys:
                coverage_cache.pop(rk, None)
            cov_dirty = True
        cur_goal_hash = _goal_hash(goal, query)

        # Step 1: Resolve aliases / deduplicate canonical pages (strictly respecting permissions!)
        canonical_order: list[str] = []
        aliases_by_canonical: dict[str, list[str]] = {}
        alias_resolution_notes: dict[str, list[dict[str, object]]] = {}
        denied_or_special: dict[str, dict[str, object]] = {}

        def _register_target(raw_name: str, *, origin: str = "requested") -> str | None:
            name = (raw_name or "").strip()
            if not name:
                return None
            state = classify_page(name, rules)
            if state == "exclude":
                denied_or_special[name] = {"ok": False, "status": "denied", "page": name, "scope_state": "exclude", "completeness": "restricted", "body_allowed": False}
                return None
            canon = name
            p_path, p_err = page_index.resolve(name)
            if p_err == "not_found" and resolve_aliases and rel_conn is not None:
                rel_res = resolve_target_in_index(
                    rel_conn,
                    name,
                    rules,
                    preferred_pages=policy.preferred_pages if policy else None,
                    policy=policy,
                )
                if isinstance(rel_res, dict) and rel_res.get("resolution") == "alias_unique":
                    matches = rel_res.get("matches") or []
                    if matches:
                        cand_key = str(matches[0].get("page_key") or "")
                        if cand_key:
                            c_state = classify_page(cand_key, rules)
                            if c_state == "exclude":
                                denied_or_special[name] = {"ok": False, "status": "denied", "page": name, "scope_state": "exclude", "completeness": "restricted", "body_allowed": False}
                                return None
                            canon = cand_key
                            note_item: dict[str, object] = {
                                "resolved_from": name,
                                "match_basis": matches[0].get("match_basis", "alias_unique"),
                                "body_allowed": can_read_body(c_state),
                            }
                            existing_notes = alias_resolution_notes.setdefault(canon, [])
                            if not any(n.get("resolved_from") == name for n in existing_notes):
                                existing_notes.append(note_item)
                            if not can_read_body(c_state):
                                denied_or_special[name] = {
                                    "ok": False,
                                    "status": "denied",
                                    "page": name,
                                    "resolved_page": canon,
                                    "scope_state": c_state,
                                    "completeness": "restricted",
                                    "body_allowed": False,
                                }
                                return None
            if canon not in aliases_by_canonical:
                canonical_order.append(canon)
                aliases_by_canonical[canon] = []
            if name != canon and name not in aliases_by_canonical[canon]:
                aliases_by_canonical[canon].append(name)
            return canon

        for rp in requested_pages:
            _register_target(rp, origin="requested")

        # Optional bounded multi-hop authorized discovery (fence/comment masked, capped at max_pages, zero cycles)
        discovered_extra: list[str] = []
        if discover_depth > 0 and len(canonical_order) < max_pages:
            from collections import deque as _deque
            from .md_parse import parse_document
            disc_q: _deque[tuple[str, int]] = _deque((sp, 0) for sp in list(canonical_order))
            disc_seen: set[str] = set(canonical_order)
            while disc_q and len(canonical_order) < max_pages:
                sp, sp_d = disc_q.popleft()
                if sp_d >= discover_depth:
                    continue
                sp_state = classify_page(sp, rules)
                if not can_read_body(sp_state):
                    continue
                sp_path, sp_err = page_index.resolve(sp)
                if sp_err or sp_path is None or not sp_path.is_file():
                    continue
                try:
                    raw_s = sp_path.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    continue
                parsed_s = parse_document(raw_s, is_journal=False)
                cand_targets: list[str] = []
                for ref in parsed_s.refs:
                    if ref.ref_kind in ("wikilink", "page_embed"):
                        t = (ref.raw_target or "").strip()
                        if t:
                            cand_targets.append(t)
                    elif ref.ref_kind in ("block_ref", "block_embed") and ro_conn is not None:
                        bid_r = (ref.raw_target or "").strip().lower()
                        if bid_r:
                            for (bp,) in ro_conn.execute(
                                "SELECT DISTINCT page FROM block_index WHERE graph_id = ? AND lower(block_id) = ?",
                                (graph_id, bid_r),
                            ).fetchall():
                                cand_targets.append(str(bp))
                for t in cand_targets:
                    if not t or t in aliases_by_canonical or len(canonical_order) >= max_pages:
                        continue
                    t_state = classify_page(t, rules)
                    if can_read_body(t_state):
                        before_len = len(canonical_order)
                        added_canon = _register_target(t, origin=f"{sp_d + 1}hop:{sp}")
                        if added_canon and len(canonical_order) > before_len:
                            discovered_extra.append(added_canon)
                        if added_canon and added_canon not in disc_seen:
                            disc_seen.add(added_canon)
                            disc_q.append((added_canon, sp_d + 1))

        # Fetch existing knowledge map ONCE for all authorized canonical pages
        existing_k = _collect_existing_knowledge(ro_conn, graph_id, canonical_order, rules, paths.knowledge_dir)

        start_idx, start_char_off = _parse_cursor(cursor)
        chars_used = 0
        results: list[dict[str, object]] = []
        # Optional coverage-status-only view (zero body dump, safe read-only introspection)
        if coverage_status_only:
            cov_rows = []
            for pname in canonical_order:
                pstate = classify_page(pname, rules)
                if not can_read_body(pstate):
                    cov_rows.append({"page": pname, "status": "denied", "body_allowed": False})
                    continue
                ce = coverage_cache.get(pname)
                ex_k_p = existing_k.get(pname, [])
                row_c: dict[str, object] = {
                    "page": pname,
                    "cached": bool(ce),
                    "complete": bool(ce.get("complete")) if ce else False,
                    "refs_complete": bool(ce.get("refs_complete", True)) if ce else False,
                    "last_mode": ce.get("last_mode") if ce else None,
                    "updated_at": ce.get("updated_at") if ce else None,
                    "existing_knowledge_count": len(ex_k_p),
                }
                cov_rows.append({k: v for k, v in row_c.items() if v is not None})
            return {
                "ok": True,
                "mode": "coverage_status",
                "graph_id": graph_id,
                "count": len(cov_rows),
                "pages": cov_rows,
            }

        # Start emitting results
        if start_idx == 0:
            for d_entry in denied_or_special.values():
                results.append(d_entry)

        # Shared block store for `--expand` deduplication across the entire batch!
        shared_blocks: dict[str, dict[str, object]] = {}
        shared_block_pages: dict[str, str] = {}
        block_cache_by_page: dict[str, dict[str, object]] = {}
        raw_cache_by_page: dict[str, str] = {}
        pending_cov_updates: dict[str, dict[str, object]] = {}
        emitted_authorized = False
        shared_blocks_truncated = False
        unexpanded_refs: list[str] = []
        omitted_pages: list[str] = []
        next_cursor: str | None = None
        has_more = False
        coverage_summary = {
            "requested": len(requested_pages),
            "deduped_unique": len(canonical_order),
            "aliases_collapsed": sum(len(v) for v in aliases_by_canonical.values()),
            "discovered_1hop": len(discovered_extra),
            "returned_full": 0,
            "returned_partial": 0,
            "returned_focused": 0,
            "returned_outline": 0,
            "skipped_unchanged": 0,
            "denied_or_error": len(denied_or_special),
            "unread_images": 0,
            "verified_images": 0,
            "changed_images": 0,
            "with_existing_knowledge": 0,
            "omitted_due_to_budget": 0,
        }

        for idx in range(start_idx, len(canonical_order)):
            pname = canonical_order[idx]
            pstate = classify_page(pname, rules)
            if not can_read_body(pstate):
                entry_d: dict[str, object] = {"page": pname, "ok": False, "status": "denied", "scope_state": pstate, "completeness": "restricted", "body_allowed": False}
                if compact:
                    entry_d = {k: v for k, v in entry_d.items() if v is not None}
                results.append(entry_d)
                coverage_summary["denied_or_error"] += 1
                continue

            p_path, p_err = page_index.resolve(pname)
            if p_err == "ambiguous":
                results.append({
                    "page": pname,
                    "ok": False,
                    "status": "ambiguous",
                    "candidates": [str(p.relative_to(graph_dir.resolve())).replace("\\", "/") for p in page_index.collisions.get(pname, [])],
                })
                coverage_summary["denied_or_error"] += 1
                continue
            if p_err is not None or p_path is None or not p_path.is_file():
                nf: dict[str, object] = {"page": pname, "ok": False, "status": "not_found"}
                rh_nf = build_read_relation_hints(paths, graph_id, pname, rules, policy=policy)
                if rh_nf:
                    nf["relation_hints"] = rh_nf
                results.append(nf)
                coverage_summary["denied_or_error"] += 1
                continue

            try:
                raw = p_path.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n")
            except (OSError, UnicodeDecodeError) as exc:
                results.append({"page": pname, "ok": False, "status": "read_failed", "error": type(exc).__name__})
                coverage_summary["denied_or_error"] += 1
                continue

            pfp = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
            raw_cache_by_page[pname] = raw
            imgs = _check_page_images(ro_conn, graph_dir, graph_id, pname, p_path, raw, rules)
            for im in imgs:
                st_im = str(im.get("status") or "")
                if st_im == "verified_unchanged":
                    coverage_summary["verified_images"] += 1
                elif st_im == "changed_recheck":
                    coverage_summary["changed_images"] += 1
                elif st_im in ("unverified", "missing"):
                    coverage_summary["unread_images"] += 1

            ex_k = existing_k.get(pname, [])
            if ex_k:
                coverage_summary["with_existing_knowledge"] += 1

            entry: dict[str, object] = {
                "page": pname,
                "fp": pfp,
                "chars": len(raw),
            }
            if not compact:
                entry["ok"] = True
                entry["status"] = "ok"
                entry["scope_state"] = pstate
                entry["rel_path"] = page_index.rel_paths.get(pname)
            elif pstate != "progressive":
                entry["scope"] = pstate
            if aliases_by_canonical.get(pname):
                entry["also_requested_as"] = aliases_by_canonical[pname]
            if pname in alias_resolution_notes:
                notes_list = alias_resolution_notes[pname]
                entry["alias_resolved"] = notes_list[0] if len(notes_list) == 1 else notes_list
            if imgs:
                entry["image_status"] = imgs
            if ex_k:
                entry["existing_knowledge"] = [{k: v for k, v in it.items() if k != "full_id"} for it in ex_k]

            rh = build_read_relation_hints(paths, graph_id, pname, rules, policy=policy)
            if rh and (
                not compact
                or rh.get("is_empty")
                or rh.get("is_stub")
                or rh.get("has_alias_owners")
                or rh.get("has_group_peers")
                or rh.get("has_backlinks")
                or rh.get("has_tagged_blocks")
                or rh.get("ambiguous")
                or rh.get("related_unread_count")
            ):
                entry["relation_hints"] = rh

            # Mode handling
            prev_cov = coverage_cache.get(pname)
            if mode == "overview":
                outline_obj = extract_outline_summary(raw)
                outline_sz = len(json.dumps(outline_obj, ensure_ascii=False))
                if max_chars > 0 and emitted_authorized and chars_used + outline_sz > max_chars:
                    omitted_pages.extend(canonical_order[idx:])
                    has_more = True
                    next_cursor = f"{idx}:0"
                    break
                entry["completeness"] = "outline_only"
                entry["outline"] = outline_obj
                chars_used += outline_sz
                emitted_authorized = True
                coverage_summary["returned_outline"] += 1
                if not read_only and prev_cov is None:
                    pending_cov_updates[pname] = {"primary_fp": pfp, "last_mode": "overview", "complete": False, "refs_complete": False, "updated_at": _now_iso()}
                results.append(entry)
                continue

            if mode == "incremental" and not force_full:
                can_skip_refs = (not expand) or bool(prev_cov.get("refs_complete", True) if prev_cov else False)
                prev_goal_h = str(prev_cov.get("goal_hash") or "") if prev_cov else ""
                goal_changed = bool(cur_goal_hash and cur_goal_hash != prev_goal_h)
                if prev_cov and prev_cov.get("primary_fp") == pfp and prev_cov.get("complete") and can_skip_refs and not goal_changed:
                    entry["completeness"] = "unchanged_skip"
                    if not ex_k:
                        entry["skip_warning"] = "cached_prior_read_no_distilled_knowledge_use_force_full_if_new_window"
                    elif cur_goal_hash:
                        entry["skip_basis"] = "same_fp_and_goal"
                    emitted_authorized = True
                    coverage_summary["skipped_unchanged"] += 1
                    results.append(entry)
                    continue
                if goal_changed:
                    # Research goal changed -> re-read full text for the new lens!
                    entry["diff_mode"] = "goal_changed_reread"
                else:
                    diff_mode, diff_blocks, removed_cnt, new_hashes = _compute_incremental_blocks(raw, prev_cov)
                    if diff_mode == "unchanged_skip" and can_skip_refs:
                        entry["completeness"] = "unchanged_skip"
                        if not ex_k:
                            entry["skip_warning"] = "cached_prior_read_no_distilled_knowledge_use_force_full_if_new_window"
                        emitted_authorized = True
                        coverage_summary["skipped_unchanged"] += 1
                        if not read_only:
                            pending_cov_updates[pname] = {"primary_fp": pfp, "last_mode": "incremental", "complete": True, "refs_complete": True, "goal_hash": cur_goal_hash, "block_hashes": new_hashes, "updated_at": _now_iso()}
                        results.append(entry)
                        continue
                    if diff_mode == "focused_blocks":
                        payload_txt = json.dumps(diff_blocks, ensure_ascii=False)
                        if max_chars > 0 and emitted_authorized and chars_used + len(payload_txt) > max_chars:
                            omitted_pages.extend(canonical_order[idx:])
                            has_more = True
                            next_cursor = f"{idx}:0"
                            break
                        entry["completeness"] = "incremental_diff"
                        entry["diff_mode"] = "focused_blocks"
                        entry["removed_blocks"] = removed_cnt
                        entry["changed_blocks"] = diff_blocks
                        # Surface sensitive edit signals & image-text re-verification reminders!
                        joined_changed = "\n".join(str(b.get("text") or "") for b in diff_blocks)
                        sig_list = _detect_sensitive_edit_signals(joined_changed)
                        if ex_k or sig_list:
                            entry["recheck_required"] = True
                            if sig_list:
                                entry["sensitive_signals"] = sig_list
                        if imgs and any(im.get("status") == "verified_unchanged" for im in imgs):
                            entry["reverify_image_relation"] = True
                            entry["image_relation_note"] = "image_file_unchanged_but_page_text_changed_reverify_caption_and_target_object"
                        chars_used += len(payload_txt)
                        emitted_authorized = True
                        coverage_summary["returned_focused"] += 1
                        if not read_only:
                            pending_cov_updates[pname] = {"primary_fp": pfp, "last_mode": "incremental", "complete": True, "refs_complete": True, "goal_hash": cur_goal_hash, "block_hashes": new_hashes, "updated_at": _now_iso()}
                        results.append(entry)
                        continue
                    # Else fall through to full body (`first_read` or `full_fallback`)!
                    entry["diff_mode"] = diff_mode if diff_mode != "unchanged_skip" else "refs_retry_full"
                    if imgs and any(im.get("status") == "verified_unchanged" for im in imgs) and diff_mode == "full_fallback":
                        entry["reverify_image_relation"] = True
                        entry["image_relation_note"] = "image_file_unchanged_but_page_text_changed_reverify_caption_and_target_object"

            if mode == "focused" and query:
                f_blocks = _filter_focused_blocks(raw, query)
                if f_blocks:
                    payload_txt = json.dumps(f_blocks, ensure_ascii=False)
                    if max_chars > 0 and emitted_authorized and chars_used + len(payload_txt) > max_chars:
                        omitted_pages.extend(canonical_order[idx:])
                        has_more = True
                        next_cursor = f"{idx}:0"
                        break
                    entry["completeness"] = "focused_sections"
                    entry["matched_blocks"] = f_blocks
                    chars_used += len(payload_txt)
                    emitted_authorized = True
                    coverage_summary["returned_focused"] += 1
                    results.append(entry)
                    continue
                entry["focus_fallback"] = "no_exact_term_match_returned_outline"
                entry["completeness"] = "outline_only"
                out_sum = extract_outline_summary(raw)
                if not out_sum:
                    out_sum = [
                        {"line": li, "text": ln_t.strip()[:120]}
                        for li, ln_t in enumerate(raw.splitlines(), 1)
                        if _HEADING_RE.match(ln_t)
                    ][:20]
                entry["outline"] = out_sum
                emitted_authorized = True
                coverage_summary["returned_outline"] += 1
                results.append(entry)
                continue

            # Deep (or incremental full_fallback / first_read) with boundary-safe budget pagination!
            cur_off = start_char_off if idx == start_idx else 0
            remaining_budget = max(0, max_chars - chars_used) if max_chars > 0 else 0
            if max_chars > 0 and emitted_authorized and remaining_budget < 200:
                omitted_pages.extend(canonical_order[idx:])
                has_more = True
                next_cursor = f"{idx}:{cur_off}"
                break
            chunk_text, next_off, chunk_more, split_mid = slice_markdown_boundary_safe_info(raw, offset=cur_off, limit_chars=remaining_budget)
            entry["text"] = chunk_text
            chars_used += len(chunk_text)
            emitted_authorized = True
            if chunk_more:
                entry["completeness"] = "partial_chunk"
                ch_obj: dict[str, object] = {"offset": cur_off, "next_offset": next_off, "total_chars": len(raw), "has_more": True}
                if split_mid:
                    ch_obj["split_mid_block"] = True
                entry["chunk"] = ch_obj
                coverage_summary["returned_partial"] += 1
                omitted_pages.extend(canonical_order[idx + 1 :])
                has_more = True
                next_cursor = f"{idx}:{next_off}"
                results.append(entry)
                break
            entry["completeness"] = "primary_only"
            coverage_summary["returned_full"] += 1
            if not read_only and cur_off == 0:
                new_h = [[b.anchor, b.sha12] for b in split_markdown_blocks(raw)]
                pending_cov_updates[pname] = {"primary_fp": pfp, "last_mode": mode, "complete": True, "refs_complete": True, "goal_hash": cur_goal_hash, "block_hashes": new_h, "updated_at": _now_iso()}
            results.append(entry)

        # Shared block expansion deduplication (`--expand`)
        if expand and results:
            needed_bids: dict[str, list[str]] = {}
            for r_ent in results:
                pg = str(r_ent.get("page") or "")
                txt_src = str(r_ent.get("text") or "")
                if not txt_src and isinstance(r_ent.get("changed_blocks"), list):
                    txt_src = "\n".join(str(b.get("text") or "") for b in r_ent["changed_blocks"])
                if not txt_src and isinstance(r_ent.get("matched_blocks"), list):
                    txt_src = "\n".join(str(b.get("text") or "") for b in r_ent["matched_blocks"])
                if not txt_src:
                    continue
                for bid in set(REF_RE.findall(txt_src)) | set(BLOCK_EMBED_RE.findall(txt_src)):
                    bkey = bid.casefold()
                    needed_bids.setdefault(bkey, [])
                    if pg not in needed_bids[bkey]:
                        needed_bids[bkey].append(pg)

            # First parse blocks from already-loaded authorized pages (casefolded keys!)
            for pg, rtxt in raw_cache_by_page.items():
                p_blks, _ = parse_markdown_outline(pg, rtxt)
                norm_blks = {str(k).casefold(): v for k, v in p_blks.items()}
                block_cache_by_page[pg] = norm_blks
                for bkey in norm_blks:
                    shared_block_pages[bkey] = pg

            # Resolve missing UUIDs via state.db block_index (permission-checked, casefolded!)
            missing_bids = {bkey for bkey in needed_bids if bkey not in shared_block_pages}
            if missing_bids and ro_conn is not None:
                for tpage in sorted(lookup_block_pages(ro_conn, graph_id, missing_bids)):
                    if not can_read_body(classify_page(tpage, rules)):
                        continue
                    tp_path, tp_err = page_index.resolve(tpage)
                    if tp_err or tp_path is None or not tp_path.is_file():
                        continue
                    try:
                        traw = tp_path.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n")
                    except (OSError, UnicodeDecodeError):
                        continue
                    p_blks, _ = parse_markdown_outline(tpage, traw)
                    norm_blks = {str(k).casefold(): v for k, v in p_blks.items()}
                    block_cache_by_page[tpage] = norm_blks
                    for bkey in norm_blks:
                        shared_block_pages[bkey] = tpage

            sb_budget_left = max(0, max_chars - chars_used) if max_chars > 0 else 0
            for bkey, used_by in sorted(needed_bids.items()):
                owner_pg = shared_block_pages.get(bkey)
                if not owner_pg:
                    unexpanded_refs.append(bkey)
                    continue
                bobj = block_cache_by_page.get(owner_pg, {}).get(bkey)
                if hasattr(bobj, "subtree_text"):
                    b_text = bobj.subtree_text()
                else:
                    b_text = getattr(bobj, "text", None) or str(bobj)
                b_clean = b_text.strip()
                if max_chars > 0 and len(b_clean) > sb_budget_left:
                    unexpanded_refs.append(bkey)
                    shared_blocks_truncated = True
                    continue
                sb_budget_left = max(0, sb_budget_left - len(b_clean))
                usage_ctxs: dict[str, str] = {}
                for upg in used_by:
                    uraw = raw_cache_by_page.get(upg, "")
                    if uraw:
                        uctx = _extract_ref_usage_context(uraw, bkey)
                        if uctx:
                            usage_ctxs[upg] = uctx
                sb_entry: dict[str, object] = {
                    "page": owner_pg,
                    "text": b_clean,
                    "used_by": used_by,
                }
                if usage_ctxs:
                    sb_entry["usage_contexts"] = usage_ctxs
                shared_blocks[bkey] = sb_entry
            # Annotate completeness AND refs_complete for pages whose expanded refs had unresolved/budget-skipped entries
            if unexpanded_refs:
                unexp_set = set(unexpanded_refs)
                for r_ent in results:
                    pg = str(r_ent.get("page") or "")
                    txt_src = str(r_ent.get("text") or "")
                    if not txt_src and isinstance(r_ent.get("changed_blocks"), list):
                        txt_src = "\n".join(str(b.get("text") or "") for b in r_ent["changed_blocks"])
                    if not txt_src and isinstance(r_ent.get("matched_blocks"), list):
                        txt_src = "\n".join(str(b.get("text") or "") for b in r_ent["matched_blocks"])
                    if txt_src and any(b in txt_src.casefold() for b in unexp_set):
                        if r_ent.get("completeness") in ("primary_only", "incremental_diff", "focused_sections"):
                            r_ent["completeness"] = "partial_refs"
                        if pg in pending_cov_updates:
                            pending_cov_updates[pg]["refs_complete"] = False

        if pending_cov_updates and not read_only:
            for pg, upd in pending_cov_updates.items():
                coverage_cache[pg] = upd
            cov_dirty = True

        if cov_dirty and not read_only:
            try:
                save_read_coverage(paths, graph_id, coverage_cache, rules)
            except OSError:
                pass

        coverage_summary["omitted_due_to_budget"] = len(omitted_pages)
        out: dict[str, object] = {
            "ok": True,
            "mode": mode,
            "graph_id": graph_id,
            "defaults": {"ok": True, "status": "ok", "scope": "progressive"} if compact else None,
            "coverage": coverage_summary,
            "results": results,
        }
        if not compact:
            out["count"] = len(results)
        # Build compact `evidence_pack` summary strictly for pages returned in THIS chunk!
        ep_corrections: list[dict[str, object]] = []
        ep_judgments: list[dict[str, object]] = []
        ep_stale: list[dict[str, object]] = []
        seen_ep_ids: set[str] = set()
        emitted_page_names = {str(r.get("page") or "") for r in results if r.get("page")}
        for sp_k, items_k in existing_k.items():
            if sp_k not in emitted_page_names:
                continue
            for it_k in items_k:
                fid = str(it_k.get("full_id") or it_k.get("id") or "")
                if fid in seen_ep_ids:
                    continue
                seen_ep_ids.add(fid)
                if it_k.get("kind") == "manual_correction":
                    mc_entry: dict[str, object] = {"id": it_k.get("id"), "title": it_k.get("title"), "rev": it_k.get("rev")}
                    if it_k.get("status") == "stale":
                        mc_entry["status"] = "stale"
                    if it_k.get("source_stale"):
                        mc_entry["source_stale"] = True
                    ep_corrections.append(mc_entry)
                elif it_k.get("status") == "stale" or it_k.get("source_stale"):
                    st_entry: dict[str, object] = {"id": it_k.get("id"), "title": it_k.get("title"), "page": sp_k}
                    if it_k.get("status") == "stale":
                        st_entry["status"] = "stale"
                    if it_k.get("source_stale"):
                        st_entry["source_stale"] = True
                    ep_stale.append(st_entry)
                else:
                    ep_judgments.append({"id": it_k.get("id"), "title": it_k.get("title"), "kind": it_k.get("kind"), "status": it_k.get("status"), "rev": it_k.get("rev"), "cond_count": it_k.get("cond_count", 0), "exc_count": it_k.get("exc_count", 0)})

        if shared_blocks:
            out["shared_blocks"] = shared_blocks
        if ep_corrections or ep_judgments or ep_stale:
            ep_obj: dict[str, object] = {}
            if ep_corrections:
                ep_obj["manual_corrections"] = ep_corrections
            if ep_judgments:
                ep_obj["existing_items"] = ep_judgments[:20]
                if len(ep_judgments) > 20:
                    ep_obj["existing_items_total"] = len(ep_judgments)
                    ep_obj["existing_items_truncated"] = True
            if ep_stale:
                ep_obj["stale_items"] = ep_stale
            out["evidence_pack"] = ep_obj
        if shared_blocks_truncated:
            out["shared_blocks_truncated"] = True
        if unexpanded_refs:
            out["unexpanded_refs"] = sorted(set(unexpanded_refs))
        if has_more:
            out["has_more"] = True
            out["next_cursor"] = next_cursor
            out["omitted_pages"] = omitted_pages
        if discovered_extra:
            out["discovered_1hop_pages"] = discovered_extra
        return {k: v for k, v in out.items() if v is not None}
    finally:
        if ro_conn is not None:
            ro_conn.close()
        if rel_conn is not None:
            rel_conn.close()
