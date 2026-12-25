"""Classic local full-text retrieval index (SQLite FTS5 + BM25 + CJK bigrams).

Pure Python stdlib + SQLite FTS5 (no third-party dependencies, no vector DB, no background daemon).
Design guarantees:
- Derived & rebuildable: stays on schema v9; old v9 backups work seamlessly and rebuild locally.
- Zero-leak indexing: `withdrawn` and `isolated` items are NEVER kept in `knowledge_fts`.
- Safe degradation: if SQLite was built without FTS5, all calls return cleanly and recall
  falls back to the exact P0 scan path with zero errors.
- Symbol/operator safety: symbol-bearing tokens (`C++`, `C#`, `.NET`, `>=50%`, `P/E`, `v0.3.21`)
  are encoded collision-free as `x_<hex>` alongside alphanumeric sub-tokens, and every query token
  is double-quoted so `AND`/`OR`/`NOT`/`NEAR` never trigger FTS5 syntax errors.
- Incremental sync with drift safety: SQLite triggers record raw-SQL mutations in `fts_dirty`;
  Python mutators also sync directly and clear `fts_dirty` so normal paths do near-zero work.
"""
from __future__ import annotations

import json
import re
import sqlite3
import time

# Bump whenever tokenization, column layout, mapping table, or BM25 semantics change to trigger local rebuild.
FTS_INDEX_VERSION = "4"

# Field weights passed to bm25(knowledge_fts, title, topic, cond, exc, content, source, alias, cue)
# NOTE: `confusable` cues are DELIBERATELY excluded from positive FTS5 columns!
BM25_WEIGHTS: tuple[float, ...] = (8.0, 3.0, 3.5, 3.5, 2.0, 1.5, 4.0, 1.8)

_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
# Match symbol-bearing terms (e.g. C++, C#, .NET, S&P500, P/E, R:R, >=50%, -5%, v0.3.21, UTF-8, ±2%)
# OR plain ASCII alphanumeric words/numbers.
_ASCII_TOKEN_RE = re.compile(
    r"(?:>=|<=|!=|==|[.+#±\-])?[A-Za-z0-9][A-Za-z0-9_+\-./:#&%<>=!@]*(?:[+#%])*"
)
_ALNUM_SUB_RE = re.compile(r"[A-Za-z0-9]+")
_HAS_SYM_RE = re.compile(r"[^A-Za-z0-9]")

# Small domain-neutral set of pure grammatical/filler CJK bigrams ignored ONLY in Stage-C
# loose natural-sentence fallback (n >= 7) so long queries do not collide with conversational cues.
# Negation, order, comparison, and quantity terms (e.g. 不能/不要/不是/没有/不会/之前/之后/不同/一样/太多/太少)
# are deliberately PRESERVED so Stage-C never silently flips logical semantics.
_STAGE_C_STOP_BIGRAMS = frozenset({
    "什么", "怎么", "如何", "为何", "哪几", "哪种", "几种", "哪个", "哪些", "哪里", "多少",
    "还是", "或者", "如果", "但是", "不过", "因为", "所以", "虽然", "而且",
    "容易", "可能", "应该", "需要", "想要", "觉得", "感觉", "知道", "明白",
    "到底", "究竟", "大概", "一般", "通常", "其实", "真的", "非常", "特别",
    "比较", "有点", "一些", "一个", "这个", "那个", "这样", "那样", "这么",
    "那么", "自己", "我们", "他们", "你们", "别人", "大家", "时候", "现在",
    "可以", "就是", "也是", "都是", "还有", "以及", "关于", "对于", "通过",
    "进行", "开始", "里面", "外面", "上面", "下面",
})
_STAGE_C_STOP_RE = re.compile("|".join(sorted(_STAGE_C_STOP_BIGRAMS, key=len, reverse=True)))

# Logical negation/order/comparison/quantity bigrams are deliberately KEPT in Stage-C
# output (and in exact/phrase/Stage-A/B ranking), but may NOT by themselves trigger a
# Stage-C loose fallback hit when zero topical/content tokens overlap.
_STAGE_C_MODIFIER_BIGRAMS = frozenset({
    "不能", "不要", "不是", "没有", "不会", "之前", "之后", "不同", "一样",
    "太多", "太少", "是不", "能不", "要不", "会不", "有没",
})

_FTS5_AVAILABLE_CACHE: dict[str, bool] = {}


def is_fts5_available(conn: sqlite3.Connection | None = None) -> bool:
    """Return True if the active SQLite build supports FTS5 (cached safely)."""
    cached = _FTS5_AVAILABLE_CACHE.get("global")
    if cached is not None:
        return cached
    ok = False
    try:
        if conn is not None:
            opts = [str(r[0]).upper() for r in conn.execute("PRAGMA compile_options").fetchall()]
            if any("FTS5" in o for o in opts):
                ok = True
        if not ok:
            mem = sqlite3.connect(":memory:")
            try:
                mem.execute("CREATE VIRTUAL TABLE _fts5_probe USING fts5(x)")
                ok = True
            finally:
                mem.close()
    except sqlite3.OperationalError:
        ok = False
    _FTS5_AVAILABLE_CACHE["global"] = ok
    return ok


