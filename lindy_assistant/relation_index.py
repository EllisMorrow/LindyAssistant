"""Local, rebuildable SQLite knowledge relation index (v0.5.0).

Stored strictly OUTSIDE the repository at `<cache_root>/relations_<graph_id>.sqlite`,
completely decoupled from the authoritative long-term knowledge DB (`state.db`).

Design invariants:
- Pure Python 3.10+ stdlib + SQLite WAL; zero LLM calls, zero BGE-M3 loading, zero external servers.
- Deleting or corrupting this file NEVER harms long-term knowledge (`state.db`) or source notes.
- Explicit graph-level `index_mode`: `catalog` (default, filenames only) | `metadata` (header
  title/aliases/tags only) | `structure` (local body stream for links/tags/blocks/attachments).
- `exclude` ALWAYS wins: excluded files are NEVER read, stored, counted, or bridged across queries.
- `catalog_only` bodies/snippets/body-tags/hidden bridges are NEVER exposed to the AI.
- Alias groups are transitive, bidirectional, cycle-safe connected components for *discovery*,
  NEVER merging page identities, knowledge, evidence, or permissions.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .admission import (
    AdmissionPolicy,
    compute_admission_hash,
    load_admission_policy,
)
from .fsutil import file_lock
from .locator import _is_reparse_or_symlink, _is_within_root
from .md_parse import (
    IMAGE_EXTS,
    _FENCE_OPEN_RE,
    _OBS_EMBED_RE,
    _TAG_MULTI_RE,
    _TAG_SINGLE_RE,
    _WIKILINK_RE,
    _mask_inline_code_and_urls,
    _mask_multiline_html_comments,
    decode_logseq_stem,
    detect_vault_format,
    normalize_key,
    normalize_tag,
    parse_document,
    parse_header_metadata,
    walk_vault_files,
)
from .paths import StoragePaths
from .scope import ScopeRules, can_catalog, can_read_body, classify_page, compute_rules_hash

REL_INDEX_VERSION = 1
INDEX_MODES = ("catalog", "metadata", "structure")
_MODE_RANK = {"catalog": 0, "metadata": 1, "structure": 2}
_BATCH_SIZE = 500
_SNIPPET_MAX = 200
_HEADER_READ_MAX_BYTES = 16384
_PUBLIC_HEADER_PROP_KEYS = frozenset({"title", "alias", "aliases", "tag", "tags"})


@dataclass
class RelationIndexPolicy:
    """Independent per-graph local indexing authorization (ALL new grants default to False).

    Strictly separates:
    - A: File catalog (`catalog`)
    - B: Header metadata index (`metadata`, title/aliases/tags)
    - C: Local structural relation graph (`structure`, links/backlinks/tags/block bounds)
    - D: AI body reading & learning permission (STILL governed exclusively by `ScopeRules`!)
    """

    index_mode: str = "catalog"
    vault_format: str = "auto"
    allow_non_excluded_index: bool = False
    expose_indexed_metadata: bool = False
    index_catalog_only_pages: list[str] = field(default_factory=list)
    preferred_pages: dict[str, str] = field(default_factory=dict)
    auto_refresh_cooldown_s: float = 10.0

    def to_dict(self) -> dict[str, object]:
        return {
            "index_mode": self.index_mode if self.index_mode in INDEX_MODES else "catalog",
            "vault_format": self.vault_format or "auto",
            "allow_non_excluded_index": bool(self.allow_non_excluded_index),
            "expose_indexed_metadata": bool(self.expose_indexed_metadata),
            "index_catalog_only_pages": sorted(set(self.index_catalog_only_pages)),
            "preferred_pages": dict(self.preferred_pages),
            "auto_refresh_cooldown_s": float(self.auto_refresh_cooldown_s),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, object] | None) -> "RelationIndexPolicy":
        if not isinstance(raw, dict):
            return cls()
        im = str(raw.get("index_mode") or "catalog").strip().lower()
        if im not in INDEX_MODES:
            im = "catalog"
        vf = str(raw.get("vault_format") or "auto").strip().lower() or "auto"
        cat_only = raw.get("index_catalog_only_pages")
        cat_list = [str(x) for x in cat_only if isinstance(x, str)] if isinstance(cat_only, list) else []
        prefs = raw.get("preferred_pages")
        pref_dict = {str(k): str(v) for k, v in prefs.items() if isinstance(k, str) and isinstance(v, str)} if isinstance(prefs, dict) else {}
        cd = raw.get("auto_refresh_cooldown_s", 10.0)
        try:
            cd_f = max(0.0, float(cd))
        except (TypeError, ValueError):
            cd_f = 10.0
        def _strict_bool(val: object) -> bool:
            if isinstance(val, bool):
                return val
            if isinstance(val, (int, float)):
                return val != 0
            return False

        return cls(
            index_mode=im,
            vault_format=vf,
            allow_non_excluded_index=_strict_bool(raw.get("allow_non_excluded_index", False)),
            expose_indexed_metadata=_strict_bool(raw.get("expose_indexed_metadata", False)),
            index_catalog_only_pages=cat_list,
            preferred_pages=pref_dict,
            auto_refresh_cooldown_s=cd_f,
        )


def load_relation_policy(paths: StoragePaths, graph_id: str) -> RelationIndexPolicy:
    """Load persisted per-graph relation-index policy from `config.json` (read-only, fail-closed defaults)."""
    from .tools import load_raw_config

    raw_cfg = load_raw_config(paths)
    rel_prefs = raw_cfg.get("relation_index_prefs")
    if not isinstance(rel_prefs, dict):
        return RelationIndexPolicy()
    gp = rel_prefs.get(graph_id)
    return RelationIndexPolicy.from_dict(gp if isinstance(gp, dict) else None)


def save_relation_policy(paths: StoragePaths, graph_id: str, policy: RelationIndexPolicy) -> None:
    """Persist per-graph relation-index policy atomically into `config.json`."""
    from .fsutil import atomic_write_json, file_lock
    from .paths import ensure_dirs
    from .tools import load_raw_config

    ensure_dirs(paths)
    with file_lock(paths.data_root / "config.lock"):
        latest_cfg = load_raw_config(paths)
        lp = latest_cfg.get("relation_index_prefs")
        if not isinstance(lp, dict):
            lp = {}
        lp[graph_id] = policy.to_dict()
        latest_cfg["relation_index_prefs"] = lp
        atomic_write_json(paths.config_file, latest_cfg)


def purge_relation_index(paths: StoragePaths, graph_id: str) -> dict[str, object]:
    """Safely delete derived `relations_<graph_id>.sqlite{,-wal,-shm}` under lock (never touches `state.db` or notes)."""
    from .fsutil import LockBusyError, file_lock

    db_p = relation_db_path(paths, graph_id)
    removed: list[str] = []
    errors: list[str] = []
    lock_p = db_p.with_suffix(".lock")
    try:
        with file_lock(lock_p):
            for suf in ("", "-wal", "-shm"):
                cand = Path(str(db_p) + suf)
                if cand.exists():
                    try:
                        cand.unlink()
                        removed.append(cand.name)
                    except OSError as exc:
                        errors.append(f"{cand.name}:{type(exc).__name__}")
    except LockBusyError as exc:
        errors.append(f"lock_busy:{exc}")
    return {"ok": len(errors) == 0, "removed": removed, "errors": errors}


def compute_policy_hash(
    rules: ScopeRules,
    policy: RelationIndexPolicy | None,
    *,
    admission_policy: AdmissionPolicy | None = None,
) -> str:
    """Combined digest of `ScopeRules` + `RelationIndexPolicy` + `AdmissionPolicy` for auto re-strip detection."""
    rh = compute_rules_hash(rules)
    adm_h = compute_admission_hash(admission_policy, vault_format=(policy.vault_format if policy else "auto"))
    if policy is None and admission_policy is None:
        return rh
    payload = {
        "rules_hash": rh,
        "admission_hash": adm_h,
        "index_mode": policy.index_mode if policy else "catalog",
        "vault_format": (policy.vault_format if policy else "auto") or "auto",
        "allow_non_excluded_index": bool(policy.allow_non_excluded_index) if policy else False,
        "expose_indexed_metadata": bool(policy.expose_indexed_metadata) if policy else False,
        "index_catalog_only_pages": sorted(set(policy.index_catalog_only_pages)) if policy else [],
    }
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def relation_db_path(paths: StoragePaths, graph_id: str) -> Path:
    return paths.cache_root / f"relations_{graph_id}.sqlite"


def _init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        PRAGMA journal_mode=WAL;
        PRAGMA synchronous=NORMAL;
        PRAGMA temp_store=MEMORY;

        CREATE TABLE IF NOT EXISTS rel_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS pages (
            page_key TEXT PRIMARY KEY,
            rel_path TEXT NOT NULL,
            stem TEXT NOT NULL,
            decoded_name TEXT NOT NULL,
            stem_norm TEXT NOT NULL,
            decoded_norm TEXT NOT NULL,
            rel_noext_norm TEXT NOT NULL,
            title TEXT NOT NULL DEFAULT '',
            title_norm TEXT NOT NULL DEFAULT '',
            section TEXT NOT NULL DEFAULT '',
            is_journal INTEGER NOT NULL DEFAULT 0,
            journal_date TEXT NOT NULL DEFAULT '',
            page_format TEXT NOT NULL DEFAULT 'markdown',
            scope_state TEXT NOT NULL DEFAULT 'catalog_only',
            role_hint TEXT NOT NULL DEFAULT 'content',
            size_bytes INTEGER NOT NULL DEFAULT 0,
            mtime_ns INTEGER NOT NULL DEFAULT 0,
            primary_fp TEXT NOT NULL DEFAULT '',
            meta_fp TEXT NOT NULL DEFAULT '',
            char_count INTEGER NOT NULL DEFAULT 0,
            body_non_meta_chars INTEGER NOT NULL DEFAULT 0,
            is_empty INTEGER NOT NULL DEFAULT 0,
            is_stub INTEGER NOT NULL DEFAULT 0,
            image_count INTEGER NOT NULL DEFAULT 0,
            embed_count INTEGER NOT NULL DEFAULT 0,
            out_link_count INTEGER NOT NULL DEFAULT 0,
            indexed_level TEXT NOT NULL DEFAULT 'catalog',
            parse_status TEXT NOT NULL DEFAULT 'ok',
            parse_warnings_json TEXT NOT NULL DEFAULT '[]'
        );

        CREATE INDEX IF NOT EXISTS idx_rel_pages_stem_norm ON pages(stem_norm);
        CREATE INDEX IF NOT EXISTS idx_rel_pages_dec_norm ON pages(decoded_norm);
        CREATE INDEX IF NOT EXISTS idx_rel_pages_rel_norm ON pages(rel_noext_norm);
        CREATE INDEX IF NOT EXISTS idx_rel_pages_title_norm ON pages(title_norm);
        CREATE INDEX IF NOT EXISTS idx_rel_pages_scope ON pages(scope_state);
        CREATE INDEX IF NOT EXISTS idx_rel_pages_role ON pages(role_hint);

        CREATE TABLE IF NOT EXISTS page_props (
            page_key TEXT NOT NULL,
            prop_key TEXT NOT NULL,
            prop_val TEXT NOT NULL,
            source_line INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_rel_props_page ON page_props(page_key);

        CREATE TABLE IF NOT EXISTS aliases (
            page_key TEXT NOT NULL,
            alias_raw TEXT NOT NULL,
            alias_norm TEXT NOT NULL,
            prop_key TEXT NOT NULL DEFAULT 'alias',
            source_line INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_rel_aliases_page ON aliases(page_key);
        CREATE INDEX IF NOT EXISTS idx_rel_aliases_norm ON aliases(alias_norm);

        CREATE TABLE IF NOT EXISTS alias_groups (
            group_id INTEGER NOT NULL,
            member_norm TEXT NOT NULL,
            owner_pages_json TEXT NOT NULL,
            PRIMARY KEY (group_id, member_norm)
        );
        CREATE INDEX IF NOT EXISTS idx_rel_ag_member ON alias_groups(member_norm);

        CREATE TABLE IF NOT EXISTS tags (
            page_key TEXT NOT NULL,
            tag_raw TEXT NOT NULL,
            tag_norm TEXT NOT NULL,
            parent_tag_norm TEXT NOT NULL DEFAULT '',
            origin TEXT NOT NULL DEFAULT 'inline',
            source_line INTEGER NOT NULL DEFAULT 0,
            block_id TEXT NOT NULL DEFAULT '',
            heading_path TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_rel_tags_page ON tags(page_key);
        CREATE INDEX IF NOT EXISTS idx_rel_tags_norm ON tags(tag_norm);
        CREATE INDEX IF NOT EXISTS idx_rel_tags_parent ON tags(parent_tag_norm);

        CREATE TABLE IF NOT EXISTS blocks (
            page_key TEXT NOT NULL,
            line_no INTEGER NOT NULL,
            end_line_no INTEGER NOT NULL,
            parent_line_no INTEGER NOT NULL DEFAULT 0,
            depth INTEGER NOT NULL DEFAULT 0,
            block_id TEXT NOT NULL DEFAULT '',
            block_id_kind TEXT NOT NULL DEFAULT '',
            heading_path TEXT NOT NULL DEFAULT '',
            is_task INTEGER NOT NULL DEFAULT 0,
            is_struck INTEGER NOT NULL DEFAULT 0,
            has_image INTEGER NOT NULL DEFAULT 0,
            snippet TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (page_key, line_no)
        );
        CREATE INDEX IF NOT EXISTS idx_rel_blocks_id ON blocks(block_id) WHERE block_id != '';

        CREATE TABLE IF NOT EXISTS refs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            src_page_key TEXT NOT NULL,
            src_line INTEGER NOT NULL,
            src_block_id TEXT NOT NULL DEFAULT '',
            src_heading_path TEXT NOT NULL DEFAULT '',
            raw_target TEXT NOT NULL,
            target_norm TEXT NOT NULL,
            display_text TEXT NOT NULL DEFAULT '',
            sub_target TEXT NOT NULL DEFAULT '',
            ref_kind TEXT NOT NULL,
            resolved_page_key TEXT NOT NULL DEFAULT '',
            resolved_kind TEXT NOT NULL DEFAULT 'unresolved',
            resolved_candidates_json TEXT NOT NULL DEFAULT '[]',
            is_embed INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_rel_refs_src ON refs(src_page_key);
        CREATE INDEX IF NOT EXISTS idx_rel_refs_dst ON refs(resolved_page_key) WHERE resolved_page_key != '';
        CREATE INDEX IF NOT EXISTS idx_rel_refs_norm ON refs(target_norm);
        CREATE INDEX IF NOT EXISTS idx_rel_refs_kind ON refs(resolved_kind);

        CREATE TABLE IF NOT EXISTS attachments (
            page_key TEXT NOT NULL,
            raw_target TEXT NOT NULL,
            rel_posix_path TEXT NOT NULL DEFAULT '',
            ext TEXT NOT NULL DEFAULT '',
            is_image INTEGER NOT NULL DEFAULT 0,
            display_hint TEXT NOT NULL DEFAULT '',
            line_no INTEGER NOT NULL DEFAULT 0,
            block_id TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'discovered'
        );
        CREATE INDEX IF NOT EXISTS idx_rel_att_page ON attachments(page_key);
        CREATE INDEX IF NOT EXISTS idx_rel_att_path ON attachments(rel_posix_path) WHERE rel_posix_path != '';

        CREATE TABLE IF NOT EXISTS index_progress (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        """
    )


