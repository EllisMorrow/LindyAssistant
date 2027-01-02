"""Read-only, relevance-driven deep study frontier & completeness checker (v0.12.0).

Design invariants:
- Pure Python 3.10+ stdlib; ZERO new dependencies, ZERO DB schema bump (stays on schema v11).
- Strictly read-only: NEVER writes DB, caches, checkpoints, or configs; NEVER initializes missing stores.
- Universal & editor-neutral: zero hardcoded domain terms, emojis, page names, or user habits.
  - With `relation_index`: uses all 4 facets (inline `[[subpage]]`/`page_embed`, block ref/embed,
    backlinks + `#tag` refs, and opt-in bounded unlinked mentions).
  - Without `relation_index` (plain Markdown / folder vaults): falls back cleanly to file/directory
    siblings, headings, and token overlap.
  - Dialogue knowledge (`__dialogue__`): integrated via topic/goal match & `concept_links` so
    oral principles, cases, and manual corrections participate in depth & gap checks.
- Strict live permission ceiling: `exclude` and `catalog_only` are filtered BEFORE scoring,
  counting, traversal, or output (zero side-channel leaks).
- Honest boundaries: NEVER conflates reading, counts, or frontier exhaustion with mastery.
  Always reports `understanding: "unverified_by_program"`.
"""
from __future__ import annotations

import json
import math
import re
import sqlite3
from collections import deque
from pathlib import Path
from typing import Any

from .admission import is_reparse_or_symlink_stat
from .checkpoints import show_checkpoint
from .context_links import _load_concept_links_raw, compute_priority_adjustment, load_priority_prefs
from .locator import PageIndex, _is_within_root
from .md_parse import normalize_key, normalize_tag
from .paths import StoragePaths
from .prep import load_read_coverage
from .relation_index import (
    _CompiledRules,
    _is_page_allowed,
    open_relation_db,
    query_unlinked_mentions,
    relation_db_path,
    resolve_target_in_index,
)
from .scope import ScopeRules, can_read_body, classify_page

DEFAULT_MAX_HOPS = 8
DEFAULT_MAX_EXPANSIONS_PER_HUB = 24
DEFAULT_MAX_VISITED = 240
DEFAULT_LIMIT = 8
DEFAULT_MAX_CHARS = 1400
_DIALOGUE_SOURCE = "__dialogue__"
_VALID_STUDY_STAGES = frozenset({
    "discovered",
    "skimmed",
    "partial",
    "deep_read",
    "distilled",
    "verified",
    "stale",
    "paused",
    "unknown_history",
})

_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_TOKEN_RE = re.compile(r"[A-Za-z0-9]{2,}|[\u4e00-\u9fff]{2,}")
_STOP_WORDS = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "have",
    "not", "but", "how", "why", "what", "when", "where", "who", "study", "deep",
    "learn", "about", "into", "using", "based", "note", "notes", "page", "index",
    "学习", "研究", "深入", "系统", "知识", "笔记", "页面", "总结", "整理", "关于",
    "如何", "怎么", "什么", "哪些", "检查", "遗漏", "继续", "之前", "相关", "内容",
})


def _extract_tokens(text: str) -> set[str]:
    if not text:
        return set()
    # Split CamelCase, acronym boundaries (`HTTPClient` -> `HTTP Client`), & underscore/hyphen
    expanded = _CAMEL_RE.sub(" ", text).replace("_", " ").replace("-", " ")
    toks: set[str] = set()
    for m in _TOKEN_RE.findall(expanded.lower()):
        if m in _STOP_WORDS:
            continue
        toks.add(m)
        # Add 2-char CJK bigrams for Chinese phrases without whitespace
        if len(m) >= 3 and any("\u4e00" <= ch <= "\u9fff" for ch in m):
            for i in range(len(m) - 1):
                bg = m[i : i + 2]
                if bg not in _STOP_WORDS:
                    toks.add(bg)
    return toks


def _token_overlap_score(goal_toks: set[str], cand_text: str) -> float:
    if not goal_toks or not cand_text:
        return 0.0
    c_toks = _extract_tokens(cand_text)
    if not c_toks:
        return 0.0
    hit = len(goal_toks & c_toks)
    if hit == 0:
        return 0.0
    # Smoothly bounded [0, 1.0]
    return min(1.0, hit / max(1.0, min(len(goal_toks), 4.0)))


def _adaptive_hub_threshold(rconn: sqlite3.Connection | None, override: int) -> int:
    if override > 0:
        return override
    if rconn is None:
        return 50
    try:
        row = rconn.execute("SELECT COUNT(*) FROM pages").fetchone()
        n = int(row[0]) if row else 0
    except sqlite3.DatabaseError:
        n = 0
    return max(30, min(120, int(math.sqrt(max(1, n)) * 1.1))) if n > 0 else 50


def _is_nav_entry_page(
    page_name: str,
    *,
    out_refs: int,
    block_count: int,
    body_chars: int,
) -> bool:
    """Detect short directory / index / MOC pages that carry high navigation value despite low prose."""
    if out_refs >= 3 and body_chars <= 500:
        return True
    if out_refs >= 2 and block_count <= 12 and body_chars <= 300:
        return True
    low = page_name.lower()
    if out_refs >= 2 and any(k in low for k in ("index", "moc", "目录", "总纲", "索引", "汇总", "导航", "overview")):
        return True
    return False