def _encode_sym_token(tok_l: str) -> str:
    return "x_" + tok_l.encode("utf-8").hex()


def tokenize_for_fts(text: str) -> list[str]:
    """Tokenize mixed Chinese/English/numbers/symbols into FTS5-safe normalized tokens."""
    if not text:
        return []
    out: list[str] = []

    # 1. CJK runs: 1-char preserved (negations/single concepts), 2+ overlapping bigrams in order.
    #    Multi-char phrases are queried via exact adjacent bigram phrase match (`"价格 格行 行为"`),
    #    so exact substrings match reliably inside arbitrarily long paragraphs with smaller index size.
    for m in _CJK_RE.finditer(text):
        run = m.group(0)
        n = len(run)
        if n <= 2:
            out.append(run)
        else:
            for i in range(n - 1):
                out.append(run[i : i + 2])

    # 2. ASCII / mixed words, acronyms, numbers, and symbol-bearing terms.
    stripped_cjk = _CJK_RE.sub(" ", text)
    for m in _ASCII_TOKEN_RE.finditer(stripped_cjk):
        raw = m.group(0).lstrip(",;:!?)(").rstrip(".,;:!?)(")
        if not raw:
            continue
        low = raw.lower()
        if _HAS_SYM_RE.search(low):
            # Exact collision-free token (distinguishes C++ vs C#, >=50% vs 50%, v0.3.21 vs v0321)
            out.append(_encode_sym_token(low))
            # Also emit alphanumeric sub-parts so partial queries still recall
            for sub in _ALNUM_SUB_RE.findall(low):
                if len(sub) >= 2 or (len(sub) == 1 and sub.isdigit()):
                    out.append(sub)
        else:
            out.append(low)
    return out


def tokenize_query_term_fts(term: str) -> list[str]:
    """Return FTS5-safe query tokens for a single query term/phrase.

    Unlike indexing, avoids emitting noisy single-char duplicates when bigrams exist,
    while preserving exact symbol-encoded tokens and standalone 1-char CJK negations.
    """
    t = (term or "").strip()
    if not t:
        return []
    low = t.lower()
    # If the whole term is a pure symbol-bearing token (e.g. `c++`, `>=50%`, `v0.3.21`), match exact hex token!
    if " " not in low and not _CJK_RE.search(low) and _HAS_SYM_RE.search(low):
        m = _ASCII_TOKEN_RE.fullmatch(low)
        if m:
            return [_encode_sym_token(low)]
    toks: list[str] = []
    seen: set[str] = set()
    for tk in tokenize_for_fts(low):
        if tk not in seen:
            seen.add(tk)
            toks.append(tk)
    return toks


def _fts_quote(tok: str) -> str:
    return '"' + tok.replace('"', '""') + '"'


def _build_term_fts_expr(term: str) -> str | None:
    t = (term or "").strip()
    if not t:
        return None
    low = t.lower()
    if " " not in low and not _CJK_RE.search(low) and _HAS_SYM_RE.search(low):
        m = _ASCII_TOKEN_RE.fullmatch(low)
        if m:
            return _fts_quote(_encode_sym_token(low))
    # For a single CJK run of length >= 3, use exact adjacent bigram phrase matching in FTS5!
    cjk_m = _CJK_RE.fullmatch(low)
    if cjk_m:
        n = len(low)
        if n <= 2:
            return _fts_quote(low)
        bgs = [low[i : i + 2] for i in range(n - 1)]
        return _fts_quote(" ".join(bgs))
    toks = tokenize_query_term_fts(low)
    if not toks:
        return None
    if len(toks) == 1:
        return _fts_quote(toks[0])
    # Drop redundant full-run tokens when bigrams already cover them inside an AND phrase? Keep exact if CJK run <= 6
    return "(" + " AND ".join(_fts_quote(tk) for tk in toks) + ")"