def open_relation_db(db_path: Path, *, readonly: bool = False) -> sqlite3.Connection | None:
    if readonly:
        if not db_path.is_file():
            return None
        try:
            conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True, timeout=5.0)
            conn.row_factory = sqlite3.Row
            return conn
        except sqlite3.Error:
            return None
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=15.0)
    try:
        conn.row_factory = sqlite3.Row
        _init_schema(conn)
    except Exception:
        conn.close()
        raise
    return conn


def _get_meta(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    try:
        row = conn.execute("SELECT value FROM rel_meta WHERE key = ?", (key,)).fetchone()
        return str(row[0]) if row else default
    except sqlite3.Error:
        return default


def _set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT OR REPLACE INTO rel_meta (key, value) VALUES (?, ?)", (key, value))


def _clear_page_children(conn: sqlite3.Connection, page_key: str) -> None:
    for tbl, col in (
        ("page_props", "page_key"),
        ("aliases", "page_key"),
        ("tags", "page_key"),
        ("blocks", "page_key"),
        ("refs", "src_page_key"),
        ("attachments", "page_key"),
    ):
        conn.execute(f"DELETE FROM {tbl} WHERE {col} = ?", (page_key,))


def _read_header_only(path: Path) -> str:
    """Read only up to the first 16 KiB to extract YAML frontmatter or Logseq/Tine page header."""
    with path.open("rb") as fh:
        chunk = fh.read(_HEADER_READ_MAX_BYTES)
    return chunk.decode("utf-8", errors="replace")


def _resolve_attachment_path(graph_dir: Path, src_abs: Path, raw_target: str) -> tuple[str, str]:
    """Return `(rel_posix_path, status)` strictly inside graph_dir (no file content read)."""
    t = (raw_target or "").strip()
    if not t:
        return "", "missing"
    low = t.lower()
    if low.startswith(("http://", "https://", "data:")):
        return "", "external"
    norm_t = t.replace("\\", "/")
    root = graph_dir.resolve()
    cands = [src_abs.parent / norm_t]
    for sec in ("pages", "journals"):
        sr = root / sec
        try:
            src_abs.relative_to(sr)
            if src_abs.parent != sr:
                cands.append(sr / norm_t)
            break
        except ValueError:
            continue
    cands.append(root / "assets" / Path(norm_t).name)
    cands.append(root / norm_t)
    for c in cands:
        try:
            nc = Path(os.path.normpath(str(c)))
            nc.relative_to(root)
            if nc.is_file():
                rel = str(nc.resolve().relative_to(root)).replace("\\", "/")
                return rel, "located"
        except (ValueError, OSError):
            continue
    return "", "missing"


def _is_explicit_catalog_only(
    page_key: str,
    stem: str,
    rules: ScopeRules,
    policy: RelationIndexPolicy | None = None,
) -> bool:
    """Return True if user explicitly locked this page/stem to catalog-only."""
    exp_norms = {normalize_key(p) for p in (rules.catalog_only_pages or [])}
    if policy is not None and policy.index_catalog_only_pages:
        exp_norms.update(normalize_key(p) for p in policy.index_catalog_only_pages)
    if not exp_norms:
        return False
    return normalize_key(page_key) in exp_norms or normalize_key(stem) in exp_norms


def _effective_page_index_level(
    requested_mode: str,
    scope_state: str,
    *,
    policy: RelationIndexPolicy | None = None,
    is_explicit_cat: bool = False,
) -> str:
    """Decoupled local index level:

    - `requested_mode == "catalog"` -> `"catalog"`
    - `can_read_body(scope_state)` -> `requested_mode`
    - explicitly catalog-only page -> ALWAYS `"catalog"` (never overridden by global grant!)
    - default-unlisted `catalog_only` + `policy.allow_non_excluded_index=True` -> `requested_mode`
    - otherwise (default safe posture) -> `"catalog"`
    """
    if requested_mode == "catalog":
        return "catalog"
    if can_read_body(scope_state):
        return requested_mode
    if is_explicit_cat:
        return "catalog"
    if policy is not None and policy.allow_non_excluded_index:
        return requested_mode
    return "catalog"


def _page_expose_meta_allowed(
    page_key: str,
    stem: str,
    scope_state: str,
    rules: ScopeRules,
    policy: RelationIndexPolicy | None = None,
) -> bool:
    """Whether discovery metadata (title/aliases/tags/link counts — NEVER body/snippets) may be exposed."""
    if scope_state == "exclude":
        return False
    if can_read_body(scope_state):
        return True
    if not can_catalog(scope_state):
        return False
    if _is_explicit_catalog_only(page_key, stem, rules, policy):
        return False
    return bool(
        policy is not None
        and policy.index_mode != "catalog"
        and policy.allow_non_excluded_index
        and policy.expose_indexed_metadata
    )


def _rebuild_alias_groups(
    conn: sqlite3.Connection,
    rules: ScopeRules | None = None,
    policy: RelationIndexPolicy | None = None,
) -> int:
    """Compute transitive, bidirectional, cycle-safe connected components over exposure-allowed pages."""
    conn.execute("DELETE FROM alias_groups")
    token_to_pages: dict[str, set[str]] = {}
    page_to_tokens: dict[str, set[str]] = {}

    compiled = _CompiledRules(rules, policy) if rules is not None else None
    allowed_pks: set[str] = set()
    for r in conn.execute("SELECT page_key, stem, stem_norm, decoded_norm, scope_state FROM pages").fetchall():
        pk, st_name, st_state = str(r[0]), str(r[1]), str(r[4])
        if compiled is not None:
            lst = compiled.page_visible(pk, st_name)
            if lst == "exclude":
                continue
            if not can_read_body(lst):
                if not can_catalog(lst) or compiled.is_explicit_catalog_only(pk, st_name):
                    continue
                if not (policy is not None and policy.allow_non_excluded_index and policy.expose_indexed_metadata):
                    continue
        elif not can_read_body(st_state):
            continue
        allowed_pks.add(pk)
        toks = {str(r[2]), str(r[3])}
        toks.discard("")
        page_to_tokens.setdefault(pk, set()).update(toks)
        for tk in toks:
            token_to_pages.setdefault(tk, set()).add(pk)

    for r in conn.execute("SELECT page_key, alias_norm FROM aliases").fetchall():
        pk, an = str(r[0]), str(r[1])
        if not an or pk not in allowed_pks:
            continue
        page_to_tokens.setdefault(pk, set()).add(an)
        token_to_pages.setdefault(an, set()).add(pk)

    visited_pages: set[str] = set()
    visited_tokens: set[str] = set()
    gid = 0
    rows_out: list[tuple[int, str, str]] = []

    for start_tok in sorted(token_to_pages.keys()):
        if start_tok in visited_tokens:
            continue
        # Only materialize alias groups that either have >1 member token OR >1 owner page!
        comp_tokens: set[str] = set()
        comp_pages: set[str] = set()
        q: deque[tuple[str, str]] = deque([("t", start_tok)])
        visited_tokens.add(start_tok)
        while q:
            kind, val = q.popleft()
            if kind == "t":
                comp_tokens.add(val)
                for pk in token_to_pages.get(val, ()):
                    if pk not in visited_pages:
                        visited_pages.add(pk)
                        q.append(("p", pk))
            else:
                comp_pages.add(val)
                for tk in page_to_tokens.get(val, ()):
                    if tk not in visited_tokens:
                        visited_tokens.add(tk)
                        q.append(("t", tk))
        if len(comp_tokens) <= 1 and len(comp_pages) <= 1:
            continue
        gid += 1
        for tk in sorted(comp_tokens):
            owners = sorted(token_to_pages.get(tk, ()))
            rows_out.append((gid, tk, json.dumps(owners, ensure_ascii=False)))

    if rows_out:
        conn.executemany(
            "INSERT INTO alias_groups (group_id, member_norm, owner_pages_json) VALUES (?, ?, ?)",
            rows_out,
        )
    return gid


def _resolve_all_refs(conn: sqlite3.Connection, collisions: dict[str, list[str]]) -> dict[str, int]:
    """Batch-resolve every row in `refs` using O(1) in-memory dicts (fast on 13k+ vaults)."""
    by_exact_key: dict[str, str] = {}
    by_rel_noext: dict[str, list[str]] = {}
    by_stem: dict[str, list[str]] = {}
    by_decoded: dict[str, list[str]] = {}
    by_alias: dict[str, list[str]] = {}
    by_block_id: dict[str, list[str]] = {}
    page_scopes: dict[str, str] = {}

    for r in conn.execute(
        "SELECT page_key, stem_norm, decoded_norm, rel_noext_norm, scope_state FROM pages"
    ).fetchall():
        pk = str(r[0])
        by_exact_key[normalize_key(pk)] = pk
        by_rel_noext.setdefault(str(r[3]), []).append(pk)
        by_stem.setdefault(str(r[1]), []).append(pk)
        by_decoded.setdefault(str(r[2]), []).append(pk)
        page_scopes[pk] = str(r[4])

    for r in conn.execute("SELECT page_key, alias_norm FROM aliases").fetchall():
        pk, an = str(r[0]), str(r[1])
        if an:
            lst = by_alias.setdefault(an, [])
            if pk not in lst:
                lst.append(pk)

    for r in conn.execute("SELECT page_key, block_id FROM blocks WHERE block_id != ''").fetchall():
        pk, bid = str(r[0]), str(r[1]).casefold()
        lst = by_block_id.setdefault(bid, [])
        if pk not in lst:
            lst.append(pk)

    stats = {"exact": 0, "encoded": 0, "path": 0, "alias_unique": 0, "alias_ambiguous": 0, "page_ambiguous": 0, "unresolved": 0, "attachments": 0}
    updates: list[tuple[str, str, str, int]] = []

    for r in conn.execute(
        "SELECT id, src_page_key, raw_target, target_norm, ref_kind FROM refs"
    ).fetchall():
        rid = int(r[0])
        src_pk = str(r[1])
        raw_t = str(r[2])
        tn = str(r[3])
        rkind = str(r[4])
        if rkind in ("image", "attachment"):
            stats["attachments"] += 1
            continue

        resolved_pk = ""
        res_kind = "unresolved"
        cands: list[str] = []

        if rkind in ("block_ref", "block_embed"):
            b_hits = by_block_id.get(tn, [])
            if len(b_hits) == 1:
                resolved_pk = b_hits[0]
                res_kind = "exact"
            elif len(b_hits) > 1:
                res_kind = "page_ambiguous"
                cands = sorted(b_hits)
        else:
            # Handle relative Markdown links `./foo.md`, `../bar.md`
            cand_norm = tn
            if rkind in ("md_link", "ref_link"):
                src_dir = os.path.dirname(src_pk.replace("\\", "/"))
                joined = os.path.normpath(os.path.join(src_dir, raw_t.replace("\\", "/"))).replace("\\", "/")
                if joined.lower().endswith(".md"):
                    joined = joined[:-3]
                cand_norm = normalize_key(joined)
                if cand_norm in by_rel_noext:
                    hits = by_rel_noext[cand_norm]
                    if len(hits) == 1:
                        resolved_pk = hits[0]
                        res_kind = "path"
                    else:
                        res_kind = "page_ambiguous"
                        cands = sorted(hits)

            if res_kind == "unresolved":
                if tn in by_exact_key:
                    resolved_pk = by_exact_key[tn]
                    res_kind = "exact"
                elif tn in by_rel_noext:
                    hits = by_rel_noext[tn]
                    if len(hits) == 1:
                        resolved_pk = hits[0]
                        res_kind = "path"
                    else:
                        res_kind = "page_ambiguous"
                        cands = sorted(hits)
                elif tn in by_stem:
                    hits = by_stem[tn]
                    if len(hits) == 1:
                        resolved_pk = hits[0]
                        res_kind = "exact"
                    else:
                        res_kind = "page_ambiguous"
                        cands = sorted(hits)
                elif tn in by_decoded:
                    hits = by_decoded[tn]
                    if len(hits) == 1:
                        resolved_pk = hits[0]
                        res_kind = "encoded"
                    else:
                        res_kind = "page_ambiguous"
                        cands = sorted(hits)
                elif tn in by_alias:
                    hits = sorted(set(by_alias[tn]))
                    if len(hits) == 1:
                        resolved_pk = hits[0]
                        res_kind = "alias_unique"
                    else:
                        res_kind = "alias_ambiguous"
                        cands = hits

        if res_kind in stats:
            stats[res_kind] += 1
        updates.append((resolved_pk, res_kind, json.dumps(cands, ensure_ascii=False), rid))

    if updates:
        conn.executemany(
            "UPDATE refs SET resolved_page_key = ?, resolved_kind = ?, resolved_candidates_json = ? WHERE id = ?",
            updates,
        )
    return stats


class _CompiledRules:
    """O(1) precomputed exact-match sets matching `classify_page()` semantics identically."""

    __slots__ = (
        "excl_exact", "excl_sub", "excl_prefixes",
        "cat_exact", "cat_norms", "core_exact", "core_prefixes", "prog_exact", "ref_exact",
        "policy_cat_norms",
    )

    def __init__(self, rules: ScopeRules, policy: RelationIndexPolicy | None = None) -> None:
        self.excl_exact = frozenset(rules.exclude_pages or ())
        self.excl_sub = tuple(rules.exclude_pages or ())
        self.excl_prefixes = tuple(rules.exclude_prefixes or ())
        self.cat_exact = frozenset(rules.catalog_only_pages or ())
        self.cat_norms = frozenset(normalize_key(p) for p in (rules.catalog_only_pages or ()))
        self.policy_cat_norms = frozenset(
            normalize_key(p) for p in (policy.index_catalog_only_pages if policy is not None else ())
        )
        self.core_exact = frozenset(rules.core_pages or ())
        self.core_prefixes = tuple(p for p in (rules.core_prefixes or ()) if p)
        self.prog_exact = frozenset(rules.progressive_pages or ())
        self.ref_exact = frozenset(rules.reference_pages or ())

    def classify_one(self, page_name: str) -> str:
        if self.excl_exact:
            if page_name in self.excl_exact:
                return "exclude"
            for pat in self.excl_sub:
                if pat in page_name:
                    return "exclude"
        if self.excl_prefixes:
            for pref in self.excl_prefixes:
                if page_name.startswith(pref):
                    return "exclude"
        if page_name in self.cat_exact:
            return "catalog_only"
        if page_name in self.core_exact:
            return "core"
        if self.core_prefixes:
            for pref in self.core_prefixes:
                if page_name.startswith(pref):
                    return "core"
        if page_name in self.prog_exact:
            return "progressive"
        if page_name in self.ref_exact:
            return "reference"
        return "catalog_only"

    def is_explicit_catalog_only(self, page_key: str, stem: str) -> bool:
        if not self.cat_norms and not self.policy_cat_norms:
            return False
        pkn = normalize_key(page_key)
        stn = normalize_key(stem)
        return (
            pkn in self.cat_norms or stn in self.cat_norms
            or pkn in self.policy_cat_norms or stn in self.policy_cat_norms
        )

    def page_visible(self, page_key: str, stem: str) -> str:
        st_k = self.classify_one(page_key)
        if st_k == "exclude":
            return "exclude"
        st_s = self.classify_one(stem)
        if st_s == "exclude":
            return "exclude"
        if self.cat_norms:
            if normalize_key(page_key) in self.cat_norms or normalize_key(stem) in self.cat_norms:
                return "catalog_only"
        if st_k != "catalog_only":
            return st_k
        if "/" in page_key.replace("\\", "/") and st_s in ("core", "progressive", "reference"):
            pk_parts = page_key.replace("\\", "/").split("/")
            if pk_parts[0] != "journals" or len(pk_parts) != 2:
                return "catalog_only"
        return st_s


def _page_visible_for_rules(page_key: str, stem: str, rules: ScopeRules) -> str:
    """Apply live `ScopeRules` strictly most-restrictive-wins across both page_key and stem."""
    return _CompiledRules(rules).page_visible(page_key, stem)


def _safe_unlink_db_family(db_p: Path) -> None:
    for suf in ("", "-wal", "-shm"):
        cand = Path(str(db_p) + suf)
        if cand.exists():
            try:
                cand.unlink()
            except PermissionError as exc:
                raise sqlite3.OperationalError(f"relation_index_locked:{exc}") from exc


def build_or_update_relation_index(
    paths: StoragePaths,
    graph_dir: Path,
    graph_id: str,
    rules: ScopeRules,
    *,
    index_mode: str = "catalog",
    vault_format: str = "auto",
    force_recheck: bool = False,
    full_rebuild: bool = False,
    batch_size: int = _BATCH_SIZE,
    policy: RelationIndexPolicy | None = None,
) -> dict[str, object]:
    """Build or incrementally update `<cache_root>/relations_<graph_id>.sqlite`.

    Zero LLM calls, zero BGE-M3 loading, strictly respects `exclude` (never read/indexed!).
    Uses fast `os.scandir` cached stats and skips global rebuilds when nothing changed.
    """
    t0 = time.perf_counter()
    eff_policy = policy if policy is not None else RelationIndexPolicy(index_mode=index_mode, vault_format=vault_format)
    mode = (index_mode or eff_policy.index_mode or "catalog").strip().lower()
    if mode not in INDEX_MODES:
        return {"ok": False, "error": f"invalid_index_mode:{mode}"}
    eff_policy_for_hash = RelationIndexPolicy(
        index_mode=mode,
        vault_format=vault_format or eff_policy.vault_format,
        allow_non_excluded_index=eff_policy.allow_non_excluded_index,
        expose_indexed_metadata=eff_policy.expose_indexed_metadata,
        index_catalog_only_pages=list(eff_policy.index_catalog_only_pages),
        preferred_pages=dict(eff_policy.preferred_pages),
        auto_refresh_cooldown_s=eff_policy.auto_refresh_cooldown_s,
    )

    db_p = relation_db_path(paths, graph_id)
    compiled = _CompiledRules(rules, eff_policy_for_hash)

    def _is_excl(rel_noext: str, stem: str) -> bool:
        return not can_catalog(compiled.page_visible(rel_noext, stem))

    adm_pol = load_admission_policy(paths, graph_id)
    walk = walk_vault_files(graph_dir, vault_format=vault_format, is_excluded_fn=_is_excl, policy=adm_pol)
    if walk.vault_format == "logseq_db_unsupported":
        return {
            "ok": False,
            "status": "unsupported_format",
            "vault_format": walk.vault_format,
            "warnings": walk.warnings,
            "error": "logseq_db_graph_unsupported",
        }

    root_res = graph_dir.resolve()
    lock_p = db_p.with_suffix(".lock")
    needs_corrupt_rebuild = False
    with file_lock(lock_p, stale_seconds=600.0):
        for attempt in range(2):
            conn: sqlite3.Connection | None = None
            try:
                if (full_rebuild or attempt == 1) and db_p.exists():
                    _safe_unlink_db_family(db_p)
                conn = open_relation_db(db_p, readonly=False)
                assert conn is not None
                old_ver = _get_meta(conn, "index_version")
                if old_ver and old_ver != str(REL_INDEX_VERSION):
                    conn.close()
                    conn = None
                    _safe_unlink_db_family(db_p)
                    conn = open_relation_db(db_p, readonly=False)
                    assert conn is not None
                old_mode = _get_meta(conn, "index_mode", "catalog")
                mode_changed = (old_mode != mode)
                rules_hash = compute_policy_hash(rules, eff_policy_for_hash, admission_policy=adm_pol)
                old_rules_hash = _get_meta(conn, "rules_hash")

                existing_rows = {
                    str(r["page_key"]): {
                        "mtime_ns": int(r["mtime_ns"]),
                        "size_bytes": int(r["size_bytes"]),
                        "scope_state": str(r["scope_state"]),
                        "indexed_level": str(r["indexed_level"]),
                        "meta_fp": str(r["meta_fp"]),
                        "primary_fp": str(r["primary_fp"]),
                    }
                    for r in conn.execute(
                        "SELECT page_key, mtime_ns, size_bytes, scope_state, indexed_level, meta_fp, primary_fp FROM pages"
                    ).fetchall()
                }
                break
            except sqlite3.DatabaseError:
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:
                        pass
                if attempt == 1:
                    return {"ok": False, "status": "corrupt", "error": "relation_index_corrupt_unrecoverable"}
                continue

        try:

            current_keys: set[str] = set()
            allowed_files = []
            excluded_count = 0
            for vf in walk.files:
                st = compiled.page_visible(vf.page_key, vf.stem)
                if not can_catalog(st):
                    excluded_count += 1
                    continue
                current_keys.add(vf.page_key)
                allowed_files.append((vf, st))

            # Remove deleted or newly-excluded pages immediately!
            removed_keys = sorted(set(existing_rows.keys()) - current_keys)
            removed_count = len(removed_keys)
            if removed_keys:
                conn.execute("BEGIN")
                for rk in removed_keys:
                    _clear_page_children(conn, rk)
                    conn.execute("DELETE FROM pages WHERE page_key = ?", (rk,))
                conn.commit()

            # Determine pages needing indexing/refresh using cached scandir stat (0 extra syscalls!)
            to_process = []
            skipped_unchanged = 0
            for vf, st in allowed_files:
                prev = existing_rows.get(vf.page_key)
                is_exp_cat = compiled.is_explicit_catalog_only(vf.page_key, vf.stem)
                need_level = _effective_page_index_level(mode, st, policy=eff_policy_for_hash, is_explicit_cat=is_exp_cat)
                if vf.mtime_ns or vf.size_bytes:
                    f_mtime_ns, f_size = vf.mtime_ns, vf.size_bytes
                else:
                    try:
                        fst = vf.abs_path.stat()
                        f_mtime_ns, f_size = fst.st_mtime_ns, fst.st_size
                    except OSError:
                        continue
                same_meta = (
                    prev is not None
                    and not force_recheck
                    and prev["mtime_ns"] == f_mtime_ns
                    and prev["size_bytes"] == f_size
                    and prev["indexed_level"] == need_level
                    and prev["scope_state"] == st
                )
                if same_meta:
                    skipped_unchanged += 1
                    continue
                to_process.append((vf, st, need_level, f_mtime_ns, f_size))

            # Fast pure no-op exit: avoid redundant BEGIN/COMMIT & global rebuilds when NOTHING changed!
            old_build_state = _get_meta(conn, "build_state")
            if (
                not to_process
                and not removed_keys
                and not mode_changed
                and not full_rebuild
                and old_rules_hash == rules_hash
                and old_build_state == "ok"
            ):
                _set_meta(conn, "last_sweep_at", str(time.time()))
                conn.commit()
                elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
                return {
                    "ok": True,
                    "status": "ok",
                    "graph_id": graph_id,
                    "vault_format": walk.vault_format,
                    "index_mode": mode,
                    "index_version": REL_INDEX_VERSION,
                    "total_indexed_pages": len(allowed_files),
                    "processed_count": 0,
                    "skipped_unchanged": skipped_unchanged,
                    "removed_count": 0,
                    "skipped_mid_edit": 0,
                    "failed_count": 0,
                    "collision_count": len(walk.collisions),
                    "noop_fast_path": True,
                    "elapsed_ms": elapsed_ms,
                    "db_bytes": db_p.stat().st_size if db_p.exists() else 0,
                    "llm_called": False,
                    "semantic_model_loaded": False,
                    "warnings": walk.warnings[:20],
                }

            _set_meta(conn, "build_state", "in_progress")
            _set_meta(conn, "index_version", str(REL_INDEX_VERSION))
            _set_meta(conn, "graph_id", graph_id)
            _set_meta(conn, "vault_format", walk.vault_format)
            _set_meta(conn, "index_mode", mode)
            _set_meta(conn, "rules_hash", rules_hash)
            conn.commit()

            processed = 0
            failed = 0
            meta_changed = bool(removed_count or mode_changed or (old_rules_hash != rules_hash))
            skipped_mid_edit = 0

            for start in range(0, len(to_process), batch_size):
                batch = to_process[start : start + batch_size]
                conn.execute("BEGIN")
                for vf, st, need_level, mtime_ns, size_bytes in batch:
                    prev = existing_rows.get(vf.page_key)
                    stem_norm = normalize_key(vf.stem)
                    dec_norm = normalize_key(vf.decoded_name)
                    rel_noext = vf.rel_path[:-3] if vf.rel_path.lower().endswith(".md") else vf.rel_path
                    rel_norm = normalize_key(rel_noext)

                    if need_level == "catalog":
                        _clear_page_children(conn, vf.page_key)
                        conn.execute(
                            """
                            INSERT OR REPLACE INTO pages
                                (page_key, rel_path, stem, decoded_name, stem_norm, decoded_norm, rel_noext_norm,
                                 section, is_journal, journal_date, page_format, scope_state, role_hint,
                                 size_bytes, mtime_ns, indexed_level, parse_status)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'catalog', 'ok')
                            """,
                            (
                                vf.page_key, vf.rel_path, vf.stem, vf.decoded_name, stem_norm, dec_norm, rel_norm,
                                vf.section, 1 if vf.is_journal else 0, vf.journal_date, walk.vault_format,
                                st, "journal" if vf.is_journal else "catalog", size_bytes, mtime_ns,
                            ),
                        )
                        processed += 1
                        meta_changed = True
                        continue

                    try:
                        # On-read safety guard (runs ONLY for changed files being opened!)
                        if _is_reparse_or_symlink(vf.abs_path):
                            skipped_mid_edit += 1
                            continue
                        if not _is_within_root(vf.abs_path.resolve(), root_res):
                            skipped_mid_edit += 1
                            continue
                        allow_snippets = can_read_body(st)
                        if need_level == "metadata":
                            raw_hdr = _read_header_only(vf.abs_path)
                            # Mid-scan concurrent edit guard
                            fst2 = vf.abs_path.stat()
                            if fst2.st_mtime_ns != mtime_ns or fst2.st_size != size_bytes:
                                skipped_mid_edit += 1
                                continue
                            hdr = parse_header_metadata(raw_hdr)
                            meta_fp = hashlib.sha256(
                                repr((hdr.title, [(a[0], a[1]) for a in hdr.aliases], [t[0] for t in hdr.tags])).encode("utf-8")
                            ).hexdigest()[:16]
                            _clear_page_children(conn, vf.page_key)
                            conn.execute(
                                """
                                INSERT OR REPLACE INTO pages
                                    (page_key, rel_path, stem, decoded_name, stem_norm, decoded_norm, rel_noext_norm,
                                     title, title_norm, section, is_journal, journal_date, page_format, scope_state,
                                     role_hint, size_bytes, mtime_ns, meta_fp, indexed_level, parse_status, parse_warnings_json)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'metadata', 'ok', ?)
                                """,
                                (
                                    vf.page_key, vf.rel_path, vf.stem, vf.decoded_name, stem_norm, dec_norm, rel_norm,
                                    hdr.title, normalize_key(hdr.title), vf.section,
                                    1 if vf.is_journal else 0, vf.journal_date, hdr.page_format, st,
                                    "journal" if vf.is_journal else ("alias_stub" if hdr.aliases else "content"),
                                    size_bytes, mtime_ns, meta_fp, json.dumps(hdr.warnings, ensure_ascii=False),
                                ),
                            )
                            safe_props = [
                                (vf.page_key, pk, pv, lno)
                                for pk, pv, lno in hdr.props
                                if allow_snippets or pk.casefold() in _PUBLIC_HEADER_PROP_KEYS
                            ]
                            if safe_props:
                                conn.executemany(
                                    "INSERT INTO page_props (page_key, prop_key, prop_val, source_line) VALUES (?, ?, ?, ?)",
                                    safe_props,
                                )
                            if hdr.aliases:
                                conn.executemany(
                                    "INSERT INTO aliases (page_key, alias_raw, alias_norm, prop_key, source_line) VALUES (?, ?, ?, ?, ?)",
                                    [(vf.page_key, ar, normalize_key(ar), pk, lno) for ar, pk, lno in hdr.aliases if normalize_key(ar)],
                                )
                            if hdr.tags:
                                tag_rows = []
                                for tr, orig, lno in hdr.tags:
                                    tn = normalize_tag(tr)
                                    if tn:
                                        tag_rows.append((vf.page_key, tr, tn, tn.rsplit("/", 1)[0] if "/" in tn else "", orig, lno, "", ""))
                                if tag_rows:
                                    conn.executemany(
                                        "INSERT INTO tags (page_key, tag_raw, tag_norm, parent_tag_norm, origin, source_line, block_id, heading_path) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                                        tag_rows,
                                    )
                            if prev is None or prev["meta_fp"] != meta_fp or prev["indexed_level"] != "metadata":
                                meta_changed = True
                        else:
                            # Level C: structure (full local stream, zero body copy into DB; short snippets ONLY for body-allowed scopes!)
                            raw_full = vf.abs_path.read_text(encoding="utf-8")
                            fst2 = vf.abs_path.stat()
                            if fst2.st_mtime_ns != mtime_ns or fst2.st_size != size_bytes:
                                skipped_mid_edit += 1
                                continue
                            doc = parse_document(raw_full, is_journal=vf.is_journal)
                            hdr = doc.header
                            allow_snippets = can_read_body(st)
                            _clear_page_children(conn, vf.page_key)
                            img_cnt = sum(1 for r in doc.refs if r.ref_kind == "image")
                            emb_cnt = sum(1 for r in doc.refs if r.is_embed and r.ref_kind != "image")
                            out_cnt = sum(1 for r in doc.refs if r.ref_kind not in ("image", "attachment"))
                            conn.execute(
                                """
                                INSERT OR REPLACE INTO pages
                                    (page_key, rel_path, stem, decoded_name, stem_norm, decoded_norm, rel_noext_norm,
                                     title, title_norm, section, is_journal, journal_date, page_format, scope_state,
                                     role_hint, size_bytes, mtime_ns, primary_fp, meta_fp, char_count, body_non_meta_chars,
                                     is_empty, is_stub, image_count, embed_count, out_link_count,
                                     indexed_level, parse_status, parse_warnings_json)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'structure', 'ok', ?)
                                """,
                                (
                                    vf.page_key, vf.rel_path, vf.stem, vf.decoded_name, stem_norm, dec_norm, rel_norm,
                                    hdr.title, normalize_key(hdr.title), vf.section,
                                    1 if vf.is_journal else 0, vf.journal_date, hdr.page_format, st,
                                    doc.role_hint, size_bytes, mtime_ns, doc.primary_fp, doc.meta_fp,
                                    doc.char_count, doc.body_non_meta_chars,
                                    1 if doc.is_empty else 0, 1 if doc.is_stub else 0,
                                    img_cnt, emb_cnt, out_cnt,
                                    json.dumps(doc.warnings, ensure_ascii=False),
                                ),
                            )
                            safe_struct_props = [
                                (vf.page_key, pk, pv, lno)
                                for pk, pv, lno in hdr.props
                                if allow_snippets or pk.casefold() in _PUBLIC_HEADER_PROP_KEYS
                            ]
                            if safe_struct_props:
                                conn.executemany(
                                    "INSERT INTO page_props (page_key, prop_key, prop_val, source_line) VALUES (?, ?, ?, ?)",
                                    safe_struct_props,
                                )
                            if hdr.aliases:
                                conn.executemany(
                                    "INSERT INTO aliases (page_key, alias_raw, alias_norm, prop_key, source_line) VALUES (?, ?, ?, ?, ?)",
                                    [(vf.page_key, ar, normalize_key(ar), pk, lno) for ar, pk, lno in hdr.aliases if normalize_key(ar)],
                                )
                            if doc.tags:
                                conn.executemany(
                                    "INSERT INTO tags (page_key, tag_raw, tag_norm, parent_tag_norm, origin, source_line, block_id, heading_path) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                                    [(vf.page_key, t.tag_raw, t.tag_norm, t.parent_tag_norm, t.origin, t.line_no, t.block_id, t.heading_path if allow_snippets else "") for t in doc.tags],
                                )
                            if doc.blocks:
                                conn.executemany(
                                    "INSERT OR REPLACE INTO blocks (page_key, line_no, end_line_no, parent_line_no, depth, block_id, block_id_kind, heading_path, is_task, is_struck, has_image, snippet) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                    [
                                        (
                                            vf.page_key, b.line_no, b.end_line_no, b.parent_line_no, b.depth,
                                            b.block_id, b.block_id_kind, b.heading_path if allow_snippets else "",
                                            1 if b.is_task else 0, 1 if b.is_struck else 0, 1 if b.has_image else 0,
                                            (b.text[:_SNIPPET_MAX] if allow_snippets else ""),
                                        )
                                        for b in doc.blocks
                                    ],
                                )
                            if doc.refs:
                                conn.executemany(
                                    "INSERT INTO refs (src_page_key, src_line, src_block_id, src_heading_path, raw_target, target_norm, display_text, sub_target, ref_kind, is_embed) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                    [
                                        (
                                            vf.page_key, rf.src_line, rf.src_block_id,
                                            rf.src_heading_path if allow_snippets else "",
                                            rf.raw_target, rf.target_norm,
                                            rf.display_text if allow_snippets else "",
                                            rf.sub_target if allow_snippets else "",
                                            rf.ref_kind, 1 if rf.is_embed else 0,
                                        )
                                        for rf in doc.refs
                                    ],
                                )
                            att_rows = []
                            for rf in doc.refs:
                                if rf.ref_kind in ("image", "attachment"):
                                    rel_att, att_st = _resolve_attachment_path(graph_dir, vf.abs_path, rf.raw_target)
                                    ext = Path(rf.raw_target).suffix.lower()
                                    att_rows.append((vf.page_key, rf.raw_target, rel_att, ext, 1 if rf.ref_kind == "image" else 0, rf.display_text if allow_snippets else "", rf.src_line, rf.src_block_id, att_st))
                            if att_rows:
                                conn.executemany(
                                    "INSERT INTO attachments (page_key, raw_target, rel_posix_path, ext, is_image, display_hint, line_no, block_id, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                    att_rows,
                                )
                            if prev is None or prev["primary_fp"] != doc.primary_fp or prev["indexed_level"] != "structure":
                                meta_changed = True
                        processed += 1
                    except (OSError, UnicodeDecodeError) as exc:
                        failed += 1
                        conn.execute(
                            """
                            INSERT OR REPLACE INTO pages
                                (page_key, rel_path, stem, decoded_name, stem_norm, decoded_norm, rel_noext_norm,
                                 section, is_journal, journal_date, scope_state, role_hint,
                                 size_bytes, mtime_ns, indexed_level, parse_status, parse_warnings_json)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'unknown', ?, ?, ?, 'read_failed', ?)
                            """,
                            (
                                vf.page_key, vf.rel_path, vf.stem, vf.decoded_name, stem_norm, dec_norm, rel_norm,
                                vf.section, 1 if vf.is_journal else 0, vf.journal_date, st,
                                size_bytes, mtime_ns, need_level, json.dumps([f"read_error:{type(exc).__name__}"]),
                            ),
                        )
                conn.execute(
                    "INSERT OR REPLACE INTO index_progress (key, value) VALUES ('last_batch_end', ?)",
                    (str(min(start + batch_size, len(to_process))),),
                )
                conn.commit()

            # Recompute alias groups & resolve refs when anything structural changed (or first build)
            group_count = 0
            ref_stats: dict[str, int] = {}
            if meta_changed or full_rebuild or _get_meta(conn, "build_state") != "ok":
                conn.execute("BEGIN")
                group_count = _rebuild_alias_groups(conn, rules=rules, policy=eff_policy_for_hash)
                if mode == "structure":
                    ref_stats = _resolve_all_refs(conn, walk.collisions)
                conn.commit()
            else:
                group_count = int(conn.execute("SELECT COUNT(DISTINCT group_id) FROM alias_groups").fetchone()[0])

            elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
            total_pages = int(conn.execute("SELECT COUNT(*) FROM pages").fetchone()[0])
            alias_count = int(conn.execute("SELECT COUNT(*) FROM aliases").fetchone()[0])
            tag_count = int(conn.execute("SELECT COUNT(*) FROM tags").fetchone()[0])
            ref_count = int(conn.execute("SELECT COUNT(*) FROM refs").fetchone()[0])
            summary = {
                "ok": True,
                "status": "ok" if failed == 0 else "partial",
                "graph_id": graph_id,
                "vault_format": walk.vault_format,
                "index_mode": mode,
                "index_version": REL_INDEX_VERSION,
                "total_indexed_pages": total_pages,
                "processed_count": processed,
                "skipped_unchanged": skipped_unchanged,
                "removed_count": removed_count,
                "skipped_mid_edit": skipped_mid_edit,
                "failed_count": failed,
                "alias_count": alias_count,
                "alias_group_count": group_count,
                "tag_count": tag_count,
                "ref_count": ref_count,
                "ref_resolution": ref_stats,
                "collision_count": len(walk.collisions),
                "admission_stats": walk.admission_stats.to_compact_dict(),
                "elapsed_ms": elapsed_ms,
                "db_bytes": db_p.stat().st_size if db_p.exists() else 0,
                "llm_called": False,
                "semantic_model_loaded": False,
                "warnings": walk.warnings[:20],
            }
            _set_meta(conn, "build_state", summary["status"])
            _set_meta(conn, "last_build_at", _now_iso())
            _set_meta(conn, "last_sweep_at", str(time.time()))
            _set_meta(conn, "admission_hash", compute_admission_hash(adm_pol, vault_format=walk.vault_format))
            _set_meta(conn, "admission_stats_json", json.dumps(walk.admission_stats.to_compact_dict(), ensure_ascii=False))
            _set_meta(conn, "last_scan_summary_json", json.dumps(summary, ensure_ascii=False))
            conn.commit()
            return summary
        except sqlite3.DatabaseError:
            try:
                conn.close()
            except Exception:
                pass
            if not full_rebuild:
                needs_corrupt_rebuild = True
            else:
                return {"ok": False, "status": "corrupt", "error": "relation_index_corrupt_unrecoverable"}
        finally:
            try:
                conn.close()
            except Exception:
                pass
    if needs_corrupt_rebuild:
        return build_or_update_relation_index(
            paths, graph_dir, graph_id, rules,
            index_mode=mode, vault_format=vault_format,
            force_recheck=True, full_rebuild=True, batch_size=batch_size,
            policy=eff_policy_for_hash,
        )