def _page_stage_and_reasons(
    page_name: str,
    *,
    cov_map: dict[str, dict[str, object]],
    cat_map: dict[str, tuple[str, str, str, str]],
    k_by_page: dict[str, list[dict[str, Any]]],
    ckpt_stages: dict[str, str],
    ckpt_completed: set[str],
    ckpt_fps: dict[str, str],
) -> tuple[str, list[str]]:
    """Classify honest learning stage WITHOUT conflating counts/reading with mastery."""
    reasons: list[str] = []
    cs = cat_map.get(page_name)  # (scope, status, completeness, primary_fp)
    cov = cov_map.get(page_name)
    k_list = k_by_page.get(page_name) or []
    explicit_st = ckpt_stages.get(page_name)

    if cs is not None and cs[1] in ("stale", "read_failed"):
        return "stale", [f"source_{cs[1]}"]
    if page_name in ckpt_fps and cs is not None and cs[3] and ckpt_fps[page_name] not in (cs[3], ""):
        return "stale", ["source_changed_since_checkpoint"]

    has_active = any(k.get("status") == "active" for k in k_list)
    has_partial_ev = bool(k_list) and all(
        str(k.get("evidence_scope") or "") in ("independent_primary_partial_page", "")
        for k in k_list
    )
    missing_cond_exc = bool(k_list) and all(
        not k.get("has_cond") and not k.get("has_exc")
        for k in k_list
    )
    if k_list:
        has_unv_any = any(bool(k.get("has_unv")) for k in k_list)
        read_incomp = bool(cov and not cov.get("complete", False))
        exp_incomp = cs is not None and cs[2] not in ("complete", "")
        if has_partial_ev:
            reasons.append("partial_evidence")
        if missing_cond_exc:
            reasons.append("missing_conditions_or_exc")
        if has_unv_any:
            reasons.append("has_unverified_notes")
        if not has_active:
            reasons.append("candidate_only")
        if read_incomp:
            reasons.append("read_incomplete")
        if exp_incomp:
            reasons.append(f"expansion_{cs[2]}")
        if explicit_st == "verified":
            return "verified", reasons
        # Historical `independent_primary_partial_page` becomes blocking `partial` ONLY when
        # real gaps remain (missing cond/exc, unverified_notes, incomplete read or expansion).
        if has_partial_ev and (missing_cond_exc or has_unv_any or read_incomp or exp_incomp):
            return "partial", reasons
        return "distilled", reasons

    if explicit_st in _VALID_STUDY_STAGES:
        if explicit_st in ("discovered", "skimmed", "partial"):
            reasons.append(f"stage_{explicit_st}")
        return explicit_st, reasons

    if cov:
        last_mode = str(cov.get("last_mode") or "")
        is_complete = bool(cov.get("complete", False))
        refs_ok = bool(cov.get("refs_complete", True))
        if last_mode == "overview":
            return "skimmed", ["overview_only"]
        if not is_complete or not refs_ok:
            return "partial", ["read_incomplete"]
        return "deep_read", ["not_distilled_yet"]

    if page_name in ckpt_completed:
        # Never assume `completed_pages` equals full mastery!
        return "deep_read", ["checkpoint_completed_no_knowledge_item"]

    # Honest unknown vs discovered (never claim unread when coverage record is merely absent!)
    if cs is None:
        return "unknown_history", ["no_catalog_or_coverage_record"]
    return "discovered", ["no_read_record"]


def _safe_json_list(raw: object) -> list[Any]:
    if not isinstance(raw, str) or not raw:
        return []
    try:
        val = json.loads(raw)
        return val if isinstance(val, list) else []
    except json.JSONDecodeError:
        return []


def _load_knowledge_summary_by_page(
    conn: sqlite3.Connection | None,
    graph_id: str,
    rules: ScopeRules | None,
) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]], set[str]]:
    """Single batched read-only summary of authorized knowledge items (note-backed + dialogue).

    Returns `(by_page, dialogue_items, items_with_case_source)`.
    """
    by_page: dict[str, list[dict[str, Any]]] = {}
    dialogue_items: list[dict[str, Any]] = []
    case_source_kids: set[str] = set()
    if conn is None:
        return by_page, dialogue_items, case_source_kids
    try:
        # Check ALL knowledge_sources rows (not just primary) so revoked supporting sources exclude the item!
        all_src_rows = conn.execute(
            "SELECT knowledge_id, source_page, role FROM knowledge_sources WHERE graph_id = ?",
            (graph_id,),
        ).fetchall()
        sources_by_kid: dict[str, list[tuple[str, str]]] = {}
        for sk, sp_r, sr in all_src_rows:
            sources_by_kid.setdefault(str(sk), []).append((str(sp_r or ""), str(sr or "")))
        rows = conn.execute(
            """
            SELECT knowledge_id, topic, title, kind, status, evidence_scope,
                   conditions_json, exceptions_json, unverified_notes_json
            FROM knowledge_items
            WHERE graph_id = ? AND status IN ('active', 'candidate', 'stale')
            """,
            (graph_id,),
        ).fetchall()
    except sqlite3.DatabaseError:
        return by_page, dialogue_items, case_source_kids

    for kid, topic, title, kind, status, ev_scope, cond_j, exc_j, unv_j in rows:
        kid_s = str(kid)
        srcs = sources_by_kid.get(kid_s) or []
        if not srcs:
            # Fail closed on orphan items without an explicit source_page (never treat as __dialogue__!)
            continue
        primary_sp = next((sp for sp, rl in srcs if rl == "primary"), "")
        if not primary_sp:
            continue
        if rules is not None:
            blocked = False
            for sp_chk, _rl in srcs:
                if not sp_chk or sp_chk == _DIALOGUE_SOURCE:
                    continue
                if not can_read_body(classify_page(sp_chk, rules)):
                    blocked = True
                    break
            if blocked:
                continue
        if any(rl == "case" for _sp, rl in srcs):
            case_source_kids.add(kid_s)
        conds = _safe_json_list(cond_j)
        excs = _safe_json_list(exc_j)
        unv = _safe_json_list(unv_j)
        meta = {
            "id": kid_s[:8],
            "full_id": kid_s,
            "topic": str(topic or ""),
            "title": str(title or ""),
            "kind": str(kind or ""),
            "status": str(status or ""),
            "evidence_scope": str(ev_scope or ""),
            "has_cond": bool(conds),
            "has_exc": bool(excs),
            "has_unv": bool(unv),
        }
        if primary_sp == _DIALOGUE_SOURCE:
            dialogue_items.append(meta)
        else:
            by_page.setdefault(primary_sp, []).append(meta)
    return by_page, dialogue_items, case_source_kids