def build_fts_match_expressions(
    raw_queries: list[str],
    *,
    aliases: dict[str, list[str]] | None = None,
) -> tuple[str | None, str | None, list[str]]:
    """Build `(and_expr, or_expr, fallback_or_tokens)` from raw queries + optional `query_aliases`.

    Each whitespace/punctuation-delimited concept forms one group; aliases inside a group
    are OR'd together so synonym expansion preserves multi-concept AND semantics.
    """
    split_re = re.compile(r"[\s、，,。；;：:/\\|！？?!（）()\[\]【】]+")
    # Preserve symbol-bearing terms like `P/E`, `R:R`, `>=50%`, `v0.3.21` BEFORE generic punctuation splitting!
    sym_split_re = re.compile(r"[\s、，,。；;！？?!（）()\[\]【】]+")

    alias_lookup: dict[str, list[str]] = {}
    if aliases:
        for k, vals in aliases.items():
            kl = str(k).strip().lower()
            if kl:
                vlist = [str(v).strip() for v in vals if str(v).strip()]
                if vlist:
                    alias_lookup[kl] = vlist

    group_exprs: list[str] = []
    seen_groups: set[str] = set()
    loose_and_exprs: list[str] = []
    seen_loose: set[str] = set()

    def _add_loose_group(part_text: str) -> None:
        low_p = part_text.lower()
        cjk_m = _CJK_RE.fullmatch(low_p)
        if cjk_m:
            n = len(low_p)
            if 4 <= n <= 6:
                chunks = [low_p[i : i + 2] for i in range(0, n - 1, 2)]
                if len(chunks) >= 2:
                    expr = "(" + " AND ".join(_fts_quote(c) for c in dict.fromkeys(chunks)) + ")"
                    if expr not in seen_loose:
                        seen_loose.add(expr)
                        loose_and_exprs.append(expr)
            elif n >= 7:
                # Split on grammatical filler terms first so cross-boundary phantom bigrams cannot form.
                for seg in _STAGE_C_STOP_RE.split(low_p):
                    if len(seg) < 2:
                        continue
                    for i in range(len(seg) - 1):
                        bg_q = _fts_quote(seg[i : i + 2])
                        if bg_q not in seen_loose:
                            seen_loose.add(bg_q)
                            loose_and_exprs.append(bg_q)
        elif len(low_p) >= 7:
            # Long mixed CJK+ASCII natural sentence (no spaces): extract ASCII words + CJK bigrams for Stage C.
            cleaned_p = _STAGE_C_STOP_RE.sub(" ", low_p)
            for tk in tokenize_for_fts(cleaned_p):
                if len(tk) >= 2 and not tk.startswith("x_"):
                    tk_q = _fts_quote(tk)
                    if tk_q not in seen_loose:
                        seen_loose.add(tk_q)
                        loose_and_exprs.append(tk_q)

    for raw_q in raw_queries:
        q = (raw_q or "").strip()
        if not q:
            continue
        q_l = q.lower()
        # Whole-phrase aliases if defined (supports multi-word aliases like "covering index"!)
        phrase_aliases = alias_lookup.get(q_l, [])
        parts = [p.strip() for p in sym_split_re.split(q) if p.strip()]
        if not parts:
            parts = [p.strip() for p in split_re.split(q) if p.strip()]
        q_sub_groups: list[str] = []
        for part in parts:
            part_l = part.lower()
            cands = [part] + alias_lookup.get(part_l, [])
            if len(parts) == 1:
                cands.extend(phrase_aliases)
            exprs_in_grp: list[str] = []
            for cand in dict.fromkeys(cands):
                ex = _build_term_fts_expr(cand)
                if ex and ex not in exprs_in_grp:
                    exprs_in_grp.append(ex)
                _add_loose_group(cand)
            if not exprs_in_grp:
                continue
            g_expr = exprs_in_grp[0] if len(exprs_in_grp) == 1 else "(" + " OR ".join(exprs_in_grp) + ")"
            q_sub_groups.append(g_expr)
            if len(parts) == 1 and g_expr not in seen_groups:
                seen_groups.add(g_expr)
                group_exprs.append(g_expr)
        if len(parts) >= 2:
            if phrase_aliases:
                pa_exprs = [ex for pa in dict.fromkeys(phrase_aliases) if (ex := _build_term_fts_expr(pa))]
                if q_sub_groups:
                    combined = "(" + " AND ".join(q_sub_groups) + ")"
                    alt_expr = "(" + " OR ".join([combined, *pa_exprs]) + ")"
                    if alt_expr not in seen_groups:
                        seen_groups.add(alt_expr)
                        group_exprs.append(alt_expr)
            else:
                for g_expr in q_sub_groups:
                    if g_expr not in seen_groups:
                        seen_groups.add(g_expr)
                        group_exprs.append(g_expr)

    if not group_exprs:
        return None, None, loose_and_exprs
    if len(group_exprs) == 1:
        return None, group_exprs[0], loose_and_exprs
    and_expr = " AND ".join(group_exprs)
    or_expr = " OR ".join(group_exprs)
    return and_expr, or_expr, loose_and_exprs


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name = ? AND type IN ('table', 'view')",
            (name,),
        ).fetchone()
        is not None
    )


_REQUIRED_KI_TRIGGERS = frozenset({"trg_ki_fts_ai", "trg_ki_fts_au", "trg_ki_fts_ad"})
_REQUIRED_KS_TRIGGERS = frozenset({"trg_ks_fts_ai", "trg_ks_fts_au", "trg_ks_fts_ad"})
_REQUIRED_KC_TRIGGERS = frozenset({"trg_kc_fts_ai", "trg_kc_fts_au", "trg_kc_fts_ad"})


def _missing_sync_triggers(conn: sqlite3.Connection) -> set[str]:
    needed = set(_REQUIRED_KI_TRIGGERS)
    if _table_exists(conn, "knowledge_sources"):
        needed.update(_REQUIRED_KS_TRIGGERS)
    if _table_exists(conn, "knowledge_cues"):
        needed.update(_REQUIRED_KC_TRIGGERS)
    present = {
        str(r[0])
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'trigger' AND name LIKE 'trg_k%_fts_%'"
        ).fetchall()
    }
    return needed - present