def get_relation_index_status(
    paths: StoragePaths,
    graph_id: str,
    rules: ScopeRules | None = None,
    *,
    policy: RelationIndexPolicy | None = None,
) -> dict[str, object]:
    """Read-only status check (never creates or scans DB; filters counts against live rules & policy)."""
    db_p = relation_db_path(paths, graph_id)
    eff_pol = policy if policy is not None else load_relation_policy(paths, graph_id)
    if not db_p.is_file():
        return {
            "ok": True,
            "exists": False,
            "status": "not_built",
            "graph_id": graph_id,
            "index_mode": eff_pol.index_mode,
            "policy": eff_pol.to_dict(),
        }
    conn = open_relation_db(db_p, readonly=True)
    if conn is None:
        return {"ok": True, "exists": True, "status": "corrupt", "needs_rebuild": True, "graph_id": graph_id}
    try:
        ver = _get_meta(conn, "index_version")
        adm_pol_st = load_admission_policy(paths, graph_id)
        cur_rules_hash = compute_policy_hash(rules, eff_pol, admission_policy=adm_pol_st) if rules is not None else ""
        saved_rules_hash = _get_meta(conn, "rules_hash")
        saved_adm_stats: dict[str, object] = {}
        try:
            raw_adm = _get_meta(conn, "admission_stats_json", "")
            if raw_adm:
                loaded_adm = json.loads(raw_adm)
                if isinstance(loaded_adm, dict):
                    saved_adm_stats = loaded_adm
        except json.JSONDecodeError:
            saved_adm_stats = {}
        body_pages_n = 0
        disc_pages_n = 0
        cat_only_n = 0
        if rules is not None:
            compiled = _CompiledRules(rules, eff_pol)
            vis_cat: set[str] = set()
            vis_exp: set[str] = set()
            for pr in conn.execute("SELECT page_key, stem, indexed_level FROM pages").fetchall():
                pk, st_name, ilvl = str(pr[0]), str(pr[1]), str(pr[2])
                lst = compiled.page_visible(pk, st_name)
                if not can_catalog(lst):
                    continue
                vis_cat.add(pk)
                if can_read_body(lst):
                    body_pages_n += 1
                    vis_exp.add(pk)
                elif (
                    not compiled.is_explicit_catalog_only(pk, st_name)
                    and eff_pol.allow_non_excluded_index
                    and eff_pol.expose_indexed_metadata
                ):
                    disc_pages_n += 1
                    if ilvl != "catalog":
                        vis_exp.add(pk)
                else:
                    cat_only_n += 1
            total = len(vis_cat)
            if vis_exp:
                bph = ",".join("?" for _ in vis_exp)
                bt = tuple(vis_exp)
                aliases = int(conn.execute(f"SELECT COUNT(*) FROM aliases WHERE page_key IN ({bph})", bt).fetchone()[0])
                tags = int(conn.execute(f"SELECT COUNT(*) FROM tags WHERE page_key IN ({bph})", bt).fetchone()[0])
                refs = int(conn.execute(f"SELECT COUNT(*) FROM refs WHERE src_page_key IN ({bph})", bt).fetchone()[0])
                unres = int(conn.execute(f"SELECT COUNT(*) FROM refs WHERE src_page_key IN ({bph}) AND resolved_kind = 'unresolved' AND ref_kind NOT IN ('image','attachment')", bt).fetchone()[0])
                ambig = int(conn.execute(f"SELECT COUNT(*) FROM refs WHERE src_page_key IN ({bph}) AND resolved_kind IN ('alias_ambiguous','page_ambiguous')", bt).fetchone()[0])
                groups = int(conn.execute(f"SELECT COUNT(DISTINCT page_key) FROM aliases WHERE page_key IN ({bph})", bt).fetchone()[0])
            else:
                aliases = tags = refs = unres = ambig = groups = 0
        else:
            total = int(conn.execute("SELECT COUNT(*) FROM pages").fetchone()[0])
            aliases = int(conn.execute("SELECT COUNT(*) FROM aliases").fetchone()[0])
            groups = int(conn.execute("SELECT COUNT(DISTINCT group_id) FROM alias_groups").fetchone()[0])
            tags = int(conn.execute("SELECT COUNT(*) FROM tags").fetchone()[0])
            refs = int(conn.execute("SELECT COUNT(*) FROM refs").fetchone()[0])
            unres = int(conn.execute("SELECT COUNT(*) FROM refs WHERE resolved_kind = 'unresolved' AND ref_kind NOT IN ('image','attachment')").fetchone()[0])
            ambig = int(conn.execute("SELECT COUNT(*) FROM refs WHERE resolved_kind IN ('alias_ambiguous','page_ambiguous')").fetchone()[0])
        last_sweep_raw = _get_meta(conn, "last_sweep_at", "")
        sweep_age_s: float | None = None
        if last_sweep_raw:
            try:
                sweep_age_s = round(max(0.0, time.time() - float(last_sweep_raw)), 1)
            except ValueError:
                sweep_age_s = None
        return {
            "ok": True,
            "exists": True,
            "status": _get_meta(conn, "build_state", "unknown"),
            "graph_id": graph_id,
            "index_version": int(ver) if ver.isdigit() else 0,
            "needs_rebuild": ver != str(REL_INDEX_VERSION),
            "rules_changed_since_build": bool(cur_rules_hash and saved_rules_hash and cur_rules_hash != saved_rules_hash),
            "vault_format": _get_meta(conn, "vault_format"),
            "index_mode": _get_meta(conn, "index_mode", "catalog"),
            "policy": eff_pol.to_dict(),
            "last_build_at": _get_meta(conn, "last_build_at"),
            "freshness": {
                "last_sweep_age_s": sweep_age_s,
                "cooldown_s": eff_pol.auto_refresh_cooldown_s,
                "stale_policy_change": bool(cur_rules_hash and saved_rules_hash and cur_rules_hash != saved_rules_hash),
            },
            "total_indexed_pages": total,
            "body_authorized_pages": body_pages_n,
            "discovery_indexed_pages": disc_pages_n,
            "catalog_only_pages": cat_only_n,
            "alias_count": aliases,
            "alias_group_count": groups,
            "tag_count": tags,
            "ref_count": refs,
            "unresolved_ref_count": unres,
            "ambiguous_ref_count": ambig,
            "admission_stats": saved_adm_stats,
            "db_bytes": db_p.stat().st_size,
        }
    except sqlite3.Error:
        return {"ok": True, "exists": True, "status": "corrupt", "needs_rebuild": True, "graph_id": graph_id}
    finally:
        conn.close()