def _perm_allowed_cached(
    rconn: sqlite3.Connection,
    page_key: str,
    compiled_rules: _CompiledRules | None,
    perm_cache: dict[str, bool],
) -> bool:
    if compiled_rules is None:
        return True
    hit = perm_cache.get(page_key)
    if hit is not None:
        return hit
    r = rconn.execute("SELECT stem FROM pages WHERE page_key = ?", (page_key,)).fetchone()
    stem = str(r[0]) if r else page_key
    val = can_read_body(compiled_rules.page_visible(page_key, stem))
    perm_cache[page_key] = val
    return val


def _load_relation_neighbors_for_page(
    rconn: sqlite3.Connection,
    page_name: str,
    rules: ScopeRules | None,
    compiled_rules: _CompiledRules | None,
    hub_thr: int,
    in_deg_cache: dict[str, int],
    perm_cache: dict[str, bool],
) -> tuple[list[tuple[str, str]], dict[str, int]]:
    """Gather authorized 1-hop neighbors across inline links, block refs/embeds, backlinks & tags."""
    out: list[tuple[str, str]] = []
    meta = {"out_refs": 0, "block_count": 0, "body_chars": 0, "is_hub": 0, "sql_truncated": 0}
    try:
        # Fast exact-key lookup avoids expensive alias resolution on every BFS hop in 10k+ page graphs!
        pk = ""
        exact_row = rconn.execute(
            "SELECT page_key FROM pages WHERE page_key = ? LIMIT 1",
            (page_name,),
        ).fetchone()
        if exact_row is not None:
            cand_pk = str(exact_row[0])
            if _perm_allowed_cached(rconn, cand_pk, compiled_rules, perm_cache):
                pk = cand_pk
        else:
            res = resolve_target_in_index(rconn, page_name, rules) if rules is not None else None
            if res and res.get("matches"):
                allowed_m = [m for m in res["matches"] if m.get("body_allowed")]  # type: ignore[union-attr]
                if allowed_m:
                    pk = str(allowed_m[0]["page_key"])
            elif rules is None:
                pr = rconn.execute(
                    "SELECT page_key FROM pages WHERE decoded_name = ? LIMIT 1",
                    (page_name,),
                ).fetchone()
                pk = str(pr[0]) if pr else ""
        if not pk:
            # v0.13.0: Support unmaterialized virtual concept pages via authorized `refs.target_norm` backlinks.
            # Never reveal backlinks for explicitly excluded targets (including stem/prefix/alias matches).
            if rules is not None and classify_page(page_name, rules) == "exclude":
                return out, meta
            tn = normalize_key(page_name)
            if tn:
                if rules is not None:
                    ex_p = rconn.execute(
                        "SELECT page_key, decoded_name FROM pages WHERE decoded_norm = ? OR stem_norm = ? OR rel_noext_norm = ?",
                        (tn, tn, tn),
                    ).fetchall()
                    ex_a = rconn.execute(
                        "SELECT page_key FROM aliases WHERE alias_norm = ?",
                        (tn,),
                    ).fetchall()
                    if any(
                        classify_page(str(epk), rules) == "exclude" or classify_page(str(edn), rules) == "exclude"
                        for epk, edn in ex_p
                    ) or any(classify_page(str(epk), rules) == "exclude" for (epk,) in ex_a):
                        return out, meta
                v_rows = rconn.execute(
                    "SELECT DISTINCT src_page_key FROM refs WHERE target_norm = ? AND resolved_page_key = '' ORDER BY src_page_key LIMIT 80",
                    (tn,),
                ).fetchall()
                auth_added = 0
                for (src_k,) in v_rows:
                    sk = str(src_k)
                    if not _perm_allowed_cached(rconn, sk, compiled_rules, perm_cache):
                        continue
                    out.append((sk, "backlink"))
                    auth_added += 1
                    if auth_added >= 40:
                        meta["sql_truncated"] = 1
                        break
            return out, meta

        # Basic page shape (for nav_entry pass-through detection)
        br = rconn.execute(
            "SELECT COUNT(*), COALESCE(SUM(LENGTH(snippet)), 0) FROM blocks WHERE page_key = ?",
            (pk,),
        ).fetchone()
        meta["block_count"] = int(br[0]) if br else 0
        meta["body_chars"] = int(br[1]) if br else 0

        # Check hub degree of current page (authorized incoming refs only — zero side-channel leak!)
        if pk not in in_deg_cache:
            ir_rows = rconn.execute(
                "SELECT DISTINCT src_page_key FROM refs WHERE resolved_page_key = ? AND resolved_page_key != '' LIMIT ?",
                (pk, hub_thr + 5),
            ).fetchall()
            in_deg_cache[pk] = sum(
                1 for (s_k,) in ir_rows if _perm_allowed_cached(rconn, str(s_k), compiled_rules, perm_cache)
            )
        meta["is_hub"] = 1 if in_deg_cache[pk] > hub_thr else 0

        # Facet 1 & 2: outgoing inline wikilinks, page embeds, block refs, block embeds
        out_rows = rconn.execute(
            "SELECT DISTINCT resolved_page_key, ref_kind FROM refs WHERE src_page_key = ? AND resolved_page_key != '' ORDER BY resolved_page_key LIMIT 160",
            (pk,),
        ).fetchall()
        if len(out_rows) >= 160:
            meta["sql_truncated"] = 1
        auth_out_count = 0
        for r_tgt, r_kind in out_rows:
            rt = str(r_tgt)
            if rt == pk:
                continue
            if not _perm_allowed_cached(rconn, rt, compiled_rules, perm_cache):
                continue
            auth_out_count += 1
            rk_s = str(r_kind or "wikilink")
            facet = "block_ref" if ("block" in rk_s or "embed" in rk_s) else "wikilink"
            out.append((rt, facet))
        # Count ONLY authorized outgoing refs so restricted links never trigger `nav_entry`!
        meta["out_refs"] = auth_out_count

        # Facet 3a: backlinks (`[[page]]` incoming refs) — bounded!
        in_rows = rconn.execute(
            "SELECT DISTINCT src_page_key FROM refs WHERE resolved_page_key = ? AND resolved_page_key != '' AND src_page_key != ? ORDER BY src_page_key LIMIT 40",
            (pk, pk),
        ).fetchall()
        if len(in_rows) >= 40:
            meta["sql_truncated"] = 1
        for (src_k,) in in_rows:
            sk = str(src_k)
            if not _perm_allowed_cached(rconn, sk, compiled_rules, perm_cache):
                continue
            out.append((sk, "backlink"))

        # Facet 3b: `#tag` references sharing the page name (uses normalize_tag!)
        tag_norm = normalize_tag(pk)
        t_rows = rconn.execute(
            "SELECT DISTINCT page_key FROM tags WHERE tag_norm = ? AND page_key != ? ORDER BY page_key LIMIT 30",
            (tag_norm, pk),
        ).fetchall()
        if len(t_rows) >= 30:
            meta["sql_truncated"] = 1
        for (tk,) in t_rows:
            tks = str(tk)
            if not _perm_allowed_cached(rconn, tks, compiled_rules, perm_cache):
                continue
            out.append((tks, "tag"))
    except sqlite3.DatabaseError:
        pass
    return out, meta