def ensure_fts_schema(conn: sqlite3.Connection) -> bool:
    """Idempotently create `fts_dirty`, sync triggers, and (if available) `knowledge_fts`.

    Keeps schema_version at v9. Invalidates `fts_built='0'` whenever ANY required derived
    table (`knowledge_fts` or `fts_dirty`), sync trigger, or `fts_index_version` was missing
    or drifted, so pending edits can never be silently dropped.
    """
    if not _table_exists(conn, "knowledge_items"):
        conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute("CREATE TABLE IF NOT EXISTS fts_dirty (knowledge_id TEXT PRIMARY KEY)")
        return False
    had_dirty = _table_exists(conn, "fts_dirty")
    had_map = _table_exists(conn, "fts_rowid_map")
    had_fts = _table_exists(conn, "knowledge_fts")
    missing_trigs = _missing_sync_triggers(conn)

    conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    conn.execute("CREATE TABLE IF NOT EXISTS fts_dirty (knowledge_id TEXT PRIMARY KEY)")
    # Pure-derived stable mapping decouples FTS5 from SQLite's implicit knowledge_items.rowid
    # (immune to VACUUM rowid reassignment; stays on schema v11).
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS fts_rowid_map (
            fts_rowid INTEGER PRIMARY KEY,
            knowledge_id TEXT UNIQUE NOT NULL
        )
        """
    )
    # Lightweight standard-SQLite triggers track raw-SQL edits outside Python helpers.
    conn.execute(
        """
        CREATE TRIGGER IF NOT EXISTS trg_ki_fts_ai AFTER INSERT ON knowledge_items
        BEGIN
            INSERT OR IGNORE INTO fts_dirty (knowledge_id) VALUES (NEW.knowledge_id);
        END
        """
    )
    conn.execute(
        """
        CREATE TRIGGER IF NOT EXISTS trg_ki_fts_au
        AFTER UPDATE OF title, topic, content, conditions_json, exceptions_json, status ON knowledge_items
        BEGIN
            INSERT OR IGNORE INTO fts_dirty (knowledge_id) VALUES (NEW.knowledge_id);
        END
        """
    )
    conn.execute(
        """
        CREATE TRIGGER IF NOT EXISTS trg_ki_fts_ad AFTER DELETE ON knowledge_items
        BEGIN
            INSERT OR IGNORE INTO fts_dirty (knowledge_id) VALUES (OLD.knowledge_id);
        END
        """
    )
    if _table_exists(conn, "knowledge_sources"):
        conn.execute(
            """
            CREATE TRIGGER IF NOT EXISTS trg_ks_fts_ai AFTER INSERT ON knowledge_sources
            BEGIN
                INSERT OR IGNORE INTO fts_dirty (knowledge_id) VALUES (NEW.knowledge_id);
            END
            """
        )
        conn.execute(
            """
            CREATE TRIGGER IF NOT EXISTS trg_ks_fts_au
            AFTER UPDATE OF source_page, role ON knowledge_sources
            BEGIN
                INSERT OR IGNORE INTO fts_dirty (knowledge_id) VALUES (NEW.knowledge_id);
                INSERT OR IGNORE INTO fts_dirty (knowledge_id) VALUES (OLD.knowledge_id);
            END
            """
        )
        conn.execute(
            """
            CREATE TRIGGER IF NOT EXISTS trg_ks_fts_ad AFTER DELETE ON knowledge_sources
            BEGIN
                INSERT OR IGNORE INTO fts_dirty (knowledge_id) VALUES (OLD.knowledge_id);
            END
            """
        )
    if _table_exists(conn, "knowledge_cues"):
        conn.execute(
            """
            CREATE TRIGGER IF NOT EXISTS trg_kc_fts_ai AFTER INSERT ON knowledge_cues
            BEGIN
                INSERT OR IGNORE INTO fts_dirty (knowledge_id) VALUES (NEW.knowledge_id);
            END
            """
        )
        conn.execute(
            """
            CREATE TRIGGER IF NOT EXISTS trg_kc_fts_au
            AFTER UPDATE OF cue_kind, cue_text, status ON knowledge_cues
            BEGIN
                INSERT OR IGNORE INTO fts_dirty (knowledge_id) VALUES (NEW.knowledge_id);
                INSERT OR IGNORE INTO fts_dirty (knowledge_id) VALUES (OLD.knowledge_id);
            END
            """
        )
        conn.execute(
            """
            CREATE TRIGGER IF NOT EXISTS trg_kc_fts_ad AFTER DELETE ON knowledge_cues
            BEGIN
                INSERT OR IGNORE INTO fts_dirty (knowledge_id) VALUES (OLD.knowledge_id);
            END
            """
        )
    if not is_fts5_available(conn):
        return False
    # If existing FTS table has an older column layout (e.g. v2 without alias_tok/cue_tok),
    # drop & recreate cleanly so rebuild populates all 8 columns!
    ver_row = conn.execute("SELECT value FROM meta WHERE key = 'fts_index_version'").fetchone()
    if had_fts and (ver_row is None or str(ver_row[0]) != FTS_INDEX_VERSION):
        try:
            conn.execute("DROP TABLE IF EXISTS knowledge_fts")
            had_fts = False
        except sqlite3.OperationalError:
            pass
    try:
        conn.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_fts USING fts5(
                title_tok,
                topic_tok,
                cond_tok,
                exc_tok,
                content_tok,
                source_tok,
                alias_tok,
                cue_tok,
                tokenize='unicode61 remove_diacritics 0'
            )
            """
        )
    except sqlite3.OperationalError:
        _FTS5_AVAILABLE_CACHE["global"] = False
        return False
    # If ANY required table or sync trigger was missing/dropped and freshly recreated, OR index
    # format version drifted, force `fts_built = '0'` so the next query rebuilds reliably!
    if not had_fts or not had_dirty or not had_map or bool(missing_trigs) or ver_row is None or str(ver_row[0]) != FTS_INDEX_VERSION:
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('fts_built', '0')")
    return True