def _is_page_allowed(
    conn: sqlite3.Connection,
    pk: str,
    rules: ScopeRules,
    policy: RelationIndexPolicy | None = None,
) -> tuple[bool, bool, str]:
    """Return `(can_catalog_flag, can_read_body_flag, live_scope_state)`."""
    r = conn.execute("SELECT stem FROM pages WHERE page_key = ?", (pk,)).fetchone()
    stem = str(r[0]) if r else pk
    st = _page_visible_for_rules(pk, stem, rules)
    return can_catalog(st), can_read_body(st), st


def _is_page_meta_exposed(
    conn: sqlite3.Connection,
    pk: str,
    rules: ScopeRules,
    policy: RelationIndexPolicy | None = None,
) -> tuple[bool, bool, bool, str]:
    """Return `(can_cat, can_body, can_expose_meta, live_scope_state)`."""
    r = conn.execute("SELECT stem FROM pages WHERE page_key = ?", (pk,)).fetchone()
    stem = str(r[0]) if r else pk
    st = _page_visible_for_rules(pk, stem, rules)
    ok_cat = can_catalog(st)
    ok_body = can_read_body(st)
    ok_exp = _page_expose_meta_allowed(pk, stem, st, rules, policy)
    return ok_cat, ok_body, ok_exp, st


