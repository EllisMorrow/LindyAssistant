"""SQLite WAL state store (schema v4) — Single Authoritative Source of Truth.

Includes:
- sqlite3.Connection.backup() pre-migration backup (WAL-safe, non-destructive)
- Legacy v1/v2/v3 -> v4 migration preserving manual_corrections under legacy_unassigned (isolated=1)
- Safe refusal of unknown future schema versions
- Persistent block_index (block_id -> page) and unresolved_refs (for target-recovery re-evaluation)
- Authoritative knowledge_items & knowledge_sources tables (isolated by graph_id + stable knowledge_id)
"""
from __future__ import annotations

import hashlib
import os
import sqlite3
from pathlib import Path

from . import __schema_version__

LEGACY_GRAPH_ID = "legacy_unassigned"


def compute_graph_id(graph_dir: Path) -> str:
    norm = os.path.normcase(str(graph_dir.resolve()))
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:12]


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {r[1] for r in rows}


def _create_v4_tables(conn: sqlite3.Connection, *, backfill_cue_meta: bool = False) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS catalog_state (
            graph_id TEXT NOT NULL,
            page TEXT NOT NULL,
            scope_state TEXT NOT NULL,
            mtime_ns INTEGER,
            size_bytes INTEGER,
            fingerprint TEXT,
            primary_fingerprint TEXT,
            status TEXT NOT NULL,
            completeness TEXT NOT NULL DEFAULT 'complete',
            machine_summary TEXT,
            last_error TEXT,
            PRIMARY KEY (graph_id, page)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS block_index (
            graph_id TEXT NOT NULL,
            block_id TEXT NOT NULL,
            page TEXT NOT NULL,
            PRIMARY KEY (graph_id, block_id, page)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS unresolved_refs (
            graph_id TEXT NOT NULL,
            src_page TEXT NOT NULL,
            missing_ref TEXT NOT NULL,
            ref_kind TEXT NOT NULL,
            PRIMARY KEY (graph_id, src_page, missing_ref, ref_kind)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS dependencies (
            graph_id TEXT NOT NULL,
            src_page TEXT NOT NULL,
            dst_page TEXT NOT NULL,
            dst_block_id TEXT NOT NULL,
            is_embed INTEGER NOT NULL,
            PRIMARY KEY (graph_id, src_page, dst_page, dst_block_id, is_embed)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS manual_corrections (
            graph_id TEXT NOT NULL,
            page TEXT NOT NULL,
            correction_text TEXT NOT NULL,
            isolated INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (graph_id, page)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS knowledge_items (
            knowledge_id TEXT PRIMARY KEY,
            graph_id TEXT NOT NULL,
            topic TEXT NOT NULL,
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            kind TEXT NOT NULL,
            status TEXT NOT NULL,
            conditions_json TEXT NOT NULL DEFAULT '[]',
            exceptions_json TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL,
            created_by TEXT NOT NULL DEFAULT 'unknown',
            updated_by TEXT NOT NULL DEFAULT 'unknown',
            updated_at TEXT NOT NULL DEFAULT '',
            revision INTEGER NOT NULL DEFAULT 1,
            supersedes_id TEXT NOT NULL DEFAULT '',
            evidence_scope TEXT NOT NULL DEFAULT 'full',
            unverified_notes_json TEXT NOT NULL DEFAULT '[]'
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS knowledge_sources (
            knowledge_id TEXT NOT NULL,
            graph_id TEXT NOT NULL,
            source_page TEXT NOT NULL,
            source_block_id TEXT NOT NULL DEFAULT '',
            source_fingerprint TEXT NOT NULL DEFAULT '',
            role TEXT NOT NULL DEFAULT 'primary',
            PRIMARY KEY (knowledge_id, graph_id, source_page, source_block_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS image_evidence (
            knowledge_id TEXT NOT NULL,
            graph_id TEXT NOT NULL,
            source_page TEXT NOT NULL,
            source_block_id TEXT NOT NULL DEFAULT '',
            relative_path TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            mtime_ns INTEGER NOT NULL,
            content_hash TEXT NOT NULL,
            verified_at TEXT NOT NULL,
            evidence_status TEXT NOT NULL DEFAULT 'active',
            PRIMARY KEY (knowledge_id, graph_id, relative_path)
        )
        """
    )
    # P1-B durable sparse retrieval cues (schema v10; NEVER alters fact content or revision)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS knowledge_cues (
            cue_id TEXT PRIMARY KEY,
            knowledge_id TEXT NOT NULL,
            graph_id TEXT NOT NULL,
            cue_kind TEXT NOT NULL CHECK (cue_kind IN ('alias', 'phenomenon_cue', 'confusable')),
            cue_text TEXT NOT NULL,
            cue_norm TEXT NOT NULL,
            fact_hash TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'stale', 'withdrawn')),
            created_at TEXT NOT NULL,
            created_by TEXT NOT NULL DEFAULT 'unknown',
            cue_rev INTEGER NOT NULL DEFAULT 1,
            UNIQUE (knowledge_id, cue_kind, cue_norm)
        )
        """
    )
    # P1-B monotonic cue revision table (schema v11; persists cue_rev even after clearing all cues).
    # Distinguish:
    #   1) Brand-new DB or v10->v11 migration (`backfill_cue_meta=True`): create table & backfill MAX(cue_rev).
    #   2) Already-v11 DB with intact table: zero scan, zero write.
    #   3) Already-v11 DB with unexpectedly MISSING table: DO NOT fabricate 0/partial revs from knowledge_cues!
    #      Record `cue_meta_corrupt='missing_table'` so cue writes safely refuse until restored from backup.
    cue_meta_exists = (
        conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='knowledge_cue_meta'").fetchone() is not None
    )
    if backfill_cue_meta or cue_meta_exists:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS knowledge_cue_meta (
                knowledge_id TEXT PRIMARY KEY,
                graph_id TEXT NOT NULL,
                cue_rev INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL DEFAULT ''
            )
            """
        )
        if backfill_cue_meta:
            conn.execute(
                """
                INSERT OR IGNORE INTO knowledge_cue_meta (knowledge_id, graph_id, cue_rev, updated_at)
                SELECT knowledge_id, graph_id, MAX(cue_rev), MAX(created_at)
                FROM knowledge_cues
                GROUP BY knowledge_id, graph_id
                """
            )
            conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('cue_meta_initialized', '1')")
    else:
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('cue_meta_corrupt', 'missing_table')")
    # P0 secondary indexes (idempotent)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_ki_graph_status_topic ON knowledge_items(graph_id, status, topic)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_ki_graph_kind_status ON knowledge_items(graph_id, kind, status)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_ks_graph_page ON knowledge_sources(graph_id, source_page)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_ie_graph_page ON image_evidence(graph_id, source_page)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_kc_graph_kid_status ON knowledge_cues(graph_id, knowledge_id, status)"
    )


def inspect_cue_meta_health(conn: sqlite3.Connection) -> tuple[bool, str]:
    """Check whether `knowledge_cue_meta` is intact on an initialized v11 DB (read-only safe)."""
    try:
        corrupt_row = conn.execute("SELECT value FROM meta WHERE key = 'cue_meta_corrupt'").fetchone()
        if corrupt_row is not None:
            return False, "cue_meta_unavailable_restore_from_backup"
        tbl_row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'knowledge_cue_meta'"
        ).fetchone()
        if tbl_row is None:
            return False, "cue_meta_unavailable_restore_from_backup"
    except sqlite3.DatabaseError:
        return False, "cue_meta_unavailable_restore_from_backup"
    return True, "ok"


def _backup_sqlite(src_conn: sqlite3.Connection, db_path: Path, tag: str) -> Path:
    backup_path = db_path.with_suffix(f"{db_path.suffix}.bak-{tag}")
    counter = 1
    while backup_path.exists():
        backup_path = db_path.with_suffix(f"{db_path.suffix}.bak-{tag}-{counter}")
        counter += 1
    dst_conn = sqlite3.connect(backup_path)
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
    return backup_path


def _migrate_to_v4(conn: sqlite3.Connection, db_path: Path, stored_ver: int) -> None:
    _backup_sqlite(conn, db_path, f"v{stored_ver}")
    try:
        conn.execute("BEGIN")
        cs_cols = _table_columns(conn, "catalog_state")
        mc_cols = _table_columns(conn, "manual_corrections")

        saved_corrections: list[tuple[str, str, str, int]] = []
        if mc_cols and "graph_id" not in mc_cols:
            rows = conn.execute("SELECT page, correction_text FROM manual_corrections").fetchall()
            saved_corrections = [(LEGACY_GRAPH_ID, r[0], r[1], 1) for r in rows]
            conn.execute("DROP TABLE IF EXISTS manual_corrections")

        if cs_cols and "graph_id" not in cs_cols:
            conn.execute("DROP TABLE IF EXISTS catalog_state")
        elif cs_cols:
            if "last_error" not in cs_cols:
                conn.execute("ALTER TABLE catalog_state ADD COLUMN last_error TEXT")
            if "completeness" not in cs_cols:
                conn.execute("ALTER TABLE catalog_state ADD COLUMN completeness TEXT NOT NULL DEFAULT 'complete'")
            if "primary_fingerprint" not in cs_cols:
                conn.execute("ALTER TABLE catalog_state ADD COLUMN primary_fingerprint TEXT")

        ks_cols = _table_columns(conn, "knowledge_sources")
        if ks_cols and "role" not in ks_cols:
            conn.execute("ALTER TABLE knowledge_sources ADD COLUMN role TEXT NOT NULL DEFAULT 'primary'")

        ki_cols = _table_columns(conn, "knowledge_items")
        if ki_cols:
            for col_name, col_def in (
                ("created_by", "TEXT NOT NULL DEFAULT 'unknown'"),
                ("updated_by", "TEXT NOT NULL DEFAULT 'unknown'"),
                ("updated_at", "TEXT NOT NULL DEFAULT ''"),
                ("revision", "INTEGER NOT NULL DEFAULT 1"),
                ("supersedes_id", "TEXT NOT NULL DEFAULT ''"),
                ("evidence_scope", "TEXT NOT NULL DEFAULT 'full'"),
                ("unverified_notes_json", "TEXT NOT NULL DEFAULT '[]'"),
            ):
                if col_name not in ki_cols:
                    conn.execute(f"ALTER TABLE knowledge_items ADD COLUMN {col_name} {col_def}")

        _create_v4_tables(conn, backfill_cue_meta=True)
        if saved_corrections:
            conn.executemany(
                "INSERT OR IGNORE INTO manual_corrections (graph_id, page, correction_text, isolated) VALUES (?, ?, ?, ?)",
                saved_corrections,
            )
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('schema_version', ?)", (str(__schema_version__),))
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def open_store(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=5.0)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")

    conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    row = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
    if row is not None:
        stored_ver = int(row[0])
        if stored_ver > __schema_version__:
            conn.close()
            raise RuntimeError(f"Incompatible future database schema version: {stored_ver} > {__schema_version__}")
    else:
        stored_ver = 0

    cs_cols = _table_columns(conn, "catalog_state")
    mc_cols = _table_columns(conn, "manual_corrections")
    ks_cols = _table_columns(conn, "knowledge_sources")
    ki_cols = _table_columns(conn, "knowledge_items")
    required_ki = {"created_by", "updated_by", "updated_at", "revision", "supersedes_id", "evidence_scope", "unverified_notes_json"}
    needs_migration = (
        (cs_cols and ("graph_id" not in cs_cols or "last_error" not in cs_cols or "completeness" not in cs_cols or "primary_fingerprint" not in cs_cols))
        or (mc_cols and "graph_id" not in mc_cols)
        or (ks_cols and "role" not in ks_cols)
        or (ki_cols and not required_ki.issubset(ki_cols))
        or (row is not None and stored_ver < __schema_version__)
    )

    if needs_migration:
        _migrate_to_v4(conn, db_path, stored_ver)
    else:
        _create_v4_tables(conn, backfill_cue_meta=(row is None))
        if row is None:
            conn.execute("INSERT INTO meta (key, value) VALUES ('schema_version', ?)", (str(__schema_version__),))
        conn.commit()
    from .search_index import ensure_fts_schema
    if ensure_fts_schema(conn):
        conn.commit()
    return conn


def replace_page_blocks(conn: sqlite3.Connection, graph_id: str, page: str, block_ids: list[str], commit: bool = False) -> None:
    conn.execute("DELETE FROM block_index WHERE graph_id = ? AND page = ?", (graph_id, page))
    if block_ids:
        conn.executemany(
            "INSERT OR REPLACE INTO block_index (graph_id, block_id, page) VALUES (?, ?, ?)",
            [(graph_id, bid, page) for bid in set(block_ids)],
        )
    if commit:
        conn.commit()


def lookup_block_pages(conn: sqlite3.Connection, graph_id: str, block_ids: set[str]) -> set[str]:
    if not block_ids:
        return set()
    placeholders = ",".join("?" for _ in block_ids)
    rows = conn.execute(
        f"SELECT DISTINCT page FROM block_index WHERE graph_id = ? AND block_id IN ({placeholders})",
        (graph_id, *sorted(block_ids)),
    ).fetchall()
    return {r[0] for r in rows}


def replace_unresolved_refs(
    conn: sqlite3.Connection,
    graph_id: str,
    src_page: str,
    warnings: list[str],
    commit: bool = False,
) -> None:
    conn.execute("DELETE FROM unresolved_refs WHERE graph_id = ? AND src_page = ?", (graph_id, src_page))
    rows: set[tuple[str, str, str, str]] = set()
    for w in warnings:
        if w.startswith("unresolved_or_restricted_page:"):
            rows.add((graph_id, src_page, w.split(":", 1)[1], "page"))
        elif w.startswith("unresolved_or_restricted:"):
            rows.add((graph_id, src_page, w.split(":", 1)[1], "block"))
    if rows:
        conn.executemany(
            "INSERT OR REPLACE INTO unresolved_refs (graph_id, src_page, missing_ref, ref_kind) VALUES (?, ?, ?, ?)",
            list(rows),
        )
    if commit:
        conn.commit()


def find_sources_waiting_for(
    conn: sqlite3.Connection,
    graph_id: str,
    new_pages: set[str],
    new_block_ids: set[str],
) -> set[str]:
    waiting: set[str] = set()
    if new_pages:
        ph = ",".join("?" for _ in new_pages)
        for (src,) in conn.execute(
            f"SELECT DISTINCT src_page FROM unresolved_refs WHERE graph_id = ? AND ref_kind = 'page' AND missing_ref IN ({ph})",
            (graph_id, *sorted(new_pages)),
        ).fetchall():
            waiting.add(src)
    if new_block_ids:
        ph = ",".join("?" for _ in new_block_ids)
        for (src,) in conn.execute(
            f"SELECT DISTINCT src_page FROM unresolved_refs WHERE graph_id = ? AND ref_kind = 'block' AND missing_ref IN ({ph})",
            (graph_id, *sorted(new_block_ids)),
        ).fetchall():
            waiting.add(src)
    return waiting


def replace_dependencies(
    conn: sqlite3.Connection,
    graph_id: str,
    src_page: str,
    deps: list[tuple[str, str, bool]],
    commit: bool = True,
) -> None:
    conn.execute("DELETE FROM dependencies WHERE graph_id = ? AND src_page = ?", (graph_id, src_page))
    rows = {(graph_id, src_page, dst_page, bid, 1 if is_embed else 0) for dst_page, bid, is_embed in deps if dst_page}
    if rows:
        conn.executemany(
            "INSERT OR REPLACE INTO dependencies (graph_id, src_page, dst_page, dst_block_id, is_embed) VALUES (?, ?, ?, ?, ?)",
            list(rows),
        )
    if commit:
        conn.commit()


def _has_symlink_ancestor(cand_raw: Path, base: Path) -> bool:
    """Check leaf AND every intermediate component strictly below `base` for symlink/reparse points."""
    import os
    from .admission import is_reparse_or_symlink_stat

    cur = cand_raw
    while True:
        try:
            st = os.lstat(cur)
        except OSError:
            return True
        if is_reparse_or_symlink_stat(st):
            return True
        if cur == base or cur.parent == cur:
            break
        cur = cur.parent
    return False


def _resolve_page_file_ro(graph_dir: Path, page_name: str) -> Path | None:
    """Resolve an authorized page name to its unique `.md` file strictly inside `graph_dir` (read-only).

    Rejects path separators, traversal segments, filename collisions, symlinks, and Windows
    reparse points/junctions (including intermediate parent directories).
    """
    from .locator import _is_within_root

    if not page_name or "/" in page_name or "\\" in page_name or ".." in page_name:
        return None
    if Path(page_name).name != page_name:
        return None
    base = graph_dir.resolve()
    matches: list[Path] = []
    for rel in (Path("pages") / f"{page_name}.md", Path("journals") / f"{page_name}.md", Path(f"{page_name}.md")):
        cand_raw = base / rel
        if not cand_raw.exists() and not cand_raw.is_symlink():
            continue
        if _has_symlink_ancestor(cand_raw, base):
            return None
        cand = cand_raw.resolve()
        if not _is_within_root(cand, base):
            continue
        if cand.is_file():
            matches.append(cand)
    return matches[0] if len(matches) == 1 else None


def _collect_subtree_deps(
    conn: sqlite3.Connection,
    graph_id: str,
    graph_dir: Path,
    page_name: str,
    block_id: str,
    *,
    effective_rules: object | None,
    parsed_cache: dict[str, dict[str, object] | None],
    page_index: object | None = None,
) -> tuple[bool, list[tuple[str, str, bool]]]:
    """Extract refs/embeds strictly inside `block_id`'s own subtree on an authorized page.

    Returns `(verified_ok, [(dst_page, dst_block_id, is_embed), ...])`.
    Security invariants:
    - NEVER reads `reference`, `catalog_only`, or `exclude` bodies.
    - Case-insensitive `block_id` lookup (avoids hex-case bypasses).
    - Preserves ALL owning pages when duplicate `block_id`s exist across pages.
    - Fails closed (`(False, [])`) if ANY referenced/embedded `block_id` inside the subtree
      is missing from `block_index` (e.g., `exclude`/`catalog_only` or post-scan edit), or if
      the authorized target file or `block_id` cannot be verified.
    """
    from .parser import BLOCK_EMBED_RE, PAGE_EMBED_RE, REF_RE, parse_markdown_outline
    from .scope import can_read_body, classify_page

    if effective_rules is not None:
        sc = classify_page(page_name, effective_rules)  # type: ignore[arg-type]
        if not can_read_body(sc) or sc == "reference":
            return False, []

    if page_name not in parsed_cache:
        fp: Path | None = None
        if page_index is not None:
            from .locator import _is_within_root
            p_cand, p_err = page_index.resolve(page_name)  # type: ignore[attr-defined]
            if p_err is None and p_cand is not None:
                base_dir = graph_dir.resolve()
                try:
                    if not _has_symlink_ancestor(p_cand, base_dir):
                        p_res = p_cand.resolve()
                        if _is_within_root(p_res, base_dir) and p_res.is_file():
                            fp = p_res
                except (OSError, ValueError):
                    fp = None
        else:
            fp = _resolve_page_file_ro(graph_dir, page_name)
        if fp is None:
            parsed_cache[page_name] = None
        else:
            try:
                raw = fp.read_text(encoding="utf-8")
                blks, w_list = parse_markdown_outline(page_name, raw)
                dup_bids: set[str] = {
                    w.split(":", 2)[1].lower()
                    for w in w_list
                    if w.startswith("duplicate_id:") and len(w.split(":", 2)) >= 2
                }
                folded: dict[str, object] = {}
                for k, v in blks.items():
                    kl = k.lower()
                    if kl in folded or kl in dup_bids:
                        # Fail closed on duplicate / case-colliding block_id!
                        folded[kl] = None
                    else:
                        folded[kl] = v
                parsed_cache[page_name] = folded
            except (OSError, UnicodeDecodeError):
                parsed_cache[page_name] = None

    blks_map = parsed_cache[page_name]
    bid_low = block_id.lower()
    if not blks_map or bid_low not in blks_map or blks_map[bid_low] is None:
        return False, []

    blk = blks_map[bid_low]
    sub_txt = blk.subtree_text()  # type: ignore[attr-defined]
    page_embeds = {p.strip() for p in PAGE_EMBED_RE.findall(sub_txt) if p.strip()}
    blk_embeds = {b.lower() for b in BLOCK_EMBED_RE.findall(sub_txt)}
    blk_refs = {b.lower() for b in REF_RE.findall(sub_txt)} - blk_embeds

    out: list[tuple[str, str, bool]] = [(p, "", True) for p in sorted(page_embeds)]
    needed_bids = sorted(blk_embeds | blk_refs)
    if needed_bids:
        ph = ",".join("?" for _ in needed_bids)
        bid_rows = conn.execute(
            f"SELECT lower(block_id), page FROM block_index WHERE graph_id = ? AND lower(block_id) IN ({ph})",
            (graph_id, *needed_bids),
        ).fetchall()
        bid_to_pages: dict[str, list[str]] = {}
        for b_val, p_val in bid_rows:
            bid_to_pages.setdefault(str(b_val), []).append(str(p_val))
        # Fail closed if ANY block_id in the subtree cannot be resolved via block_index
        # (could belong to `exclude`/`catalog_only` or a post-scan edit!).
        for bid in needed_bids:
            if not bid_to_pages.get(bid):
                return False, []
        for bid in sorted(blk_embeds):
            for owner_p in sorted(set(bid_to_pages[bid])):
                out.append((owner_p, bid, True))
        for bid in sorted(blk_refs):
            for owner_p in sorted(set(bid_to_pages[bid])):
                out.append((owner_p, bid, False))
    return True, out


def collect_forward_content_deps(
    conn: sqlite3.Connection,
    graph_id: str,
    root_page: str,
    *,
    graph_dir: Path | None = None,
    effective_rules: object | None = None,
    legacy_page_bfs: bool = False,
    page_index: object | None = None,
) -> set[tuple[str, str]]:
    """Return {(dst_page, role)} contributing content to root_page without unrelated sibling spillover.

    - Always checks every resolved row directly recorded for `src_page = root_page` (which already
      holds `scan`'s recursive `expand_text()` results).
    - Conservatively closes whole-page embeds (`is_embed=1` and `dst_block_id=''`).
    - For block refs / block embeds (`dst_block_id != ''`) pointing into authorized `core`/`progressive`
      pages when `graph_dir` is available, inspects ONLY the referenced block's own subtree
      (catches child-block embeds like P2.4.1 Check 3 without spilling into unrelated sibling blocks!).
      Fails closed to full target-page `dependencies` only if the authorized file/block cannot be verified.
    - Plain `[[page]]` links are not in `dependencies` and never block learning.
    """
    visited_pages: set[str] = {root_page}
    visited_blocks: set[tuple[str, str]] = set()
    found: dict[str, str] = {}
    parsed_cache: dict[str, dict[str, object] | None] = {}

    def _record(dst_page: str, is_embed: bool) -> None:
        if not dst_page or dst_page == root_page:
            return
        role = "embedded" if is_embed else "referenced"
        if found.get(dst_page) != "embedded":
            found[dst_page] = role

    def _is_distillable_target(pname: str) -> bool:
        if effective_rules is not None:
            from .scope import classify_page
            return classify_page(pname, effective_rules) in ("core", "progressive")  # type: ignore[arg-type]
        row = conn.execute(
            "SELECT scope_state FROM catalog_state WHERE graph_id = ? AND page = ?",
            (graph_id, pname),
        ).fetchone()
        return bool(row and str(row[0]) in ("core", "progressive"))

    # Seed from `root_page`'s own stored `dependencies` rows
    frontier: list[tuple[str, str]] = [(root_page, "")]
    while frontier:
        cur_page, cur_bid = frontier.pop()
        if cur_bid and not legacy_page_bfs:
            # Verify ONLY the referenced block's own subtree (never unrelated sibling blocks!)
            if not _is_distillable_target(cur_page):
                continue
            if graph_dir is not None:
                ok_sub, sub_deps = _collect_subtree_deps(
                    conn, graph_id, graph_dir, cur_page, cur_bid,
                    effective_rules=effective_rules,
                    parsed_cache=parsed_cache,
                    page_index=page_index,
                )
                if ok_sub:
                    for dp, dbid, emb in sub_deps:
                        _record(dp, emb)
                        if not dp or dp == root_page or not _is_distillable_target(dp):
                            continue
                        if emb and not dbid:
                            if dp not in visited_pages:
                                visited_pages.add(dp)
                                frontier.append((dp, ""))
                        elif dbid and (dp, dbid) not in visited_blocks:
                            visited_blocks.add((dp, dbid))
                            frontier.append((dp, dbid))
                    continue
            else:
                # No graph_dir supplied: trust `scan`'s already-flattened rows on `root_page`
                continue

        # Root page or whole-page embed (or fail-closed fallback when block subtree unreadable)
        rows = conn.execute(
            "SELECT DISTINCT dst_page, dst_block_id, is_embed FROM dependencies WHERE graph_id = ? AND src_page = ?",
            (graph_id, cur_page),
        ).fetchall()
        for dst_page, dst_block_id, is_embed in rows:
            if not dst_page or dst_page == root_page:
                continue
            emb_b = bool(is_embed)
            bid_s = str(dst_block_id or "").strip()
            _record(dst_page, emb_b)
            if legacy_page_bfs:
                if dst_page not in visited_pages:
                    visited_pages.add(dst_page)
                    frontier.append((dst_page, ""))
            elif emb_b and not bid_s:
                if dst_page not in visited_pages:
                    visited_pages.add(dst_page)
                    frontier.append((dst_page, ""))
            elif bid_s and graph_dir is not None and _is_distillable_target(dst_page):
                if (dst_page, bid_s) not in visited_blocks:
                    visited_blocks.add((dst_page, bid_s))
                    frontier.append((dst_page, bid_s))
    return set(found.items())


# Backward-compatible alias
collect_forward_embed_deps = collect_forward_content_deps


def collect_reverse_dependents(conn: sqlite3.Connection, graph_id: str, root_page: str) -> set[str]:
    visited: set[str] = set()
    frontier = [root_page]
    while frontier:
        current = frontier.pop()
        rows = conn.execute(
            "SELECT DISTINCT src_page FROM dependencies WHERE graph_id = ? AND dst_page = ?",
            (graph_id, current),
        ).fetchall()
        for (src_page,) in rows:
            if src_page != root_page and src_page not in visited:
                visited.add(src_page)
                frontier.append(src_page)
    return visited


def invalidate_for_scope_change(
    conn: sqlite3.Connection,
    graph_id: str,
    page: str,
    new_scope_state: str,
    commit: bool = True,
) -> list[str]:
    dependents = sorted(collect_reverse_dependents(conn, graph_id, page))

    if new_scope_state == "exclude":
        conn.execute("DELETE FROM catalog_state WHERE graph_id = ? AND page = ?", (graph_id, page))
        conn.execute("DELETE FROM block_index WHERE graph_id = ? AND page = ?", (graph_id, page))
        conn.execute("DELETE FROM unresolved_refs WHERE graph_id = ? AND src_page = ?", (graph_id, page))
        conn.execute("DELETE FROM dependencies WHERE graph_id = ? AND src_page = ?", (graph_id, page))
        conn.execute("UPDATE manual_corrections SET isolated = 1 WHERE graph_id = ? AND page = ?", (graph_id, page))
    elif new_scope_state == "catalog_only":
        conn.execute(
            """
            INSERT INTO catalog_state (graph_id, page, scope_state, mtime_ns, size_bytes, fingerprint, primary_fingerprint, status, completeness, machine_summary, last_error)
            VALUES (?, ?, 'catalog_only', NULL, NULL, NULL, NULL, 'catalog_only', 'restricted', NULL, NULL)
            ON CONFLICT(graph_id, page) DO UPDATE SET
                scope_state = 'catalog_only',
                mtime_ns = NULL,
                size_bytes = NULL,
                fingerprint = NULL,
                primary_fingerprint = NULL,
                status = 'catalog_only',
                completeness = 'restricted',
                machine_summary = NULL,
                last_error = NULL
            """,
            (graph_id, page),
        )
        conn.execute("DELETE FROM block_index WHERE graph_id = ? AND page = ?", (graph_id, page))
        conn.execute("DELETE FROM unresolved_refs WHERE graph_id = ? AND src_page = ?", (graph_id, page))
        conn.execute("DELETE FROM dependencies WHERE graph_id = ? AND src_page = ?", (graph_id, page))
        conn.execute("UPDATE manual_corrections SET isolated = 1 WHERE graph_id = ? AND page = ?", (graph_id, page))
    elif new_scope_state == "reference":
        conn.execute(
            """
            UPDATE catalog_state
            SET scope_state = 'reference', status = 'reference', machine_summary = NULL, last_error = NULL
            WHERE graph_id = ? AND page = ?
            """,
            (graph_id, page),
        )
        conn.execute("UPDATE manual_corrections SET isolated = 1 WHERE graph_id = ? AND page = ?", (graph_id, page))

    for dep in dependents:
        conn.execute(
            "UPDATE catalog_state SET status = 'stale', fingerprint = NULL, machine_summary = NULL WHERE graph_id = ? AND page = ?",
            (graph_id, dep),
        )

    if commit:
        conn.commit()
    return dependents


def mark_read_failed(
    conn: sqlite3.Connection,
    graph_id: str,
    page: str,
    scope_state: str,
    error_msg: str,
    commit: bool = True,
) -> list[str]:
    dependents = sorted(collect_reverse_dependents(conn, graph_id, page))
    conn.execute(
        """
        INSERT INTO catalog_state (graph_id, page, scope_state, mtime_ns, size_bytes, fingerprint, status, completeness, machine_summary, last_error)
        VALUES (?, ?, ?, NULL, NULL, NULL, 'read_failed', 'read_failed', NULL, ?)
        ON CONFLICT(graph_id, page) DO UPDATE SET
            scope_state = excluded.scope_state,
            status = 'read_failed',
            completeness = 'read_failed',
            machine_summary = NULL,
            last_error = excluded.last_error
        """,
        (graph_id, page, scope_state, error_msg),
    )
    for dep in dependents:
        conn.execute(
            "UPDATE catalog_state SET status = 'stale', fingerprint = NULL, machine_summary = NULL WHERE graph_id = ? AND page = ?",
            (graph_id, dep),
        )
    if commit:
        conn.commit()
    return dependents


def should_distill(conn: sqlite3.Connection, graph_id: str, page: str, new_fingerprint: str) -> bool:
    row = conn.execute(
        "SELECT fingerprint, status FROM catalog_state WHERE graph_id = ? AND page = ?",
        (graph_id, page),
    ).fetchone()
    if row is None:
        return True
    old_fp, status = row
    return not (old_fp == new_fingerprint and status == "fresh")


def upsert_page_state(
    conn: sqlite3.Connection,
    graph_id: str,
    page: str,
    scope_state: str,
    fingerprint: str | None,
    status: str,
    machine_summary: str | None = None,
    mtime_ns: int | None = None,
    size_bytes: int | None = None,
    last_error: str | None = None,
    completeness: str = "complete",
    primary_fingerprint: str | None = None,
    commit: bool = True,
) -> None:
    conn.execute(
        """
        INSERT INTO catalog_state (graph_id, page, scope_state, mtime_ns, size_bytes, fingerprint, primary_fingerprint, status, completeness, machine_summary, last_error)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(graph_id, page) DO UPDATE SET
            scope_state = excluded.scope_state,
            mtime_ns = COALESCE(excluded.mtime_ns, catalog_state.mtime_ns),
            size_bytes = COALESCE(excluded.size_bytes, catalog_state.size_bytes),
            fingerprint = excluded.fingerprint,
            primary_fingerprint = COALESCE(excluded.primary_fingerprint, catalog_state.primary_fingerprint),
            status = excluded.status,
            completeness = excluded.completeness,
            machine_summary = COALESCE(excluded.machine_summary, catalog_state.machine_summary),
            last_error = excluded.last_error
        """,
        (graph_id, page, scope_state, mtime_ns, size_bytes, fingerprint, primary_fingerprint, status, completeness, machine_summary, last_error),
    )
    if commit:
        conn.commit()


def save_manual_correction(conn: sqlite3.Connection, graph_id: str, page: str, correction_text: str) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO manual_corrections (graph_id, page, correction_text, isolated) VALUES (?, ?, ?, 0)",
        (graph_id, page, correction_text),
    )
    conn.commit()


def get_manual_correction(conn: sqlite3.Connection, graph_id: str, page: str) -> tuple[str, bool] | None:
    row = conn.execute(
        "SELECT correction_text, isolated FROM manual_corrections WHERE graph_id = ? AND page = ?",
        (graph_id, page),
    ).fetchone()
    return (row[0], bool(row[1])) if row else None