def _doc_tokens_tuple(
    title: str,
    topic: str,
    cond_j: str,
    exc_j: str,
    content: str,
    source_pages: list[str],
    alias_cues: list[str] | None = None,
    phenomenon_cues: list[str] | None = None,
) -> tuple[str, str, str, str, str, str, str, str]:
    try:
        conds = json.loads(cond_j or "[]")
        cond_txt = " ".join(str(x) for x in conds) if isinstance(conds, list) else str(conds)
    except (json.JSONDecodeError, TypeError):
        cond_txt = cond_j or ""
    try:
        excs = json.loads(exc_j or "[]")
        exc_txt = " ".join(str(x) for x in excs) if isinstance(excs, list) else str(excs)
    except (json.JSONDecodeError, TypeError):
        exc_txt = exc_j or ""
    src_txt = " ".join(source_pages)
    alias_txt = " ".join(alias_cues or [])
    cue_txt = " ".join(phenomenon_cues or [])
    return (
        " ".join(tokenize_for_fts(title or "")),
        " ".join(tokenize_for_fts(topic or "")),
        " ".join(tokenize_for_fts(cond_txt)),
        " ".join(tokenize_for_fts(exc_txt)),
        " ".join(tokenize_for_fts(content or "")),
        " ".join(tokenize_for_fts(src_txt)),
        " ".join(tokenize_for_fts(alias_txt)),
        " ".join(tokenize_for_fts(cue_txt)),
    )


def sync_fts_for_id(
    conn: sqlite3.Connection,
    knowledge_id: str,
    *,
    commit: bool = False,
    _reraise: bool = False,
) -> None:
    """Incrementally sync a single `knowledge_id` into `knowledge_fts` (deletes hidden rows).

    Never commits a caller's pre-existing open transaction when invoked with `commit=True`
    while `conn.in_transaction` is already active; degrades cleanly on FTS operational errors
    (leaving `fts_dirty` marked for later rebuild without aborting authoritative writes),
    unless `_reraise=True` (used by `ensure_fts_synced` so read-only/failing DBs fall back cleanly).
    """
    if not is_fts5_available(conn) or not _table_exists(conn, "knowledge_fts") or not _table_exists(conn, "fts_rowid_map"):
        return
    caller_in_tx = conn.in_transaction
    try:
        map_row = conn.execute(
            "SELECT fts_rowid FROM fts_rowid_map WHERE knowledge_id = ?",
            (knowledge_id,),
        ).fetchone()
        old_fts_rid = int(map_row[0]) if map_row is not None else None
        row = conn.execute(
            """
            SELECT title, topic, conditions_json, exceptions_json, content, status
            FROM knowledge_items
            WHERE knowledge_id = ?
            """,
            (knowledge_id,),
        ).fetchone()
        if old_fts_rid is not None:
            conn.execute("DELETE FROM knowledge_fts WHERE rowid = ?", (old_fts_rid,))
        if row is None:
            if old_fts_rid is not None:
                conn.execute("DELETE FROM fts_rowid_map WHERE fts_rowid = ?", (old_fts_rid,))
            if _table_exists(conn, "fts_dirty"):
                conn.execute("DELETE FROM fts_dirty WHERE knowledge_id = ?", (knowledge_id,))
            if commit and not caller_in_tx:
                conn.commit()
            return
        title, topic, cond_j, exc_j, content, status = row
        if status in ("withdrawn", "isolated"):
            if old_fts_rid is not None:
                conn.execute("DELETE FROM fts_rowid_map WHERE fts_rowid = ?", (old_fts_rid,))
        else:
            if old_fts_rid is None:
                cur_m = conn.execute("INSERT INTO fts_rowid_map (knowledge_id) VALUES (?)", (knowledge_id,))
                fts_rid = int(cur_m.lastrowid)
            else:
                fts_rid = old_fts_rid
            src_pages = [
                str(r[0])
                for r in conn.execute(
                    "SELECT source_page FROM knowledge_sources WHERE knowledge_id = ?",
                    (knowledge_id,),
                ).fetchall()
            ]
            alias_cues: list[str] = []
            phen_cues: list[str] = []
            if _table_exists(conn, "knowledge_cues"):
                for ck, ct in conn.execute(
                    "SELECT cue_kind, cue_text FROM knowledge_cues WHERE knowledge_id = ? AND status = 'active' AND cue_kind IN ('alias', 'phenomenon_cue')",
                    (knowledge_id,),
                ).fetchall():
                    if ck == "alias":
                        alias_cues.append(str(ct))
                    else:
                        phen_cues.append(str(ct))
            toks = _doc_tokens_tuple(title, topic, cond_j, exc_j, content, src_pages, alias_cues, phen_cues)
            conn.execute(
                "INSERT INTO knowledge_fts (rowid, title_tok, topic_tok, cond_tok, exc_tok, content_tok, source_tok, alias_tok, cue_tok) VALUES (?,?,?,?,?,?,?,?,?)",
                (fts_rid, *toks),
            )
        if _table_exists(conn, "fts_dirty"):
            conn.execute("DELETE FROM fts_dirty WHERE knowledge_id = ?", (knowledge_id,))
        if commit and not caller_in_tx:
            conn.commit()
    except (sqlite3.OperationalError, sqlite3.DatabaseError):
        if _reraise:
            raise
        # Leave fts_dirty entry intact so the next recall/rebuild safely repairs the derived index.
        if _table_exists(conn, "fts_dirty"):
            try:
                conn.execute("INSERT OR IGNORE INTO fts_dirty (knowledge_id) VALUES (?)", (knowledge_id,))
            except sqlite3.Error:
                pass