def resolve_target_in_index(
    conn: sqlite3.Connection,
    target: str,
    rules: ScopeRules,
    *,
    preferred_pages: dict[str, str] | None = None,
    policy: RelationIndexPolicy | None = None,
) -> dict[str, object]:
    """Resolve a page name, path, or alias honoring live body rules AND decoupled discovery policy."""
    raw = (target or "").strip()
    tn = normalize_key(raw)
    if not tn:
        return {"resolution": "not_found", "matches": [], "alias_group_peers": [], "aliases": []}

    def _pack_page(row: sqlite3.Row, basis: str) -> dict[str, object] | None:
        pk = str(row["page_key"])
        ok_cat, ok_body, ok_exp, live_st = _is_page_meta_exposed(conn, pk, rules, policy)
        if not ok_cat:
            return None
        info: dict[str, object] = {
            "page_key": pk,
            "rel_path": str(row["rel_path"]),
            "decoded_name": str(row["decoded_name"]),
            "scope_state": live_st,
            "body_allowed": ok_body,
            "match_basis": basis,
        }
        if ok_body:
            info.update({
                "title": str(row["title"]),
                "role_hint": str(row["role_hint"]),
                "is_empty": bool(row["is_empty"]),
                "is_stub": bool(row["is_stub"]),
                "body_non_meta_chars": int(row["body_non_meta_chars"]),
            })
        elif ok_exp:
            # Explicit discovery-only metadata: NEVER body text, snippets, or custom props!
            info.update({
                "discovery_only": True,
                "title": str(row["title"]),
                "role_hint": str(row["role_hint"]),
                "is_empty": bool(row["is_empty"]),
                "is_stub": bool(row["is_stub"]),
                "body_non_meta_chars": int(row["body_non_meta_chars"]),
                "action_hint": "request_body_authorization_to_read",
            })
        return info

    # 1. Direct path / page_key / stem / decoded match
    direct_rows = conn.execute(
        """
        SELECT * FROM pages
        WHERE page_key = ? OR lower(rel_noext_norm) = ? OR stem_norm = ? OR decoded_norm = ?
        ORDER BY page_key
        """,
        (raw, tn, tn, tn),
    ).fetchall()
    direct_matches = []
    seen_pk: set[str] = set()
    for dr in direct_rows:
        pk = str(dr["page_key"])
        if pk in seen_pk:
            continue
        basis = "exact_path" if (pk == raw or str(dr["rel_noext_norm"]) == tn) else ("exact_name" if str(dr["stem_norm"]) == tn else "decoded_name")
        packed = _pack_page(dr, basis)
        if packed is not None:
            direct_matches.append(packed)
            seen_pk.add(pk)

    # 2. Alias declarations matching `tn` (body-allowed OR explicitly granted discovery-only — NEVER exclude or explicit catalog_only!)
    alias_rows = conn.execute(
        """
        SELECT DISTINCT p.*, a.alias_raw, a.prop_key
        FROM aliases a
        JOIN pages p ON p.page_key = a.page_key
        WHERE a.alias_norm = ?
        ORDER BY p.page_key
        """,
        (tn,),
    ).fetchall()
    alias_matches = []
    for ar in alias_rows:
        pk = str(ar["page_key"])
        if pk in seen_pk:
            continue
        ok_cat, _ok_body, ok_exp, _ = _is_page_meta_exposed(conn, pk, rules, policy)
        if not ok_cat or not ok_exp:
            continue
        packed = _pack_page(ar, f"alias:{ar['prop_key']}:{ar['alias_raw']}")
        if packed is not None:
            alias_matches.append(packed)
            seen_pk.add(pk)

    all_matches = direct_matches + alias_matches
    if not all_matches:
        return {"resolution": "not_found", "matches": [], "alias_group_peers": [], "aliases": []}

    # Compute transitive alias-group reachability LIVE strictly over currently `ok_exp` pages
    # using indexed lookups (O(component size), <15ms on 13k vaults; zero hidden bridging via `exclude`/explicit `catalog_only`).
    live_exp_matches = [
        str(m["page_key"]) for m in all_matches
        if m.get("body_allowed") or m.get("discovery_only")
    ]
    group_aliases: list[str] = []
    group_peers: list[dict[str, object]] = []
    seen_peer = set(seen_pk)
    if live_exp_matches:
        vis_p: set[str] = set(live_exp_matches)
        vis_t: set[str] = set()
        page_row_cache: dict[str, sqlite3.Row] = {}
        perm_cache: dict[str, bool] = {pk_m: True for pk_m in live_exp_matches}
        q: deque[tuple[str, str]] = deque(("p", pk_m) for pk_m in live_exp_matches)
        max_bfs_nodes = 256
        while q and (len(vis_p) + len(vis_t)) < max_bfs_nodes:
            kind, val = q.popleft()
            if kind == "p":
                prow = page_row_cache.get(val)
                if prow is None:
                    prow = conn.execute("SELECT * FROM pages WHERE page_key = ?", (val,)).fetchone()
                    if prow is not None:
                        page_row_cache[val] = prow
                toks: set[str] = set()
                if prow is not None:
                    if prow["stem_norm"]:
                        toks.add(str(prow["stem_norm"]))
                    if prow["decoded_norm"]:
                        toks.add(str(prow["decoded_norm"]))
                for ar in conn.execute("SELECT alias_norm FROM aliases WHERE page_key = ?", (val,)).fetchall():
                    if ar[0]:
                        toks.add(str(ar[0]))
                for tk in toks:
                    if tk not in vis_t:
                        vis_t.add(tk)
                        q.append(("t", tk))
            else:
                owner_pks: set[str] = set()
                for pr in conn.execute(
                    "SELECT page_key FROM pages WHERE stem_norm = ? OR decoded_norm = ?",
                    (val, val),
                ).fetchall():
                    owner_pks.add(str(pr[0]))
                for ar in conn.execute("SELECT page_key FROM aliases WHERE alias_norm = ?", (val,)).fetchall():
                    owner_pks.add(str(ar[0]))
                for opk in owner_pks:
                    if opk in vis_p:
                        continue
                    allowed = perm_cache.get(opk)
                    if allowed is None:
                        ok_c, _ok_b, ok_e, _ = _is_page_meta_exposed(conn, opk, rules, policy)
                        allowed = bool(ok_c and ok_e)
                        perm_cache[opk] = allowed
                    if allowed:
                        vis_p.add(opk)
                        q.append(("p", opk))
        if len(vis_p) > 1 or len(vis_t) > 1:
            group_aliases = sorted(vis_t)
            for opk in sorted(vis_p):
                if opk in seen_peer:
                    continue
                seen_peer.add(opk)
                prow = page_row_cache.get(opk) or conn.execute("SELECT * FROM pages WHERE page_key = ?", (opk,)).fetchone()
                if prow is not None:
                    pinfo = _pack_page(prow, "alias_group_peer")
                    if pinfo is not None:
                        group_peers.append(pinfo)

    # Check if user specified a preferred canonical page for this alias key
    preferred = (preferred_pages or {}).get(tn)
    if preferred:
        for m in all_matches:
            if m["page_key"] == preferred:
                m["preferred"] = True

    if len(direct_matches) == 1 and not alias_matches:
        resolution = "exact_with_group_peers" if group_peers else "exact"
    elif len(direct_matches) == 1 and alias_matches:
        d0 = direct_matches[0]
        resolution = "stub_plus_alias_owners" if (d0.get("is_empty") or d0.get("is_stub")) else "direct_and_alias_coexist"
    elif len(direct_matches) > 1:
        resolution = "page_ambiguous"
    elif len(alias_matches) == 1:
        resolution = "alias_unique"
    else:
        resolution = "alias_ambiguous"

    return {
        "resolution": resolution,
        "matches": all_matches,
        "alias_group_peers": group_peers,
        "aliases": sorted(set(group_aliases)),
    }