def _load_plain_markdown_neighbors(
    page_name: str,
    page_index: PageIndex | None,
    rules: ScopeRules | None,
    graph_dir: Path | None,
) -> tuple[list[tuple[str, str]], dict[str, int]]:
    """Fallback for plain Markdown / folder vaults without relation index or wikilinks."""
    out: list[tuple[str, str]] = []
    meta = {"out_refs": 0, "block_count": 0, "body_chars": 0, "is_hub": 0, "sql_truncated": 0}
    if page_index is None:
        return out, meta
    p_path, p_err = page_index.resolve(page_name)
    if p_err is not None or p_path is None:
        return out, meta
    try:
        import os as _os
        if is_reparse_or_symlink_stat(_os.lstat(p_path)):
            return out, meta
        p_res = p_path.resolve()
        if graph_dir is not None and not _is_within_root(p_res, graph_dir.resolve()):
            return out, meta
        if not p_res.is_file():
            return out, meta
        raw = p_res.read_text(encoding="utf-8")
        meta["body_chars"] = len(raw)
        meta["block_count"] = max(1, raw.count("\n"))
    except (OSError, UnicodeDecodeError, ValueError):
        return out, meta

    from .md_parse import parse_document
    parsed = parse_document(raw, is_journal=False)
    for ref in parsed.refs:
        if ref.ref_kind in ("wikilink", "page_embed"):
            rt = (ref.raw_target or "").strip()
            if rt and rt != page_name and (rules is None or can_read_body(classify_page(rt, rules))):
                out.append((rt, "wikilink"))
    meta["out_refs"] = len(out)

    # Directory-sibling discovery for linkless Markdown folders (authorized pages only!)
    parent_dir = p_path.parent
    for cand_name, cand_path in page_index.sorted_items():
        if cand_name == page_name or cand_path.parent != parent_dir:
            continue
        if rules is not None and not can_read_body(classify_page(cand_name, rules)):
            continue
        if graph_dir is not None:
            try:
                cand_path.resolve().relative_to(graph_dir.resolve())
            except ValueError:
                continue
        out.append((cand_name, "dir_sibling"))
        if len(out) >= 40:
            break
    return out, meta