def delete_fts_by_rowid(conn: sqlite3.Connection, rowid: int) -> None:
    if not is_fts5_available(conn) or not _table_exists(conn, "knowledge_fts"):
        return
    conn.execute("DELETE FROM knowledge_fts WHERE rowid = ?", (rowid,))


def rebuild_fts_index(conn: sqlite3.Connection, *, graph_id: str | None = None, commit: bool = True) -> dict[str, object]:
    """Rebuild `knowledge_fts` purely locally from SQLite (zero AI re-learning required)."""
    t0 = time.perf_counter()
    caller_in_tx = conn.in_transaction
    if not ensure_fts_schema(conn):
        return {"fts5_available": False, "indexed_count": 0, "skipped_hidden": 0, "elapsed_ms": 0.0}

    # Mark index unbuilt BEFORE clearing so an interrupted rebuild always retries safely.
    if graph_id is None:
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('fts_built', '0')")

    # Pre-fetch source pages & active positive cues grouped by knowledge_id (confusable NEVER indexed!)
    src_map: dict[str, list[str]] = {}
    alias_map: dict[str, list[str]] = {}
    phen_map: dict[str, list[str]] = {}
    has_cues_tbl = _table_exists(conn, "knowledge_cues")
    if graph_id:
        s_rows = conn.execute(
            "SELECT knowledge_id, source_page FROM knowledge_sources WHERE graph_id = ?",
            (graph_id,),
        ).fetchall()
        c_rows = (
            conn.execute(
                "SELECT knowledge_id, cue_kind, cue_text FROM knowledge_cues WHERE graph_id = ? AND status = 'active' AND cue_kind IN ('alias', 'phenomenon_cue')",
                (graph_id,),
            ).fetchall()
            if has_cues_tbl
            else []
        )
        old_map_rows = conn.execute(
            "SELECT m.fts_rowid FROM fts_rowid_map m JOIN knowledge_items k ON k.knowledge_id = m.knowledge_id WHERE k.graph_id = ?",
            (graph_id,),
        ).fetchall()
        target_rids = [int(r[0]) for r in old_map_rows]
        if target_rids:
            for i in range(0, len(target_rids), 500):
                chunk = target_rids[i : i + 500]
                ph = ",".join("?" for _ in chunk)
                conn.execute(f"DELETE FROM knowledge_fts WHERE rowid IN ({ph})", chunk)
                conn.execute(f"DELETE FROM fts_rowid_map WHERE fts_rowid IN ({ph})", chunk)
        max_row = conn.execute("SELECT COALESCE(MAX(fts_rowid), 0) FROM fts_rowid_map").fetchone()
        next_rid = int(max_row[0] or 0) + 1
        ki_cur = conn.execute(
            "SELECT knowledge_id, title, topic, conditions_json, exceptions_json, content, status FROM knowledge_items WHERE graph_id = ?",
            (graph_id,),
        )
    else:
        s_rows = conn.execute("SELECT knowledge_id, source_page FROM knowledge_sources").fetchall()
        c_rows = (
            conn.execute(
                "SELECT knowledge_id, cue_kind, cue_text FROM knowledge_cues WHERE status = 'active' AND cue_kind IN ('alias', 'phenomenon_cue')"
            ).fetchall()
            if has_cues_tbl
            else []
        )
        conn.execute("DELETE FROM knowledge_fts")
        conn.execute("DELETE FROM fts_rowid_map")
        next_rid = 1
        ki_cur = conn.execute(
            "SELECT knowledge_id, title, topic, conditions_json, exceptions_json, content, status FROM knowledge_items"
        )

    for kid, sp in s_rows:
        src_map.setdefault(str(kid), []).append(str(sp))
    for kid, ck, ct in c_rows:
        if ck == "alias":
            alias_map.setdefault(str(kid), []).append(str(ct))
        else:
            phen_map.setdefault(str(kid), []).append(str(ct))

    indexed = 0
    skipped = 0
    map_batch: list[tuple[int, str]] = []
    fts_batch: list[tuple[int, str, str, str, str, str, str, str, str]] = []
    while True:
        rows = ki_cur.fetchmany(1000)
        if not rows:
            break
        for kid, title, topic, cond_j, exc_j, content, status in rows:
            if status in ("withdrawn", "isolated"):
                skipped += 1
                continue
            ks = str(kid)
            toks = _doc_tokens_tuple(
                title, topic, cond_j, exc_j, content,
                src_map.get(ks, []), alias_map.get(ks), phen_map.get(ks),
            )
            map_batch.append((next_rid, ks))
            fts_batch.append((next_rid, *toks))
            next_rid += 1
            indexed += 1
        if len(fts_batch) >= 1000:
            conn.executemany("INSERT INTO fts_rowid_map (fts_rowid, knowledge_id) VALUES (?, ?)", map_batch)
            conn.executemany(
                "INSERT INTO knowledge_fts (rowid, title_tok, topic_tok, cond_tok, exc_tok, content_tok, source_tok, alias_tok, cue_tok) VALUES (?,?,?,?,?,?,?,?,?)",
                fts_batch,
            )
            map_batch.clear()
            fts_batch.clear()
    if fts_batch:
        conn.executemany("INSERT INTO fts_rowid_map (fts_rowid, knowledge_id) VALUES (?, ?)", map_batch)
        conn.executemany(
            "INSERT INTO knowledge_fts (rowid, title_tok, topic_tok, cond_tok, exc_tok, content_tok, source_tok, alias_tok, cue_tok) VALUES (?,?,?,?,?,?,?,?,?)",
            fts_batch,
        )

    if graph_id:
        conn.execute(
            "DELETE FROM fts_dirty WHERE knowledge_id IN (SELECT knowledge_id FROM knowledge_items WHERE graph_id = ?)",
            (graph_id,),
        )
    else:
        conn.execute("DELETE FROM fts_dirty")
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('fts_built', '1')")
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('fts_index_version', ?)", (FTS_INDEX_VERSION,))
    if commit and not caller_in_tx:
        conn.commit()
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "fts5_available": True,
        "indexed_count": indexed,
        "skipped_hidden": skipped,
        "index_version": FTS_INDEX_VERSION,
        "elapsed_ms": elapsed_ms,
    }