def query_target_overview(
    paths: StoragePaths,
    graph_id: str,
    target: str,
    rules: ScopeRules,
    *,
    state_conn: sqlite3.Connection | None = None,
    preferred_pages: dict[str, str] | None = None,
    max_chars: int = 1800,
    include_backlinks: bool = False,
    policy: RelationIndexPolicy | None = None,
    backlink_offset: int = 0,
    backlink_limit: int = 40,
    scan_budget: int = 600,
) -> dict[str, object]:
    """Single low-token L1 overview query (zero LLM, zero BGE-M3, <100ms target)."""
    t0 = time.perf_counter()
    db_p = relation_db_path(paths, graph_id)
    conn = open_relation_db(db_p, readonly=True)
    if conn is None:
        return {"ok": False, "status": "relation_index_missing", "error": "run_index_build_first"}
    try:
        resolved = resolve_target_in_index(conn, target, rules, preferred_pages=preferred_pages, policy=policy)
        matches = resolved["matches"]  # type: ignore[assignment]
        primary_keys = [str(m["page_key"]) for m in matches if m.get("body_allowed")]
        exp_keys = [str(m["page_key"]) for m in matches if m.get("body_allowed") or m.get("discovery_only")]
        if not matches:
            # v0.13.0: Check authorized explicit refs for virtual / unmaterialized concept pages
            # (e.g. `[[Concept]]` cited across notes without a standalone `.md` file — zero Tine dependency!).
            # Hard privacy guard: never reveal backlinks if the target name, stem, or alias maps to an `exclude` page.
            if classify_page(target, rules) == "exclude":
                return {
                    "ok": True,
                    "target": target,
                    "resolution": "not_found",
                    "matches": [],
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
                    "llm_called": False,
                    "semantic_model_loaded": False,
                }
            tn_q = normalize_key(target)
            if tn_q:
                ex_rows = conn.execute(
                    "SELECT page_key, decoded_name FROM pages WHERE decoded_norm = ? OR stem_norm = ? OR rel_noext_norm = ?",
                    (tn_q, tn_q, tn_q),
                ).fetchall()
                ex_alias_rows = conn.execute(
                    "SELECT page_key FROM aliases WHERE alias_norm = ?",
                    (tn_q,),
                ).fetchall()
                if any(
                    classify_page(str(pk), rules) == "exclude" or classify_page(str(dn), rules) == "exclude"
                    for pk, dn in ex_rows
                ) or any(classify_page(str(pk), rules) == "exclude" for (pk,) in ex_alias_rows):
                    return {
                        "ok": True,
                        "target": target,
                        "resolution": "not_found",
                        "matches": [],
                        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
                        "llm_called": False,
                        "semantic_model_loaded": False,
                    }
            vc_backlinks: list[dict[str, object]] = []
            vc_pages: set[str] = set()
            vc_has_more = False
            vc_next_offset: int | None = None
            eff_bl_off = max(0, int(backlink_offset))
            eff_bl_lim = max(1, min(100, int(backlink_limit)))
            eff_scan_cap = max(eff_bl_lim, min(2000, int(scan_budget)))
            if tn_q:
                # Bounded cursor-based scan: unauthorized rows are skipped silently without counting
                # against authorized `LIMIT`, so valid backlinks past 120+ excluded rows are still found!
                cursor_pg = ""
                cursor_ln = -1
                scanned = 0
                auth_seen_total = 0
                seen_vc: set[tuple[str, int]] = set()
                chunk_size = 120
                exhausted = False
                while scanned < eff_scan_cap and len(vc_backlinks) < eff_bl_lim:
                    vc_rows = conn.execute(
                        """
                        SELECT r.src_page_key, r.src_line, r.src_block_id, r.src_heading_path,
                               r.ref_kind, r.raw_target, b.snippet
                        FROM refs r
                        LEFT JOIN blocks b ON b.page_key = r.src_page_key AND b.line_no = r.src_line
                        WHERE r.target_norm = ? AND r.resolved_page_key = '' AND r.ref_kind NOT IN ('image', 'attachment')
                          AND (r.src_page_key > ? OR (r.src_page_key = ? AND r.src_line > ?))
                        ORDER BY r.src_page_key, r.src_line
                        LIMIT ?
                        """,
                        (tn_q, cursor_pg, cursor_pg, cursor_ln, chunk_size),
                    ).fetchall()
                    if not vc_rows:
                        exhausted = True
                        break
                    for spk, sln, sbid, shp, rknd, rraw, bsnip in vc_rows:
                        scanned += 1
                        spk_s = str(spk)
                        sln_i = int(sln or 0)
                        cursor_pg = spk_s
                        cursor_ln = sln_i
                        if (spk_s, sln_i) in seen_vc:
                            continue
                        ok_c, ok_b, _st = _is_page_allowed(conn, spk_s, rules, policy)
                        if not ok_c or not ok_b:
                            continue
                        seen_vc.add((spk_s, sln_i))
                        auth_seen_total += 1
                        if auth_seen_total <= eff_bl_off:
                            continue
                        if len(vc_backlinks) >= eff_bl_lim:
                            vc_has_more = True
                            break
                        vc_pages.add(spk_s)
                        item_vc: dict[str, object] = {
                            "src_page": spk_s,
                            "line": sln_i,
                            "ref_kind": str(rknd or "wikilink"),
                        }
                        if sbid:
                            item_vc["block_id"] = str(sbid)
                        if shp:
                            safe_hp = _WIKILINK_RE.sub(
                                lambda m: "[restricted]" if classify_page(m.group(1).split("|", 1)[0].split("#", 1)[0].strip(), rules) == "exclude" else m.group(0),
                                str(shp),
                            )
                            item_vc["heading_path"] = safe_hp[:120]
                        if bsnip:
                            # Redact excluded wikilinks BEFORE truncating so partial `[[Excl...` never leaks!
                            safe_snip = _WIKILINK_RE.sub(
                                lambda m: "[restricted]" if classify_page(m.group(1).split("|", 1)[0].split("#", 1)[0].strip(), rules) == "exclude" else m.group(0),
                                str(bsnip).strip(),
                            )
                            item_vc["snippet"] = safe_snip[:160]
                        vc_backlinks.append(item_vc)
                    if vc_has_more or len(vc_rows) < chunk_size:
                        if len(vc_rows) < chunk_size and not vc_has_more:
                            exhausted = True
                        break
                if not exhausted and not vc_has_more and vc_backlinks:
                    vc_has_more = scanned >= eff_scan_cap
                if vc_has_more and vc_backlinks:
                    vc_next_offset = eff_bl_off + len(vc_backlinks)
                else:
                    vc_has_more = False
                    vc_next_offset = None
            if vc_backlinks:
                out_vc: dict[str, object] = {
                    "ok": True,
                    "target": target,
                    "resolution": "virtual_concept",
                    "has_file": False,
                    "matches": [],
                    "alias_group_peers": [],
                    "aliases": [],
                    "has_alias_owners": False,
                    "has_group_peers": False,
                    "has_backlinks": True,
                    "has_tagged_blocks": False,
                    "ambiguous": False,
                    "related_unread_count": len(vc_pages),
                    "counts": {
                        "backlink_refs": len(vc_backlinks),
                        "backlink_pages": len(vc_pages),
                    },
                    "has_more": vc_has_more,
                    "next_offset": vc_next_offset,
                    "next_actions": ["read_referencing_pages"],
                    "note": "No standalone file exists for this concept; results list authorized pages explicitly linking to it.",
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
                    "llm_called": False,
                    "semantic_model_loaded": False,
                }
                kept_vc: list[dict[str, object]] = []
                trimmed_by_chars = False
                for vb in vc_backlinks:
                    out_vc["backlinks"] = kept_vc + [vb]
                    if len(json.dumps(out_vc, ensure_ascii=False)) > max_chars:
                        out_vc["backlinks"] = kept_vc
                        out_vc["backlinks_truncated"] = True
                        trimmed_by_chars = True
                        break
                    kept_vc.append(vb)
                out_vc["backlinks"] = kept_vc
                kept_pages = {str(x.get("src_page") or "") for x in kept_vc if x.get("src_page")}
                out_vc["counts"] = {"backlink_refs": len(kept_vc), "backlink_pages": len(kept_pages)}
                out_vc["related_unread_count"] = len(kept_pages)
                if trimmed_by_chars and kept_vc:
                    out_vc["has_more"] = True
                    out_vc["next_offset"] = eff_bl_off + len(kept_vc)
                return out_vc
            return {
                "ok": True,
                "target": target,
                "resolution": "not_found",
                "matches": [],
                "alias_group_peers": [],
                "aliases": [],
                "has_alias_owners": False,
                "has_group_peers": False,
                "has_backlinks": False,
                "has_tagged_blocks": False,
                "ambiguous": False,
                "related_unread_count": 0,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
                "llm_called": False,
                "semantic_model_loaded": False,
            }

        # Aggregate visible counts strictly across exposure-allowed sources (NO snippets for body_allowed=False!)
        tn_keys = {normalize_key(str(m["page_key"])) for m in matches}
        tn_keys.add(normalize_key(target))
        pk_list = [str(m["page_key"]) for m in matches]
        ph = ",".join("?" for _ in pk_list)
        ov_perm_cache: dict[str, tuple[bool, bool, bool, str]] = {}

        def _cached_meta_exp(page_k: str) -> tuple[bool, bool, bool, str]:
            hit = ov_perm_cache.get(page_k)
            if hit is not None:
                return hit
            val = _is_page_meta_exposed(conn, page_k, rules, policy)
            ov_perm_cache[page_k] = val
            return val

        backlinks: list[dict[str, object]] = []
        seen_bl: set[tuple[str, int]] = set()
        for br in conn.execute(
            f"""
            SELECT r.src_page_key, r.src_line, r.src_block_id, r.src_heading_path, r.ref_kind, r.resolved_kind, p.is_journal, p.journal_date
            FROM refs r
            JOIN pages p ON p.page_key = r.src_page_key
            WHERE r.resolved_page_key IN ({ph}) AND r.ref_kind NOT IN ('image','attachment')
            ORDER BY r.src_page_key, r.src_line
            LIMIT 200
            """,
            tuple(pk_list),
        ).fetchall():
            spk = str(br[0])
            ok_cat, ok_body, ok_exp, _ = _cached_meta_exp(spk)
            if not ok_cat or not ok_exp:
                continue
            key_bl = (spk, int(br[1]))
            if key_bl in seen_bl:
                continue
            seen_bl.add(key_bl)
            backlinks.append({
                "src": spk,
                "line": int(br[1]),
                "block_id": str(br[2]),
                "heading": str(br[3]) if ok_body else "",
                "ref_kind": str(br[4]),
                "resolved_kind": str(br[5]),
                "is_journal": bool(br[6]),
                "date": str(br[7]),
                "body_allowed": ok_body,
            })

        # Tag-linked occurrences (pages/blocks tagged with target name or its aliases)
        tag_ph = ",".join("?" for _ in tn_keys)
        tag_hits_count = 0
        tag_pages: set[str] = set()
        for tr in conn.execute(
            f"SELECT page_key, source_line FROM tags WHERE tag_norm IN ({tag_ph})",
            tuple(sorted(tn_keys)),
        ).fetchall():
            tpk = str(tr[0])
            ok_cat, _ok_body, ok_exp, _ = _cached_meta_exp(tpk)
            if ok_cat and ok_exp:
                tag_hits_count += 1
                tag_pages.add(tpk)

        out_count = 0
        embed_count = 0
        img_total = 0
        img_located = 0
        img_missing = 0
        unres_count = 0
        linked_related_pks: set[str] = set()
        if exp_keys:
            eph = ",".join("?" for _ in exp_keys)
            out_count = int(conn.execute(
                f"SELECT COUNT(*) FROM refs WHERE src_page_key IN ({eph}) AND ref_kind NOT IN ('image','attachment')",
                tuple(exp_keys),
            ).fetchone()[0])
            embed_count = int(conn.execute(
                f"SELECT COUNT(*) FROM refs WHERE src_page_key IN ({eph}) AND is_embed = 1 AND ref_kind != 'image'",
                tuple(exp_keys),
            ).fetchone()[0])
            unres_count = int(conn.execute(
                f"SELECT COUNT(*) FROM refs WHERE src_page_key IN ({eph}) AND resolved_kind = 'unresolved' AND ref_kind NOT IN ('image','attachment')",
                tuple(exp_keys),
            ).fetchone()[0])
            for rr in conn.execute(
                f"SELECT DISTINCT resolved_page_key FROM refs WHERE src_page_key IN ({eph}) AND resolved_page_key != '' AND ref_kind NOT IN ('image','attachment')",
                tuple(exp_keys),
            ).fetchall():
                rpk = str(rr[0])
                ok_c, _ok_b, ok_e, _ = _cached_meta_exp(rpk)
                if ok_c and ok_e:
                    linked_related_pks.add(rpk)
            for ar in conn.execute(
                f"SELECT status FROM attachments WHERE page_key IN ({eph}) AND is_image = 1",
                tuple(exp_keys),
            ).fetchall():
                img_total += 1
                if ar[0] == "located":
                    img_located += 1
                elif ar[0] == "missing":
                    img_missing += 1

        peers_list = resolved["alias_group_peers"]  # type: ignore[assignment]
        related_pks = set(pk_list) | {str(p["page_key"]) for p in peers_list} | linked_related_pks | tag_pages
        read_set: set[str] = set()
        # Honest learning coverage (reads `state.db` read-only if supplied — never conflates indexed with learned!)
        coverage: dict[str, object] = {
            "indexed": len(matches),
            "authorized_body": len(primary_keys),
            "discovery_only": sum(1 for m in matches if m.get("discovery_only")),
            "read": None,
            "distilled_candidate": None,
            "verified_formal": None,
        }
        if state_conn is not None and related_pks:
            try:
                rph = ",".join("?" for _ in related_pks)
                read_set = {
                    str(r[0])
                    for r in state_conn.execute(
                        f"SELECT page FROM catalog_state WHERE graph_id=? AND page IN ({rph}) AND status IN ('pending','fresh','reference')",
                        (graph_id, *sorted(related_pks)),
                    ).fetchall()
                }
                if primary_keys:
                    pph = ",".join("?" for _ in primary_keys)
                    cand_n = int(state_conn.execute(
                        f"SELECT COUNT(DISTINCT k.knowledge_id) FROM knowledge_items k JOIN knowledge_sources s ON k.knowledge_id=s.knowledge_id WHERE k.graph_id=? AND s.source_page IN ({pph}) AND k.status='candidate'",
                        (graph_id, *primary_keys),
                    ).fetchone()[0])
                    act_n = int(state_conn.execute(
                        f"SELECT COUNT(DISTINCT k.knowledge_id) FROM knowledge_items k JOIN knowledge_sources s ON k.knowledge_id=s.knowledge_id WHERE k.graph_id=? AND s.source_page IN ({pph}) AND k.status='active'",
                        (graph_id, *primary_keys),
                    ).fetchone()[0])
                    read_n = sum(1 for pk in primary_keys if pk in read_set)
                    coverage.update({"read": read_n, "distilled_candidate": cand_n, "verified_formal": act_n})
            except sqlite3.Error:
                pass

        has_alias_owners = any(str(m.get("match_basis", "")).startswith("alias:") for m in matches)
        group_content_peer_count = sum(1 for p in peers_list if not p.get("is_empty") and not p.get("is_stub"))
        ambiguous = resolved["resolution"] in ("page_ambiguous", "alias_ambiguous", "direct_and_alias_coexist", "stub_plus_alias_owners")
        unread_count = len(related_pks - read_set) if state_conn is not None else len(
            [pk for pk in related_pks if pk not in primary_keys]
        )
        next_actions: list[str] = []
        if any(m.get("discovery_only") for m in matches) or any(p.get("discovery_only") for p in peers_list):
            next_actions.append("request_body_authorization_for_discovery_only_pages")
        if primary_keys:
            next_actions.append("read_authorized_page")
        if backlinks:
            next_actions.append("expand_backlinks")
        if tag_hits_count:
            next_actions.append("query_tag_blocks")

        last_sweep_raw = _get_meta(conn, "last_sweep_at", "")
        sweep_age_s: float | None = None
        if last_sweep_raw:
            try:
                sweep_age_s = round(max(0.0, time.time() - float(last_sweep_raw)), 1)
            except ValueError:
                sweep_age_s = None

        out: dict[str, object] = {
            "ok": True,
            "target": target,
            "resolution": resolved["resolution"],
            "has_alias_owners": has_alias_owners,
            "has_group_peers": bool(peers_list),
            "group_content_peer_count": group_content_peer_count,
            "has_backlinks": bool(backlinks),
            "has_tagged_blocks": bool(tag_hits_count),
            "ambiguous": ambiguous,
            "related_unread_count": unread_count,
            "matches": matches[:10],
            "alias_group_peers": peers_list[:10],
            "aliases": resolved["aliases"][:20],  # type: ignore[index]
            "counts": {
                "backlink_refs": len(backlinks),
                "backlink_journal_refs": sum(1 for b in backlinks if b["is_journal"]),
                "tag_hits": tag_hits_count,
                "tag_pages": len(tag_pages),
                "out_links": out_count,
                "embeds": embed_count,
                "unresolved_out_links": unres_count,
                "images": {"total": img_total, "located": img_located, "missing": img_missing, "unread_status": "unknown_until_vision_check"},
            },
            "coverage": coverage,
            "permission_boundary": {
                "body_allowed_matches": len(primary_keys),
                "discovery_only_matches": sum(1 for m in matches if m.get("discovery_only")),
                "allow_non_excluded_index": bool(policy and policy.allow_non_excluded_index),
                "expose_indexed_metadata": bool(policy and policy.expose_indexed_metadata),
            },
            "next_actions": next_actions,
            "freshness": {"last_sweep_age_s": sweep_age_s, "index_mode": _get_meta(conn, "index_mode", "catalog")},
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
            "llm_called": False,
            "semantic_model_loaded": False,
        }
        if include_backlinks:
            # Cap strictly to budget
            kept_bl = []
            for b in backlinks:
                out["backlinks"] = kept_bl + [b]
                if len(json.dumps(out, ensure_ascii=False)) > max_chars:
                    out["backlinks"] = kept_bl
                    out["backlinks_truncated"] = True
                    break
                kept_bl.append(b)
            out["backlinks"] = kept_bl
        return out
    except sqlite3.DatabaseError:
        return {"ok": False, "status": "corrupt", "error": "relation_index_corrupt"}
    finally:
        conn.close()


