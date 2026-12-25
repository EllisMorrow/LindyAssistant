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


def collect_forward_content_deps(conn: sqlite3.Connection, graph_id: str, root_page: str) -> set[tuple[str, str]]:
    """Return {(dst_page, role)} transitively contributing expanded content to root_page.

    Includes BOTH embeds (`is_embed=1`, role='embedded') AND ordinary block refs (`is_embed=0`, role='referenced'),
    since `expand_text` expands the target text of both. Plain `[[page]]` links are NOT in `dependencies`
    and therefore never block learning the primary page.
    """
    visited: set[str] = {root_page}
    found: dict[str, str] = {}
    frontier = [root_page]
    while frontier:
        current = frontier.pop()
        rows = conn.execute(
            "SELECT DISTINCT dst_page, is_embed FROM dependencies WHERE graph_id = ? AND src_page = ?",
            (graph_id, current),
        ).fetchall()
        for dst_page, is_embed in rows:
            if not dst_page or dst_page == root_page:
                continue
            role = "embedded" if is_embed else "referenced"
            # Strongest role wins if a page is both embedded and referenced.
            if found.get(dst_page) != "embedded":
                found[dst_page] = role
            if dst_page not in visited:
                visited.add(dst_page)
                frontier.append(dst_page)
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