def ensure_fts_synced(conn: sqlite3.Connection) -> bool:
    """Ensure `knowledge_fts` reflects committed `knowledge_items` with near-zero steady-state cost.

    Safety guarantees:
    - Read-only fast path: when `fts_built == '1'`, `fts_index_version` matches, all required
      tables/triggers exist, and `fts_dirty` is empty, executes zero writes.
    - Transaction hygiene: never commits or rolls back a caller's outer transaction (uses
      `SAVEPOINT` when `conn.in_transaction` is already True); cleans up its own implicit
      snapshot/transaction on failure when `caller_in_tx` was False (e.g. `mode=ro` dirty DBs).
    - On ANY read-only error, missing/corrupt table, or rebuild failure, returns False so recall
      safely degrades to the authoritative `knowledge_items` scan path (never silent 0 hits!).
    """
    if not is_fts5_available(conn):
        return False
    caller_in_tx = conn.in_transaction
    sp_started = False
    try:
        # Pure read-only health check first (no full-table scan, zero writes on steady state).
        has_fts = _table_exists(conn, "knowledge_fts")
        has_dirty = _table_exists(conn, "fts_dirty")
        has_map = _table_exists(conn, "fts_rowid_map")
        missing_trigs = _missing_sync_triggers(conn)
        needs_schema = (not has_fts) or (not has_dirty) or (not has_map) or bool(missing_trigs)
        if not needs_schema:
            built_row = conn.execute("SELECT value FROM meta WHERE key = 'fts_built'").fetchone()
            ver_row = conn.execute("SELECT value FROM meta WHERE key = 'fts_index_version'").fetchone()
            needs_rebuild = (
                built_row is None
                or str(built_row[0]) != "1"
                or ver_row is None
                or str(ver_row[0]) != FTS_INDEX_VERSION
            )
            if not needs_rebuild:
                dirty_rows = conn.execute("SELECT knowledge_id FROM fts_dirty LIMIT 501").fetchall()
                if not dirty_rows:
                    return True
            else:
                dirty_rows = []
        else:
            needs_rebuild = True
            dirty_rows = []

        # Write phase: isolate inside SAVEPOINT if caller already has an open transaction.
        if caller_in_tx:
            conn.execute("SAVEPOINT lindy_fts_sync")
            sp_started = True
        if needs_schema:
            if not ensure_fts_schema(conn):
                if sp_started:
                    conn.execute("RELEASE SAVEPOINT lindy_fts_sync")
                elif conn.in_transaction:
                    conn.rollback()
                return False
            rebuild_fts_index(conn, commit=False)
        elif needs_rebuild:
            rebuild_fts_index(conn, commit=False)
        elif len(dirty_rows) > 500:
            rebuild_fts_index(conn, commit=False)
        else:
            # Stable `fts_rowid_map` handles single-row physical deletes in O(log N) with zero full rebuild!
            for (kid,) in dirty_rows:
                sync_fts_for_id(conn, str(kid), commit=False, _reraise=True)

        if sp_started:
            conn.execute("RELEASE SAVEPOINT lindy_fts_sync")
        elif conn.in_transaction:
            conn.commit()
        return True
    except (sqlite3.OperationalError, sqlite3.DatabaseError):
        if sp_started:
            try:
                conn.execute("ROLLBACK TO SAVEPOINT lindy_fts_sync")
                conn.execute("RELEASE SAVEPOINT lindy_fts_sync")
            except sqlite3.Error:
                pass
        elif not caller_in_tx and conn.in_transaction:
            try:
                conn.rollback()
            except sqlite3.Error:
                pass
        return False