def query_tag(
    paths: StoragePaths,
    graph_id: str,
    tag: str,
    rules: ScopeRules,
    *,
    include_children: bool = False,
    limit: int = 40,
    policy: RelationIndexPolicy | None = None,
) -> dict[str, object]:
    """Query authorized (or explicitly discovery-enabled) pages & blocks matching tags."""
    t0 = time.perf_counter()
    tn = normalize_tag(tag)
    if not tn:
        return {"ok": True, "tag": tag, "hits": [], "count": 0}
    db_p = relation_db_path(paths, graph_id)
    conn = open_relation_db(db_p, readonly=True)
    if conn is None:
        return {"ok": False, "status": "relation_index_missing", "error": "run_index_build_first"}
    try:
        if include_children:
            rows = conn.execute(
                """
                SELECT t.page_key, t.tag_raw, t.tag_norm, t.origin, t.source_line, t.block_id, t.heading_path,
                       COALESCE(b.snippet, '') AS snippet
                FROM tags t
                LEFT JOIN blocks b ON b.page_key = t.page_key AND b.line_no = t.source_line
                WHERE t.tag_norm = ? OR t.tag_norm LIKE ?
                ORDER BY t.page_key, t.source_line
                """,
                (tn, f"{tn}/%"),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT t.page_key, t.tag_raw, t.tag_norm, t.origin, t.source_line, t.block_id, t.heading_path,
                       COALESCE(b.snippet, '') AS snippet
                FROM tags t
                LEFT JOIN blocks b ON b.page_key = t.page_key AND b.line_no = t.source_line
                WHERE t.tag_norm = ?
                ORDER BY t.page_key, t.source_line
                """,
                (tn,),
            ).fetchall()
        hits = []
        pages_seen: set[str] = set()
        for r in rows:
            pk = str(r[0])
            ok_cat, ok_body, ok_exp, _ = _is_page_meta_exposed(conn, pk, rules, policy)
            if not ok_cat or not ok_exp:
                continue
            pages_seen.add(pk)
            hits.append({
                "page_key": pk,
                "tag": str(r[1]),
                "origin": str(r[3]),
                "line": int(r[4]),
                "block_id": str(r[5]),
                "heading": str(r[6]) if ok_body else "",
                "snippet": str(r[7]) if ok_body else "",
                "body_allowed": ok_body,
            })
            if len(hits) >= limit:
                break
        return {
            "ok": True,
            "tag": tag,
            "include_children": include_children,
            "count": len(hits),
            "unique_pages": len(pages_seen),
            "hits": hits,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
        }
    except sqlite3.DatabaseError:
        return {"ok": False, "status": "corrupt", "error": "relation_index_corrupt"}
    finally:
        conn.close()


def query_unlinked_mentions(
    paths: StoragePaths,
    graph_dir: Path,
    graph_id: str,
    target: str,
    rules: ScopeRules,
    *,
    limit: int = 30,
) -> dict[str, object]:
    """On-demand unlinked mention scan strictly over authorized body pages.

    - Strictly distinguishes unlinked mentions from explicit links (`[[target]]` / `#target`).
    - Enforces English word boundaries and skips ambiguous 1-char CJK terms.
    - Never creates permanent AI knowledge, never calls LLM or BGE-M3.
    """
    t0 = time.perf_counter()
    term = (target or "").strip()
    if not term:
        return {"ok": True, "target": target, "mentions": [], "count": 0}
    # Guard against noisy 1-char CJK or tiny ASCII terms
    has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in term)
    if (has_cjk and len(term) < 2) or (not has_cjk and len(term) < 3):
        return {
            "ok": True,
            "target": term,
            "mentions": [],
            "count": 0,
            "warning": "term_too_short_for_unlinked_mentions",
        }
    if has_cjk:
        rx = re.compile(re.escape(term), re.IGNORECASE)
    else:
        rx = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(term)}(?![A-Za-z0-9_])", re.IGNORECASE)

    db_p = relation_db_path(paths, graph_id)
    conn = open_relation_db(db_p, readonly=True)
    if conn is None:
        return {"ok": False, "status": "relation_index_missing", "error": "run_index_build_first"}
    try:
        tn = normalize_key(term)
        # Exclude pages that already explicitly link to target, own it as an alias, or are the target itself
        explicit_src = {
            str(r[0])
            for r in conn.execute(
                "SELECT DISTINCT src_page_key FROM refs WHERE target_norm = ?",
                (tn,),
            ).fetchall()
        }
        explicit_src.update(
            str(r[0])
            for r in conn.execute(
                "SELECT DISTINCT page_key FROM aliases WHERE alias_norm = ?",
                (tn,),
            ).fetchall()
        )
        cand_pages = conn.execute(
            "SELECT page_key, rel_path, stem FROM pages WHERE indexed_level = 'structure'"
        ).fetchall()
        root = graph_dir.resolve()
        mentions = []
        scanned = 0
        for row in cand_pages:
            pk, rel_p, stem = str(row[0]), str(row[1]), str(row[2])
            if normalize_key(pk) == tn or normalize_key(stem) == tn or pk in explicit_src:
                continue
            ok_cat, ok_body, _ = _is_page_allowed(conn, pk, rules)
            if not ok_cat or not ok_body:
                continue
            fp = root / rel_p.replace("/", os.sep)
            if _is_reparse_or_symlink(fp) or not fp.is_file():
                continue
            try:
                rfp = fp.resolve()
                if not _is_within_root(rfp, root):
                    continue
                txt = rfp.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            scanned += 1
            norm_txt = txt.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
            hdr = parse_header_metadata(norm_txt)
            raw_lines = norm_txt.split("\n")
            clean_lines = _mask_multiline_html_comments(raw_lines, hdr.meta_end_line)
            fence_c: str | None = None
            fence_n = 0
            for idx in range(hdr.meta_end_line, len(clean_lines)):
                lno = idx + 1
                raw_ln = clean_lines[idx]
                fm = _FENCE_OPEN_RE.match(raw_ln)
                if fence_c is not None:
                    if fm and fm.group(1)[0] == fence_c and len(fm.group(1)) >= fence_n and not fm.group(2).strip():
                        fence_c = None
                        fence_n = 0
                    continue
                if fm:
                    marker, info = fm.group(1), fm.group(2)
                    if not (marker[0] == "`" and "`" in info):
                        fence_c = marker[0]
                        fence_n = len(marker)
                    continue
                # Mask inline code, HTML comments/tags, autolinks, URLs, wikilinks, embeds & tags
                surface = _mask_inline_code_and_urls(raw_ln)
                for m_rx in (_OBS_EMBED_RE, _WIKILINK_RE, _TAG_MULTI_RE, _TAG_SINGLE_RE):
                    surface = m_rx.sub(lambda m: " " * len(m.group(0)), surface)
                if rx.search(surface):
                    mentions.append({
                        "page_key": pk,
                        "line": lno,
                        "mention_kind": "unlinked_mention_not_evidence",
                        "snippet": raw_lines[idx].strip()[:160],
                    })
                    break
            if len(mentions) >= limit:
                break
        return {
            "ok": True,
            "target": term,
            "scanned_authorized_pages": scanned,
            "count": len(mentions),
            "mentions": mentions,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
        }
    except sqlite3.DatabaseError:
        return {"ok": False, "status": "corrupt", "error": "relation_index_corrupt"}
    finally:
        conn.close()


def query_insights(
    paths: StoragePaths,
    graph_id: str,
    rules: ScopeRules,
    *,
    limit: int = 20,
    policy: RelationIndexPolicy | None = None,
) -> dict[str, object]:
    """Low-cost structural discovery insights over body-allowed & explicitly discovery-enabled pages."""
    t0 = time.perf_counter()
    db_p = relation_db_path(paths, graph_id)
    conn = open_relation_db(db_p, readonly=True)
    if conn is None:
        return {"ok": False, "status": "relation_index_missing", "error": "run_index_build_first"}
    try:
        rows = conn.execute("SELECT * FROM pages ORDER BY page_key").fetchall()
        in_counts: dict[str, int] = {}
        in_journal_only: dict[str, bool] = {}
        for r in conn.execute(
            """
            SELECT r.resolved_page_key, r.src_page_key, p.is_journal
            FROM refs r JOIN pages p ON p.page_key = r.src_page_key
            WHERE r.resolved_page_key != '' AND r.ref_kind NOT IN ('image','attachment')
            """
        ).fetchall():
            dst, src, is_j = str(r[0]), str(r[1]), bool(r[2])
            ok_cat, _ok_body, ok_exp, _ = _is_page_meta_exposed(conn, src, rules, policy)
            if not ok_cat or not ok_exp:
                continue
            in_counts[dst] = in_counts.get(dst, 0) + 1
            in_journal_only[dst] = in_journal_only.get(dst, True) and is_j

        alias_pages = {str(r[0]) for r in conn.execute("SELECT DISTINCT page_key FROM aliases").fetchall()}
        orphans, journal_only, alias_only, rich_stubs, image_heavy, unresolved = [], [], [], [], [], []

        for p in rows:
            pk = str(p["page_key"])
            ok_cat, ok_body, ok_exp, _ = _is_page_meta_exposed(conn, pk, rules, policy)
            if not ok_cat or not ok_exp:
                continue
            ic = in_counts.get(pk, 0)
            oc = int(p["out_link_count"])
            is_j = bool(p["is_journal"])
            if not is_j and ic == 0 and oc == 0 and len(orphans) < limit:
                orphans.append(pk)
            if not is_j and ic > 0 and in_journal_only.get(pk, False) and len(journal_only) < limit:
                journal_only.append({"page": pk, "backlinks": ic, "body_allowed": ok_body})
            if pk in alias_pages and (bool(p["is_empty"]) or bool(p["is_stub"])) and len(alias_only) < limit:
                alias_only.append(pk)
            if (bool(p["is_empty"]) or bool(p["is_stub"])) and ic >= 2 and len(rich_stubs) < limit:
                rich_stubs.append({"page": pk, "backlinks": ic, "body_chars": int(p["body_non_meta_chars"]), "body_allowed": ok_body})
            if (int(p["image_count"]) + int(p["embed_count"])) >= 2 and len(image_heavy) < limit:
                image_heavy.append({"page": pk, "images": int(p["image_count"]), "embeds": int(p["embed_count"]), "body_allowed": ok_body})

        compiled_ins = _CompiledRules(rules, policy)
        for ur in conn.execute(
            """
            SELECT src_page_key, raw_target, src_line, ref_kind
            FROM refs
            WHERE resolved_kind = 'unresolved' AND ref_kind NOT IN ('image','attachment')
            ORDER BY src_page_key, src_line
            """
        ).fetchall():
            spk = str(ur[0])
            raw_tgt = str(ur[1])
            ok_cat, ok_body, _ok_exp, _ = _is_page_meta_exposed(conn, spk, rules, policy)
            # Only emit raw unresolved target names from body-authorized pages, and NEVER echo excluded targets!
            if not ok_cat or not ok_body:
                continue
            tgt_stem = Path(raw_tgt.replace("\\", "/")).stem
            if compiled_ins.classify_one(raw_tgt) == "exclude" or compiled_ins.classify_one(tgt_stem) == "exclude":
                continue
            unresolved.append({"src": spk, "target": raw_tgt, "line": int(ur[2]), "kind": str(ur[3]), "body_allowed": True})
            if len(unresolved) >= limit:
                break

        return {
            "ok": True,
            "orphans": orphans,
            "journal_only": journal_only,
            "alias_only_stubs": alias_only,
            "link_rich_stubs": rich_stubs,
            "image_or_embed_heavy": image_heavy,
            "unresolved_refs": unresolved,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
        }
    except sqlite3.DatabaseError:
        return {"ok": False, "status": "corrupt", "error": "relation_index_corrupt"}
    finally:
        conn.close()


def query_block_context(
    paths: StoragePaths,
    graph_dir: Path,
    graph_id: str,
    page: str,
    rules: ScopeRules,
    *,
    line_no: int | None = None,
    block_id: str | None = None,
    include_neighbors: bool = False,
) -> dict[str, object]:
    """Return heading path, parent chain, target block, children, attachments & fingerprint (strictly authorized)."""
    db_p = relation_db_path(paths, graph_id)
    conn = open_relation_db(db_p, readonly=True)
    if conn is None:
        return {"ok": False, "status": "relation_index_missing", "error": "run_index_build_first"}
    try:
        resolved = resolve_target_in_index(conn, page, rules)
        matches = [m for m in resolved["matches"] if m.get("body_allowed")]  # type: ignore[union-attr]
        if not matches:
            return {"ok": False, "status": "denied_or_not_found", "error": "page_not_accessible_or_missing"}
        pk = str(matches[0]["page_key"])
        prow = conn.execute("SELECT * FROM pages WHERE page_key = ?", (pk,)).fetchone()
        if block_id:
            target = conn.execute(
                "SELECT * FROM blocks WHERE page_key = ? AND lower(block_id) = ?",
                (pk, block_id.strip().casefold()),
            ).fetchone()
        elif line_no is not None:
            target = conn.execute(
                "SELECT * FROM blocks WHERE page_key = ? AND line_no <= ? ORDER BY line_no DESC LIMIT 1",
                (pk, int(line_no)),
            ).fetchone()
        else:
            target = conn.execute("SELECT * FROM blocks WHERE page_key = ? ORDER BY line_no LIMIT 1", (pk,)).fetchone()
        if target is None:
            return {"ok": False, "status": "block_not_found", "page_key": pk}

        # Walk parent chain upwards
        parents = []
        cur_p = int(target["parent_line_no"])
        seen_p: set[int] = set()
        while cur_p > 0 and cur_p not in seen_p:
            seen_p.add(cur_p)
            pr = conn.execute("SELECT line_no, parent_line_no, depth, block_id, snippet FROM blocks WHERE page_key = ? AND line_no = ?", (pk, cur_p)).fetchone()
            if pr is None:
                break
            parents.append({"line": int(pr["line_no"]), "depth": int(pr["depth"]), "block_id": str(pr["block_id"]), "snippet": str(pr["snippet"])})
            cur_p = int(pr["parent_line_no"])
        parents.reverse()

        children = [
            {"line": int(c["line_no"]), "end_line": int(c["end_line_no"]), "depth": int(c["depth"]), "block_id": str(c["block_id"]), "is_struck": bool(c["is_struck"]), "snippet": str(c["snippet"])}
            for c in conn.execute(
                "SELECT line_no, end_line_no, depth, block_id, is_struck, snippet FROM blocks WHERE page_key = ? AND parent_line_no = ? ORDER BY line_no LIMIT 30",
                (pk, int(target["line_no"])),
            ).fetchall()
        ]
        subtree_end = max([int(target["end_line_no"])] + [int(c["end_line"]) for c in children])
        atts = [
            {"raw_target": str(a["raw_target"]), "rel_path": str(a["rel_posix_path"]), "is_image": bool(a["is_image"]), "status": str(a["status"]), "line": int(a["line_no"])}
            for a in conn.execute(
                "SELECT raw_target, rel_posix_path, is_image, status, line_no FROM attachments WHERE page_key = ? AND line_no BETWEEN ? AND ?",
                (pk, int(target["line_no"]), subtree_end),
            ).fetchall()
        ]
        out: dict[str, object] = {
            "ok": True,
            "page_key": pk,
            "rel_path": str(prow["rel_path"]),
            "primary_fp": str(prow["primary_fp"]),
            "journal_date": str(prow["journal_date"]),
            "heading_path": str(target["heading_path"]),
            "parents": parents,
            "block": {
                "line": int(target["line_no"]),
                "end_line": int(target["end_line_no"]),
                "depth": int(target["depth"]),
                "block_id": str(target["block_id"]),
                "block_id_kind": str(target["block_id_kind"]),
                "is_task": bool(target["is_task"]),
                "is_struck": bool(target["is_struck"]),
                "snippet": str(target["snippet"]),
            },
            "children": children,
            "attachments": atts,
        }
        if include_neighbors:
            prev_b = conn.execute(
                "SELECT line_no, snippet FROM blocks WHERE page_key = ? AND line_no < ? ORDER BY line_no DESC LIMIT 1",
                (pk, int(target["line_no"])),
            ).fetchone()
            next_b = conn.execute(
                "SELECT line_no, snippet FROM blocks WHERE page_key = ? AND line_no > ? ORDER BY line_no ASC LIMIT 1",
                (pk, int(target["end_line_no"])),
            ).fetchone()
            out["neighbors"] = {
                "prev": {"line": int(prev_b[0]), "snippet": str(prev_b[1])} if prev_b else None,
                "next": {"line": int(next_b[0]), "snippet": str(next_b[1])} if next_b else None,
            }
        return out
    except sqlite3.DatabaseError:
        return {"ok": False, "status": "corrupt", "error": "relation_index_corrupt"}
    finally:
        conn.close()


def build_read_relation_hints(
    paths: StoragePaths,
    graph_id: str,
    page_name: str,
    rules: ScopeRules,
    *,
    policy: RelationIndexPolicy | None = None,
    state_conn: sqlite3.Connection | None = None,
) -> dict[str, object] | None:
    """Compact (<200B typical) proactive relation hints for `read` (zero LLM, zero body leaks).

    Returns None when no relation index exists so unindexed setups incur zero noise or overhead.
    """
    db_p = relation_db_path(paths, graph_id)
    if not db_p.is_file():
        return None
    eff_pol = policy if policy is not None else load_relation_policy(paths, graph_id)
    ov = query_target_overview(
        paths, graph_id, page_name, rules,
        state_conn=state_conn,
        preferred_pages=eff_pol.preferred_pages,
        max_chars=1200,
        include_backlinks=False,
        policy=eff_pol,
    )
    if not ov.get("ok") or ov.get("resolution") == "not_found":
        return None
    matches = ov.get("matches") or []
    peers = ov.get("alias_group_peers") or []
    counts = ov.get("counts") or {}
    alias_owners = [
        {
            "page": str(m["page_key"]),
            "body_allowed": bool(m.get("body_allowed")),
            "basis": str(m.get("match_basis", "")),
        }
        for m in matches[:5]
        if str(m.get("match_basis", "")).startswith("alias:")
    ]
    primary_direct = next((m for m in matches if not str(m.get("match_basis", "")).startswith("alias:")), None)
    is_empty = bool(primary_direct.get("is_empty")) if primary_direct else False
    is_stub = bool(primary_direct.get("is_stub")) if primary_direct else False
    role_hint = str(primary_direct.get("role_hint") or "") if primary_direct else ""
    hints_obj: dict[str, object] = {
        "resolution": ov.get("resolution"),
        "is_empty": is_empty,
        "is_stub": is_stub,
        "role_hint": role_hint,
        "has_alias_owners": bool(ov.get("has_alias_owners")),
        "has_group_peers": bool(ov.get("has_group_peers")),
        "group_content_peer_count": int(ov.get("group_content_peer_count", 0)),
        "has_backlinks": bool(ov.get("has_backlinks")),
        "has_tagged_blocks": bool(ov.get("has_tagged_blocks")),
        "ambiguous": bool(ov.get("ambiguous")),
        "related_unread_count": int(ov.get("related_unread_count", 0)),
        "backlink_refs": int(counts.get("backlink_refs", 0)),
        "tag_hits": int(counts.get("tag_hits", 0)),
    }
    if alias_owners:
        hints_obj["alias_owners"] = alias_owners
    if peers:
        hints_obj["group_peers"] = [
            {"page": str(p["page_key"]), "body_allowed": bool(p.get("body_allowed"))}
            for p in peers[:5]
        ]
    # Surface up to 3 compact authorized backlink/tag-ref samples only when counts > 0 (zero body leaks).
    primary_key_s = (
        str(primary_direct["page_key"])
        if primary_direct is not None and primary_direct.get("body_allowed")
        else ""
    )
    if primary_key_s and (int(hints_obj["backlink_refs"]) > 0 or int(hints_obj["tag_hits"]) > 0):
        rconn_s = open_relation_db(db_p, readonly=True)
        if rconn_s is not None:
            try:
                pk_s = primary_key_s
                if int(hints_obj["backlink_refs"]) > 0:
                    bl_rows = rconn_s.execute(
                        "SELECT DISTINCT src_page_key FROM refs WHERE resolved_page_key = ? AND resolved_page_key != '' AND src_page_key != ? ORDER BY src_page_key LIMIT 12",
                        (pk_s, pk_s),
                    ).fetchall()
                    bl_samp = [
                        str(r[0]) for r in bl_rows
                        if _is_page_allowed(rconn_s, str(r[0]), rules)[1]
                    ][:3]
                    if bl_samp:
                        hints_obj["backlinks_sample"] = bl_samp
                if int(hints_obj["tag_hits"]) > 0:
                    tg_rows = rconn_s.execute(
                        "SELECT DISTINCT page_key FROM tags WHERE tag_norm = ? AND page_key != ? ORDER BY page_key LIMIT 12",
                        (normalize_tag(pk_s), pk_s),
                    ).fetchall()
                    tg_samp = [
                        str(r[0]) for r in tg_rows
                        if _is_page_allowed(rconn_s, str(r[0]), rules)[1]
                    ][:3]
                    if tg_samp:
                        hints_obj["tag_refs_sample"] = tg_samp
            except sqlite3.DatabaseError:
                pass
            finally:
                rconn_s.close()
    if (is_empty or is_stub) and (alias_owners or peers or hints_obj["has_tagged_blocks"] or hints_obj["has_backlinks"]):
        hints_obj["hint"] = (
            "Empty/stub/header-only page with related alias owners, peers, backlinks, or tagged blocks; "
            "do not assume no content. Request authorization before reading body_allowed=false pages."
        )
    elif alias_owners:
        hints_obj["hint"] = "Matching alias owners exist in the relation index."
    return hints_obj


def maybe_auto_refresh_relation_index(
    paths: StoragePaths,
    graph_dir: Path,
    graph_id: str,
    rules: ScopeRules,
    policy: RelationIndexPolicy | None = None,
    *,
    target_hint: str | None = None,
    read_only: bool = False,
) -> dict[str, object]:
    """Cooldown-aware, lock-coordinated, stale-policy-safe zero-daemon incremental refresh.

    - Strictly skipped if `read_only=True`.
    - Strictly skipped if index does not exist (never builds without authorization).
    - Re-loads persisted `rules` and `policy` before rebuilding so a stale caller can NEVER
      re-populate a revoked DB back to `structure`.
    - Catches `LockBusyError` gracefully instead of failing `read` / `index-query`.
    """
    from .fsutil import LockBusyError
    from .scope import load_persisted_rules_checked

    db_p = relation_db_path(paths, graph_id)
    if read_only:
        return {"auto_refreshed": False, "reason": "read_only_mode"}
    if not db_p.is_file():
        return {"auto_refreshed": False, "reason": "not_built"}

    live_pol = load_relation_policy(paths, graph_id)
    live_rules, r_st = load_persisted_rules_checked(paths.data_root, graph_id)
    if r_st == "rules_unreadable" or live_rules is None:
        return {"auto_refreshed": False, "reason": "rules_unavailable"}

    conn = open_relation_db(db_p, readonly=True)
    if conn is None:
        return {"auto_refreshed": False, "reason": "index_corrupt"}
    try:
        saved_hash = _get_meta(conn, "rules_hash")
        saved_mode = _get_meta(conn, "index_mode", "catalog")
        adm_pol_auto = load_admission_policy(paths, graph_id)
        cur_hash = compute_policy_hash(live_rules, live_pol, admission_policy=adm_pol_auto)
        last_sweep_raw = _get_meta(conn, "last_sweep_at", "")
        age_s = 1e9
        if last_sweep_raw:
            try:
                age_s = max(0.0, time.time() - float(last_sweep_raw))
            except ValueError:
                age_s = 1e9
        policy_changed = (saved_hash != cur_hash)
        if live_pol.index_mode == "catalog" and not (policy_changed and saved_mode != "catalog"):
            return {"auto_refreshed": False, "reason": "catalog_mode_only"}

        target_missing = False
        if target_hint and not policy_changed and age_s >= min(live_pol.auto_refresh_cooldown_s, 5.0):
            tn = normalize_key(target_hint)
            t_stem = Path(target_hint.replace("\\", "/")).stem
            compiled_t = _CompiledRules(live_rules, live_pol)
            if compiled_t.classify_one(target_hint) != "exclude" and compiled_t.classify_one(t_stem) != "exclude":
                hit = conn.execute(
                    "SELECT 1 FROM pages WHERE page_key = ? OR stem_norm = ? OR decoded_norm = ? OR rel_noext_norm = ? LIMIT 1",
                    (target_hint, tn, tn, tn),
                ).fetchone()
                if hit is None:
                    ahit = conn.execute("SELECT 1 FROM aliases WHERE alias_norm = ? LIMIT 1", (tn,)).fetchone()
                    target_missing = (ahit is None)
    finally:
        conn.close()

    if not policy_changed and not target_missing and age_s < live_pol.auto_refresh_cooldown_s:
        return {
            "auto_refreshed": False,
            "reason": "fresh_within_cooldown",
            "last_sweep_age_s": round(age_s, 1),
        }

    try:
        res = build_or_update_relation_index(
            paths, graph_dir, graph_id, live_rules,
            index_mode=live_pol.index_mode,
            vault_format=live_pol.vault_format,
            policy=live_pol,
        )
    except LockBusyError:
        return {"auto_refreshed": False, "reason": "lock_busy"}
    return {
        "auto_refreshed": bool(res.get("ok")),
        "reason": "policy_changed" if policy_changed else ("target_missing_recheck" if target_missing else "cooldown_expired"),
        "processed_count": res.get("processed_count", 0),
        "removed_count": res.get("removed_count", 0),
        "elapsed_ms": res.get("elapsed_ms", 0.0),
    }