def build_study_frontier(
    paths: StoragePaths,
    graph_dir: Path | None,
    graph_id: str,
    rules: ScopeRules | None,
    *,
    conn: sqlite3.Connection | None = None,
    page_index: PageIndex | None = None,
    topic: str = "",
    seed_pages: list[str] | None = None,
    goal: str = "",
    task_id: str = "",
    max_hops: int = DEFAULT_MAX_HOPS,
    include_mentions: bool = False,
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
    max_chars: int = DEFAULT_MAX_CHARS,
    check_completeness: bool = False,
) -> dict[str, Any]:
    """Build ranked, permission-safe, multi-hop deep study frontier & optional completeness gate.

    Purely read-only. Zero writes to DB, caches, or checkpoints.
    """
    eff_hops = max(1, min(15, int(max_hops)))
    eff_lim = max(1, min(30, int(limit)))
    eff_off = max(0, int(offset))
    prefs = load_priority_prefs(paths)
    compiled_rules = _CompiledRules(rules) if rules is not None else None

    cov_map = load_read_coverage(paths, graph_id)
    k_by_page, dialogue_items, case_source_kids = _load_knowledge_summary_by_page(conn, graph_id, rules)

    # Read optional cross-source concept links once (pure read-only sidecar; zero writes!)
    # Only count `active` authorized items as verified structured case targets (not candidate/stale!).
    structured_case_kids: set[str] = set(case_source_kids)
    active_auth_kids: set[str] = {
        k["full_id"] for kl in k_by_page.values() for k in kl if k.get("status") == "active"
    } | {d["full_id"] for d in dialogue_items if d.get("status") == "active"}
    all_auth_kids: set[str] = {k["full_id"] for kl in k_by_page.values() for k in kl} | {d["full_id"] for d in dialogue_items}
    for lnk in _load_concept_links_raw(paths, graph_id):
        l_role = str(lnk.get("role") or "").lower()
        if l_role not in ("case", "counterexample", "verify"):
            continue
        f_id = str(lnk.get("from_id") or "")
        t_id = str(lnk.get("to_target") or "")
        if f_id in all_auth_kids and t_id in active_auth_kids:
            structured_case_kids.add(f_id)
        elif f_id in all_auth_kids and str(lnk.get("to_type") or "") == "page":
            if rules is None or can_read_body(classify_page(t_id, rules)):
                structured_case_kids.add(f_id)

    # Load optional checkpoint state for cross-window continuity (strictly read-only!)
    ckpt_stages: dict[str, str] = {}
    ckpt_completed: set[str] = set()
    ckpt_fps: dict[str, str] = {}
    if task_id:
        ckpt = show_checkpoint(paths, task_id, conn=conn, effective_rules=rules)
        if ckpt and not ckpt.get("restricted_free_text") and str(ckpt.get("graph_id") or "") == graph_id:
            raw_ss = ckpt.get("study_stage")
            if isinstance(raw_ss, dict):
                ckpt_stages = {str(k): str(v) for k, v in raw_ss.items() if str(v) in _VALID_STUDY_STAGES}
            ckpt_completed = {str(x) for x in (ckpt.get("completed_pages") or [])}
            raw_fps = ckpt.get("completed_fingerprints")
            if isinstance(raw_fps, dict):
                ckpt_fps = {str(k): str(v) for k, v in raw_fps.items()}

    # Load catalog_state metadata map (single query, authorized pages only!)
    cat_map: dict[str, tuple[str, str, str, str]] = {}
    if conn is not None:
        for pg, sc, st, comp, pfp in conn.execute(
            "SELECT page, scope_state, status, completeness, primary_fingerprint FROM catalog_state WHERE graph_id = ?",
            (graph_id,),
        ).fetchall():
            pg_s = str(pg)
            if compiled_rules is not None and not can_read_body(compiled_rules.page_visible(pg_s, pg_s)):
                continue
            cat_map[pg_s] = (str(sc), str(st), str(comp), str(pfp or ""))

    # Determine seed pages (from explicit --pages and/or authorized knowledge sources matching --topic)
    seeds: list[str] = []
    for sp in (seed_pages or []):
        s_clean = str(sp).strip()
        if s_clean and (rules is None or can_read_body(classify_page(s_clean, rules))):
            if s_clean not in seeds:
                seeds.append(s_clean)
    if topic and conn is not None:
        for pg_k, klist in sorted(k_by_page.items()):
            if any(k["topic"] == topic for k in klist):
                if pg_k not in seeds:
                    seeds.append(pg_k)
        # Also seed matching authorized title if page_index exists
        if not seeds and page_index is not None:
            tp_toks = _extract_tokens(topic)
            if tp_toks:
                scored_s = []
                for cand_name, _cp in page_index.sorted_items():
                    if rules is not None and not can_read_body(classify_page(cand_name, rules)):
                        continue
                    ov = _token_overlap_score(tp_toks, cand_name)
                    if ov > 0:
                        scored_s.append((-ov, cand_name))
                scored_s.sort()
                for _sc, cn in scored_s[:3]:
                    if cn not in seeds:
                        seeds.append(cn)

    goal_text = " ".join(x for x in (goal, topic, " ".join(seeds[:3])) if x)
    goal_toks = _extract_tokens(goal_text)

    # Open relation index read-only when present AND built in `structure` mode (fallback cleanly otherwise)
    rel_p = relation_db_path(paths, graph_id)
    rconn = open_relation_db(rel_p, readonly=True) if rel_p.is_file() else None
    if rconn is not None:
        try:
            mrow = rconn.execute("SELECT value FROM rel_meta WHERE key = 'index_mode'").fetchone()
            rel_im = str(mrow[0]) if mrow else "catalog"
            if rel_im != "structure":
                rconn.close()
                rconn = None
        except sqlite3.DatabaseError:
            rconn.close()
            rconn = None
    rel_mode = "relation_index" if rconn is not None else "markdown_fallback"
    hub_thr = _adaptive_hub_threshold(rconn, prefs.hub_degree_threshold)
    in_deg_cache: dict[str, int] = {}
    perm_cache: dict[str, bool] = {}

    # Multi-hop relevance-aware BFS with nav-entry pass-through (prevents pruning MOC/directory chains!)
    # Explicitly tracks truncation boundaries so resource limits NEVER masquerade as full completion.
    nodes: dict[str, dict[str, Any]] = {}
    q: deque[tuple[str, int, float]] = deque()
    for s in seeds:
        nodes[s] = {"depth": 0, "rel": 1.0, "sources": {"seed"}, "nav_entry": False}
        q.append((s, 0, 1.0))

    mentions_used = False
    depth_cap_hit = False
    branch_cap_hit = False
    hub_throttled = False
    visit_cap_hit = False
    boundary_pages: list[str] = []
    boundary_seen: set[str] = set()

    def _add_boundary(pg_b: str) -> None:
        if pg_b and pg_b not in boundary_seen and len(boundary_pages) < 12:
            boundary_seen.add(pg_b)
            boundary_pages.append(pg_b)

    try:
        while q:
            if len(nodes) >= DEFAULT_MAX_VISITED:
                visit_cap_hit = True
                while q and len(boundary_pages) < 12:
                    b_cur, _bd, _br = q.popleft()
                    _add_boundary(b_cur)
                break
            cur, depth, cur_rel = q.popleft()

            if rconn is not None:
                nbrs, pmeta = _load_relation_neighbors_for_page(rconn, cur, rules, compiled_rules, hub_thr, in_deg_cache, perm_cache)
            else:
                nbrs, pmeta = _load_plain_markdown_neighbors(cur, page_index, rules, graph_dir)

            # Check depth boundary honestly: only flag depth_cap_hit if an unvisited authorized neighbor exists!
            if depth >= eff_hops:
                has_unvisited_auth = any(npg not in nodes for npg, _f in nbrs)
                if not has_unvisited_auth and conn is not None:
                    d_rows = conn.execute(
                        "SELECT DISTINCT dst_page FROM dependencies WHERE graph_id = ? AND src_page = ? AND dst_page != '' LIMIT 10",
                        (graph_id, cur),
                    ).fetchall()
                    for (dp,) in d_rows:
                        dps = str(dp)
                        if dps not in nodes and (rules is None or can_read_body(classify_page(dps, rules))):
                            has_unvisited_auth = True
                            break
                if has_unvisited_auth:
                    depth_cap_hit = True
                    _add_boundary(cur)
                continue

            is_nav = _is_nav_entry_page(
                cur,
                out_refs=pmeta["out_refs"],
                block_count=pmeta["block_count"],
                body_chars=pmeta["body_chars"],
            )
            nodes[cur]["nav_entry"] = is_nav

            if pmeta.get("sql_truncated"):
                branch_cap_hit = True
                _add_boundary(cur)

            # Throttle huge non-seed hubs so one giant hub never blows the whole frontier
            if depth > 0 and pmeta["is_hub"] and not is_nav:
                hub_throttled = True
                _add_boundary(cur)
                continue

            # Optional on-demand unlinked mentions (bounded, ONLY when explicitly requested!)
            if include_mentions and depth == 0 and graph_dir is not None and rules is not None and rconn is not None:
                try:
                    m_res = query_unlinked_mentions(paths, graph_dir, graph_id, cur, rules, limit=15)
                    if m_res.get("ok"):
                        mentions_used = True
                        for hit in (m_res.get("mentions") or []):
                            mp = str(hit.get("page_key") or hit.get("page") or "")
                            if mp and mp != cur and _perm_allowed_cached(rconn, mp, compiled_rules, perm_cache):
                                nbrs.append((mp, "mention"))
                except (OSError, sqlite3.DatabaseError, ValueError):
                    pass

            # Also pull direct `dependencies` targets (block embeds/refs) even if relation index missed them
            if conn is not None:
                dep_rows = conn.execute(
                    "SELECT DISTINCT dst_page, is_embed FROM dependencies WHERE graph_id = ? AND src_page = ? AND dst_page != '' ORDER BY dst_page LIMIT 30",
                    (graph_id, cur),
                ).fetchall()
                if len(dep_rows) >= 30:
                    branch_cap_hit = True
                    _add_boundary(cur)
                for dp, is_emb in dep_rows:
                    dp_s = str(dp)
                    if dp_s != cur and (rules is None or can_read_body(classify_page(dp_s, rules))):
                        nbrs.append((dp_s, "block_embed" if is_emb else "block_ref"))

            # Score & sort candidates BEFORE applying per-hub expansion cap (deterministic, anti-drift!)
            dedup_nbrs: dict[str, set[str]] = {}
            for npg, facet in nbrs:
                dedup_nbrs.setdefault(npg, set()).add(facet)

            scored_nbrs: list[tuple[float, float, float, str, set[str]]] = []
            for npg, facets in dedup_nbrs.items():
                if npg in nodes:
                    nodes[npg]["sources"].update(facets)
                    continue
                title_rel = _token_overlap_score(goal_toks, npg)
                topic_match = 1.0 if (topic and any(k["topic"] == topic for k in (k_by_page.get(npg) or []))) else 0.0
                decay = 0.88 if is_nav else 0.72
                base_edge_bonus = 0.18 if ("block_embed" in facets or "block_ref" in facets) else (0.12 if "wikilink" in facets else 0.08)
                # Keep gentle propagation through linear chains & nav stubs; dampen only high-fanout mixed hubs!
                fanout_factor = 0.75 if (is_nav or pmeta["out_refs"] <= 2) else 0.55
                inherited_rel = cur_rel * decay * fanout_factor + base_edge_bonus
                n_rel = max(title_rel, topic_match * 0.9, inherited_rel)
                if n_rel < 0.22 and depth >= 2 and not is_nav:
                    # Only flag pruning when dropping a relevant node or mid-chain branch; pure noise may drop quietly!
                    if title_rel >= 0.2 or topic_match > 0.0:
                        branch_cap_hit = True
                        _add_boundary(cur)
                    continue
                scored_nbrs.append((n_rel, title_rel, topic_match, npg, facets))

            scored_nbrs.sort(key=lambda t: (-t[0], -t[1], t[3]))
            expanded_here = 0
            for n_rel, title_rel, topic_match, npg, facets in scored_nbrs:
                if len(nodes) >= DEFAULT_MAX_VISITED:
                    visit_cap_hit = True
                    _add_boundary(cur)
                    break
                if expanded_here >= DEFAULT_MAX_EXPANSIONS_PER_HUB and title_rel < 0.4 and topic_match == 0.0:
                    # Do NOT break early — later lower-n_rel entries might still have strong title_rel/topic_match!
                    if n_rel >= 0.35 or title_rel >= 0.25 or topic_match > 0.0:
                        branch_cap_hit = True
                        _add_boundary(cur)
                    continue
                nodes[npg] = {"depth": depth + 1, "rel": round(min(1.0, n_rel), 3), "trel": round(title_rel, 3), "sources": set(facets), "nav_entry": False}
                q.append((npg, depth + 1, n_rel))
                expanded_here += 1
    finally:
        if rconn is not None:
            rconn.close()

    # Classify every discovered authorized node & separate actionable queue vs nav entries vs completed
    all_candidates: list[dict[str, Any]] = []
    unexplored_imp: list[dict[str, Any]] = []
    skimmed_or_partial: list[dict[str, Any]] = []
    stale_pages: list[str] = []
    partial_ev_count = 0
    partial_ev_with_gaps = 0
    missing_cond_count = 0
    rules_needing_verify = 0
    verified_rules_count = 0
    keyword_case_hint_count = 0
    max_depth_seen = 0

    for pg_name, info in nodes.items():
        d_val = int(info["depth"])
        if d_val > max_depth_seen:
            max_depth_seen = d_val
        stage, reasons = _page_stage_and_reasons(
            pg_name,
            cov_map=cov_map,
            cat_map=cat_map,
            k_by_page=k_by_page,
            ckpt_stages=ckpt_stages,
            ckpt_completed=ckpt_completed,
            ckpt_fps=ckpt_fps,
        )
        p_boost, _, _ = compute_priority_adjustment(pg_name, prefs)
        k_list = k_by_page.get(pg_name) or []
        for k in k_list:
            # Structured-first verification check (plain facts / directories / prefs do NOT require cases!)
            is_rule_method = (
                k["kind"] in ("user_principle", "manual_correction")
                or (not info["nav_entry"] and (k.get("has_cond") or k.get("has_exc")))
            )
            if is_rule_method:
                rules_needing_verify += 1
                if k["full_id"] in structured_case_kids:
                    verified_rules_count += 1
            if not info["nav_entry"] and ("case" in k["topic"].lower() or "案例" in k["topic"] or "案例" in k["title"]):
                keyword_case_hint_count += 1
            if k.get("evidence_scope") == "independent_primary_partial_page":
                partial_ev_count += 1
                if (
                    (not k.get("has_cond") and not k.get("has_exc"))
                    or bool(k.get("has_unv"))
                    or ("read_incomplete" in reasons)
                    or any(r.startswith("expansion_") for r in reasons)
                ):
                    partial_ev_with_gaps += 1
            if not k.get("has_cond") and not k.get("has_exc"):
                missing_cond_count += 1

        needs_deepen = stage in ("discovered", "skimmed", "partial", "stale", "unknown_history") or ("partial_evidence" in reasons) or ("missing_conditions_or_exc" in reasons)
        t_rel_cached = info.get("trel")
        t_rel_val = float(t_rel_cached) if t_rel_cached is not None else _token_overlap_score(goal_toks, pg_name)
        score = float(info["rel"]) + t_rel_val * 0.35 + p_boost * 0.25 + (0.2 if stage == "stale" else 0.0) + (0.12 if info["nav_entry"] else 0.0)
        if stage in ("distilled", "verified") and not needs_deepen:
            score -= 0.5

        entry: dict[str, Any] = {
            "p": pg_name,
            "d": d_val,
            "st": stage,
            "src": sorted(info["sources"])[:3],
            "sc": round(score, 2),
        }
        if info["nav_entry"]:
            entry["role"] = "nav_entry"
        if reasons:
            entry["why"] = reasons[:2]
        all_candidates.append(entry)

        if stage == "stale":
            stale_pages.append(pg_name)
        elif stage in ("skimmed", "partial"):
            skimmed_or_partial.append(entry)
        elif stage in ("discovered", "unknown_history") and (float(info["rel"]) >= 0.35 or info["nav_entry"]):
            unexplored_imp.append(entry)

    # Also integrate relevant `__dialogue__` items (so dialogue principles/corrections are never ignored!)
    dlg_relevant: list[dict[str, Any]] = []
    for dm in dialogue_items:
        if (topic and dm["topic"] == topic) or _token_overlap_score(goal_toks, f"{dm['title']} {dm['topic']}") >= 0.35:
            dlg_relevant.append(dm)
            if dm["kind"] in ("user_principle", "manual_correction") or dm.get("has_cond") or dm.get("has_exc"):
                rules_needing_verify += 1
                if dm["full_id"] in structured_case_kids:
                    verified_rules_count += 1
            if "案例" in dm["title"] or "case" in dm["title"].lower():
                keyword_case_hint_count += 1

    # Honest case evidence status (never treats a single link or keyword match as full verification!)
    if rules_needing_verify == 0:
        case_ev_status = "not_required"
    elif verified_rules_count >= rules_needing_verify:
        case_ev_status = "linked"
    elif verified_rules_count > 0:
        case_ev_status = "partial"
    elif keyword_case_hint_count > 0:
        case_ev_status = "keyword_hint_only"
    else:
        case_ev_status = "unknown"

    # Prioritize actionable items needing study/deepening
    actionable = [c for c in all_candidates if c["st"] not in ("distilled", "verified") or c.get("why")]
    actionable.sort(key=lambda x: (-float(x["sc"]), int(x["d"]), str(x["p"])))
    unexplored_imp.sort(key=lambda x: (-float(x["sc"]), int(x["d"]), str(x["p"])))
    skimmed_or_partial.sort(key=lambda x: (-float(x["sc"]), int(x["d"]), str(x["p"])))

    # Paginate cleanly under max_chars budget
    sliced = actionable[eff_off : eff_off + eff_lim]
    emitted: list[dict[str, Any]] = []
    truncated_by_budget = False
    for it in sliced:
        emitted.append(it)
        if max_chars > 0 and len(json.dumps(emitted, ensure_ascii=False, separators=(",", ":"))) > max_chars:
            emitted.pop()
            truncated_by_budget = True
            break
    has_more = (eff_off + len(emitted)) < len(actionable)

    # Determine honest completion stage (NEVER conflates ANY resource cap with mastery!)
    stop_reasons: list[str] = []
    if depth_cap_hit:
        stop_reasons.append("depth_cap")
    if branch_cap_hit:
        stop_reasons.append("branch_cap")
    if visit_cap_hit:
        stop_reasons.append("visit_cap")
    if hub_throttled:
        stop_reasons.append("hub_throttled")
    if truncated_by_budget:
        stop_reasons.append("output_budget")
    if has_more:
        stop_reasons.append("pagination_has_more")

    hit_any_cap = depth_cap_hit or branch_cap_hit or visit_cap_hit or hub_throttled
    # Partial evidence blocks completion ONLY when gaps remain unresolved (missing cond/exc or read incomplete),
    # NOT merely because a historical snippet was saved as `independent_primary_partial_page`.
    has_blocking_partial = partial_ev_with_gaps > 0
    theory_no_cases = rules_needing_verify > 0 and verified_rules_count < rules_needing_verify
    has_pending_actionable = any(
        c["st"] in ("discovered", "unknown_history", "skimmed", "partial", "paused", "deep_read")
        or ("candidate_only" in (c.get("why") or []))
        for c in actionable
    )
    if hit_any_cap:
        comp_stage = "paused_by_budget"
    elif not seeds and not dlg_relevant:
        comp_stage = "scope_unknown"
    elif stale_pages or unexplored_imp or skimmed_or_partial or has_pending_actionable:
        comp_stage = "important_branches_remaining"
    elif has_more or truncated_by_budget:
        comp_stage = "batch_complete"
    else:
        comp_stage = "stage_complete"

    can_claim_complete = (
        comp_stage == "stage_complete"
        and not has_blocking_partial
        and not stale_pages
        and not hit_any_cap
        and not has_more
        and not truncated_by_budget
        and not theory_no_cases
        and not has_pending_actionable
    )

    if check_completeness:
        gaps_out: dict[str, Any] = {
            "unexplored_important": len(unexplored_imp),
            "unexplored_sample": [x["p"] for x in unexplored_imp[:5]],
            "skimmed_or_partial": len(skimmed_or_partial),
            "skimmed_sample": [x["p"] for x in skimmed_or_partial[:5]],
            "stale_or_changed": len(stale_pages),
            "partial_evidence_items": partial_ev_count,
            "missing_cond_or_exc_items": missing_cond_count,
            "dialogue_items_in_scope": len(dlg_relevant),
            "case_evidence_status": case_ev_status,
        }
        if partial_ev_count and not partial_ev_with_gaps:
            gaps_out["partial_evidence_note"] = "historical_partial_present_but_no_open_read_or_rule_gap"
        if theory_no_cases:
            gaps_out["theory_without_cases"] = True
        if visit_cap_hit:
            gaps_out["visit_cap_hit"] = True
        if depth_cap_hit:
            gaps_out["depth_cap_hit"] = True
        if branch_cap_hit:
            gaps_out["branch_cap_hit"] = True
        if hub_throttled:
            gaps_out["hub_throttled"] = True
        out_chk: dict[str, Any] = {
            "ok": True,
            "mode": "study_completeness_check",
            "stage": comp_stage,
            "can_claim_complete": can_claim_complete,
            "discovery_mode": rel_mode,
            "max_depth_seen": max_depth_seen,
            "visited_authorized_pages": len(nodes),
            "discovered_authorized_pages": len(nodes),
            "gaps": gaps_out,
            "understanding": "unverified_by_program",
            "note": "stage_complete covers only discovered authorized scope, never 100% domain mastery.",
        }
        if stop_reasons:
            out_chk["stop_reasons"] = stop_reasons
        if boundary_pages:
            out_chk["boundary_pages"] = boundary_pages
        return out_chk

    out_doc: dict[str, Any] = {
        "ok": True,
        "mode": "study_frontier",
        "discovery_mode": rel_mode,
        "stage": comp_stage,
        "can_claim_complete": can_claim_complete,
        "total_candidates": len(actionable),
        "offset": eff_off,
        "has_more": has_more,
        "max_depth_seen": max_depth_seen,
        "frontier": emitted,
        "understanding": "unverified_by_program",
    }
    if stop_reasons:
        out_doc["stop_reasons"] = stop_reasons
    if boundary_pages:
        out_doc["boundary_pages"] = boundary_pages
    if dlg_relevant:
        out_doc["dialogue_anchors"] = [{"id": d["id"], "t": d["title"][:40], "k": d["kind"]} for d in dlg_relevant[:4]]
    if truncated_by_budget:
        out_doc["truncated_by_budget"] = True
    if has_more:
        out_doc["next_offset"] = eff_off + len(emitted)
    if visit_cap_hit:
        out_doc["visit_cap_hit"] = True
    if depth_cap_hit:
        out_doc["depth_cap_hit"] = True
    if branch_cap_hit:
        out_doc["branch_cap_hit"] = True
    if hub_throttled:
        out_doc["hub_throttled"] = True
    if mentions_used:
        out_doc["mentions_scanned"] = True
    return out_doc