def count_fts_rows_readonly(conn: sqlite3.Connection) -> int | None:
    if not _table_exists(conn, "knowledge_fts"):
        return None
    try:
        return int(conn.execute("SELECT COUNT(*) FROM knowledge_fts").fetchone()[0])
    except sqlite3.OperationalError:
        return None


def fts_search_rows(
    conn: sqlite3.Connection,
    graph_id: str,
    statuses: list[str],
    match_expr: str,
    *,
    topic: str | None = None,
    exclude_kids: set[str] | None = None,
    max_raw: int | None = None,
) -> list[tuple]:
    """Query `knowledge_fts` joined against authoritative `knowledge_items`, ranked by BM25.

    Returns rows matching the standard `knowledge_items` recall column tuple (16 cols).
    """
    st_ph = ",".join("?" for _ in statuses)
    w_sql = ", ".join(str(w) for w in BM25_WEIGHTS)
    sql = f"""
        SELECT k.knowledge_id, k.topic, k.title, k.content, k.kind, k.status,
               k.conditions_json, k.exceptions_json,
               k.created_at, k.created_by, k.updated_by, k.updated_at,
               k.revision, k.supersedes_id, k.evidence_scope, k.unverified_notes_json
        FROM knowledge_fts f
        JOIN fts_rowid_map m ON m.fts_rowid = f.rowid
        JOIN knowledge_items k ON k.knowledge_id = m.knowledge_id
        WHERE f.knowledge_fts MATCH ? AND k.graph_id = ? AND k.status IN ({st_ph})
    """
    params: list[object] = [match_expr, graph_id, *statuses]
    if topic:
        sql += " AND k.topic = ?"
        params.append(topic)
    sql += f" ORDER BY bm25(knowledge_fts, {w_sql})"
    if max_raw is not None:
        sql += " LIMIT ?"
        params.append(int(max_raw))
    rows = conn.execute(sql, params).fetchall()
    if exclude_kids:
        rows = [r for r in rows if str(r[0]) not in exclude_kids]
    return rows


def iter_fts_search_chunks(
    conn: sqlite3.Connection,
    graph_id: str,
    statuses: list[str],
    match_expr: str,
    *,
    topic: str | None = None,
    chunk_size: int = 250,
):
    """Stream BM25-ranked candidate rows from `knowledge_fts` in chunks (zero Top-200 auth cutoff)."""
    st_ph = ",".join("?" for _ in statuses)
    w_sql = ", ".join(str(w) for w in BM25_WEIGHTS)
    sql = f"""
        SELECT k.knowledge_id, k.topic, k.title, k.content, k.kind, k.status,
               k.conditions_json, k.exceptions_json,
               k.created_at, k.created_by, k.updated_by, k.updated_at,
               k.revision, k.supersedes_id, k.evidence_scope, k.unverified_notes_json
        FROM knowledge_fts f
        JOIN fts_rowid_map m ON m.fts_rowid = f.rowid
        JOIN knowledge_items k ON k.knowledge_id = m.knowledge_id
        WHERE f.knowledge_fts MATCH ? AND k.graph_id = ? AND k.status IN ({st_ph})
    """
    params: list[object] = [match_expr, graph_id, *statuses]
    if topic:
        sql += " AND k.topic = ?"
        params.append(topic)
    sql += f" ORDER BY bm25(knowledge_fts, {w_sql})"
    cur = conn.execute(sql, params)
    while True:
        chunk = cur.fetchmany(chunk_size)
        if not chunk:
            break
        yield chunk
