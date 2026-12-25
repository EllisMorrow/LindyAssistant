"""P1-A regression tests: SQLite FTS5, BM25 field weighting, CJK bigrams,
English/mixed/symbol/operator safety, aliases, negation preservation, zero-leak sync,
raw-SQL drift tracking, local rebuild, and safe degradation without FTS5 (v0.3.23)."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = REPO_ROOT / "LindyAssistant" / "run_lindy.py"
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant import search_index  # noqa: E402
from lindy_assistant.knowledge import (  # noqa: E402
    KnowledgeItem,
    ingest_l2_item,
    recall_active_knowledge_with_budget,
    recall_knowledge_compact_with_budget,
    record_manual_correction,
    retract_knowledge_item,
    sync_rules_revocation,
)
from lindy_assistant.scope import ScopeRules  # noqa: E402
from lindy_assistant.store import open_store  # noqa: E402


def _add_item(
    conn,
    gid: str,
    page: str,
    topic: str,
    title: str,
    content: str,
    *,
    kind: str = "candidate",
    status: str = "candidate",
    conds: list[str] | None = None,
    excs: list[str] | None = None,
    layer: str = "judgment",
    kid: str | None = None,
) -> str:
    k = kid or str(uuid.uuid4())
    conn.execute(
        "INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            k, gid, topic, title, content, kind, status,
            json.dumps(conds or [], ensure_ascii=False),
            json.dumps(excs or [], ensure_ascii=False),
            "2026-12-24", "a", "a", "2026-12-24", 1, "", "full",
            json.dumps([f"layer:{layer}"], ensure_ascii=False),
        ),
    )
    conn.execute(
        "INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)",
        (k, gid, page, "", f"fp_{page}", "primary"),
    )
    return k


def run_tests() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy-p1a-") as td:
        r = Path(td)
        db = r / "state.db"
        kdir = r / "knowledge"
        kdir.mkdir()
        conn = open_store(db)
        gid = "p1ag01"
        pages = ["园艺总纲", "编程笔记", "交易日志", "排查手册", "排除页"]
        for p in pages:
            sc = "exclude" if p == "排除页" else "core"
            conn.execute(
                "INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (gid, p, sc, 1, 10, f"fp_{p}", f"pfp_{p}", "fresh", "complete", None, None),
            )
        rules = ScopeRules.from_dict({"core_pages": pages[:-1], "exclude_pages": ["排除页"]})

        # 1. Diverse quality corpus
        id_cjk = _add_item(conn, gid, "交易日志", "技术", "价格行为基础", "关注段级回撤比与虚破确认法")
        id_cjk_partial = _add_item(conn, gid, "交易日志", "技术", "拆分观察", "价格和行为分开看容易漏掉上下文")
        id_eng = _add_item(conn, gid, "编程笔记", "工程", "Python Concurrency", "Use asyncio with clear timeouts and bounded queues")
        id_mix = _add_item(conn, gid, "编程笔记", "前端", "CSS布局观察", "2026复盘发现UI设计需要结合可用性")
        id_cpp = _add_item(conn, gid, "编程笔记", "语言", "C++ 内存模型", "注意 >=50% 场景下的缓存一致性与 v0.3.21 规范")
        id_cs = _add_item(conn, gid, "编程笔记", "语言", "C# 异步模式", "50% 场景使用 .NET 的 async/await 和 S&P500 示例")
        id_ops = _add_item(conn, gid, "编程笔记", "检索", "布尔关键词", "字面量测试 AND OR NOT NEAR 与 P/E 和 R:R 比例")
        id_neg1 = _add_item(conn, gid, "交易日志", "风控", "不可盲目止损", "假突破时不要立刻止损，应先等待收线确认")
        id_neg2 = _add_item(conn, gid, "交易日志", "风控", "必须严格止损", "破位放量时必须止损离场")
        id_title_hit = _add_item(conn, gid, "园艺总纲", "养护", "排水设计核心", "容器底部要留足够透气孔")
        id_content_hit = _add_item(conn, gid, "园艺总纲", "养护", "日常浇水频率", "如果排水顺畅则可以每周浇水两次")
        id_cond_hit = _add_item(conn, gid, "园艺总纲", "养护", "雨季养护", "减少喷水频率", conds=["持续阴雨且积水风险高"])
        id_exc_hit = _add_item(conn, gid, "园艺总纲", "养护", "通用施肥规则", "生长期薄肥勤施", excs=["根系腐烂病害时禁止施肥"])
        id_src_hit = _add_item(conn, gid, "排查手册", "故障", "常规诊断", "先检查最近变更再复现")
        id_dom_a = _add_item(conn, gid, "交易日志", "交易-风控", "止损边界", "控制单笔风险敞口不超过阈值")
        id_dom_b = _add_item(conn, gid, "编程笔记", "工程-稳定性", "熔断边界", "控制重试次数与风险扩散")
        id_alias = _add_item(conn, gid, "园艺总纲", "土壤", "透气基质配方", "混合颗粒土防止根部闷湿烂根")
        conn.commit()

        # Check FTS5 auto-build triggered cleanly on first recall (raw SQL inserts above!)
        p_cjk, b_cjk = recall_knowledge_compact_with_budget(conn, gid, query="价格行为", candidates_only=True, effective_rules=rules)
        checks["cjk_phrase_and_partial_bigram"] = (
            b_cjk.get("returned_count", 0) >= 1
            and any(c["t"] == "价格行为基础" for c in p_cjk["candidates"])
        )
        # Coined term
        p_coined, _ = recall_knowledge_compact_with_budget(conn, gid, query="虚破确认法", candidates_only=True, effective_rules=rules)
        checks["coined_term_matched"] = (
            len(p_coined["candidates"]) == 1 and p_coined["candidates"][0]["t"] == "价格行为基础"
        )
        # Loose bigram fallback when exact 4-char phrase has 0 hits (query "价格行为" vs partial)
        conn.execute("UPDATE knowledge_items SET title='仅拆分观察', content='价格和行为分开看' WHERE knowledge_id=?", (id_cjk_partial,))
        p_part, _ = recall_knowledge_compact_with_budget(conn, gid, query="段级回撤", candidates_only=True, effective_rules=rules)
        checks["cjk_partial_recall"] = any(c["t"] == "价格行为基础" for c in p_part["candidates"])

        # English case-insensitive & word boundary
        p_eng, _ = recall_knowledge_compact_with_budget(conn, gid, query="PYTHON asyncio", candidates_only=True, effective_rules=rules)
        checks["english_case_insensitive"] = (
            len(p_eng["candidates"]) == 1 and p_eng["candidates"][0]["t"] == "Python Concurrency"
        )

        # Mixed CJK + ASCII + numbers
        p_mix, _ = recall_knowledge_compact_with_budget(conn, gid, query="CSS布局 UI设计", candidates_only=True, effective_rules=rules)
        checks["mixed_cjk_ascii"] = (
            any(c["t"] == "CSS布局观察" for c in p_mix["candidates"])
        )

        # Special symbol exact discrimination: C++ vs C#, >=50% vs 50%, v0.3.21, P/E, R:R, FTS5 keywords
        p_cpp, _ = recall_knowledge_compact_with_budget(conn, gid, query="C++", candidates_only=True, effective_rules=rules)
        p_cs, _ = recall_knowledge_compact_with_budget(conn, gid, query="C#", candidates_only=True, effective_rules=rules)
        p_ge50, _ = recall_knowledge_compact_with_budget(conn, gid, query=">=50%", candidates_only=True, effective_rules=rules)
        p_ver, _ = recall_knowledge_compact_with_budget(conn, gid, query="v0.3.21", candidates_only=True, effective_rules=rules)
        p_pe, _ = recall_knowledge_compact_with_budget(conn, gid, query="P/E", candidates_only=True, effective_rules=rules)
        p_rr, _ = recall_knowledge_compact_with_budget(conn, gid, query="R:R", candidates_only=True, effective_rules=rules)
        p_ops, _ = recall_knowledge_compact_with_budget(conn, gid, query="NOT NEAR", candidates_only=True, effective_rules=rules)
        checks["symbol_and_operator_safety"] = (
            [c["t"] for c in p_cpp["candidates"]] == ["C++ 内存模型"]
            and [c["t"] for c in p_cs["candidates"]] == ["C# 异步模式"]
            and [c["t"] for c in p_ge50["candidates"]] == ["C++ 内存模型"]
            and [c["t"] for c in p_ver["candidates"]] == ["C++ 内存模型"]
            and [c["t"] for c in p_pe["candidates"]] == ["布尔关键词"]
            and [c["t"] for c in p_rr["candidates"]] == ["布尔关键词"]
            and [c["t"] for c in p_ops["candidates"]] == ["布尔关键词"]
        )

        # Negation & opposite directions preserved verbatim
        p_neg, _ = recall_knowledge_compact_with_budget(conn, gid, query="不要立刻止损", candidates_only=True, effective_rules=rules)
        checks["negation_preserved"] = (
            any(c["t"] == "不可盲目止损" and "不要立刻止损" in c["c"] for c in p_neg["candidates"])
        )

        # Title ranks above content; condition / exception / source_page all match
        p_rank, _ = recall_knowledge_compact_with_budget(conn, gid, query="排水", candidates_only=True, effective_rules=rules)
        p_cond, _ = recall_knowledge_compact_with_budget(conn, gid, query="积水风险", candidates_only=True, effective_rules=rules)
        p_exc, _ = recall_knowledge_compact_with_budget(conn, gid, query="根系腐烂", candidates_only=True, effective_rules=rules)
        p_src, _ = recall_knowledge_compact_with_budget(conn, gid, query="排查手册", candidates_only=True, effective_rules=rules)
        checks["bm25_title_over_content_and_all_fields"] = (
            len(p_rank["candidates"]) >= 2
            and p_rank["candidates"][0]["t"] == "排水设计核心"
            and any(c["t"] == "雨季养护" for c in p_cond["candidates"])
            and any(c["t"] == "通用施肥规则" for c in p_exc["candidates"])
            and any(c["t"] == "常规诊断" for c in p_src["candidates"])
        )

        # query_aliases
        p_al, _ = recall_knowledge_compact_with_budget(
            conn, gid, query="防涝", candidates_only=True, effective_rules=rules,
            aliases={"防涝": ["排水", "透气基质"]},
        )
        checks["query_aliases_work"] = (
            any(c["t"] == "透气基质配方" for c in p_al["candidates"])
            and any(c["t"] == "排水设计核心" for c in p_al["candidates"])
        )

        # No-result query
        p_none, b_none = recall_knowledge_compact_with_budget(conn, gid, query="完全不存在的术语XYZ888", candidates_only=True, effective_rules=rules)
        checks["no_result_clean"] = (
            len(p_none["candidates"]) == 0 and b_none["omission_reason"] == "no_match"
        )

        # Cross-domain topic scoping
        p_dom, _ = recall_knowledge_compact_with_budget(conn, gid, topic="交易-风控", query="风险", candidates_only=True, effective_rules=rules)
        checks["cross_domain_topic_scoped"] = (
            len(p_dom["candidates"]) == 1 and p_dom["candidates"][0]["t"] == "止损边界"
        )

        # 2. Withdrawn & isolated NEVER sit inside knowledge_fts and NEVER resurrect on rule relax
        rid_w = conn.execute("SELECT rowid FROM knowledge_items WHERE knowledge_id=?", (id_alias,)).fetchone()[0]
        ok_rt, _ = retract_knowledge_item(conn, kdir, gid, id_alias, 1, reason="过时", effective_rules=rules)
        in_fts_after_retract = conn.execute("SELECT 1 FROM knowledge_fts WHERE rowid=?", (rid_w,)).fetchone()
        p_after_rt, _ = recall_knowledge_compact_with_budget(conn, gid, query="透气基质配方", candidates_only=True, effective_rules=rules)
        # Isolate via sync_rules_revocation
        rev_rules = ScopeRules.from_dict({"core_pages": ["园艺总纲", "编程笔记", "交易日志"], "exclude_pages": ["排除页", "排查手册"]})
        rid_iso = conn.execute("SELECT rowid FROM knowledge_items WHERE knowledge_id=?", (id_src_hit,)).fetchone()[0]
        sync_rules_revocation(conn, kdir, gid, rev_rules)
        in_fts_after_iso = conn.execute("SELECT 1 FROM knowledge_fts WHERE rowid=?", (rid_iso,)).fetchone()
        # Relax rules back: neither withdrawn nor isolated may resurrect!
        p_after_relax, _ = recall_knowledge_compact_with_budget(conn, gid, query="常规诊断", candidates_only=True, effective_rules=rules)
        p_after_relax2, _ = recall_knowledge_compact_with_budget(conn, gid, query="透气基质配方", candidates_only=True, effective_rules=rules)
        checks["withdrawn_and_isolated_purged_from_fts"] = (
            ok_rt
            and in_fts_after_retract is None
            and len(p_after_rt["candidates"]) == 0
            and in_fts_after_iso is None
            and len(p_after_relax["candidates"]) == 0
            and len(p_after_relax2["candidates"]) == 0
        )

        # 3. Raw SQL UPDATE / INSERT / DELETE trigger drift sync
        id_raw = _add_item(conn, gid, "编程笔记", "同步", "原始插入", "旧文本OLDRAW")
        conn.commit()
        p_raw1, _ = recall_knowledge_compact_with_budget(conn, gid, query="OLDRAW", candidates_only=True, effective_rules=rules)
        conn.execute("UPDATE knowledge_items SET content='新文本NEWRAW' WHERE knowledge_id=?", (id_raw,))
        conn.commit()
        p_raw2, _ = recall_knowledge_compact_with_budget(conn, gid, query="NEWRAW", candidates_only=True, effective_rules=rules)
        p_raw_old, _ = recall_knowledge_compact_with_budget(conn, gid, query="OLDRAW", candidates_only=True, effective_rules=rules)
        conn.execute("DELETE FROM knowledge_items WHERE knowledge_id=?", (id_raw,))
        conn.commit()
        p_raw_del, _ = recall_knowledge_compact_with_budget(conn, gid, query="NEWRAW", candidates_only=True, effective_rules=rules)
        checks["raw_sql_triggers_auto_sync"] = (
            len(p_raw1["candidates"]) == 1
            and len(p_raw2["candidates"]) == 1
            and len(p_raw_old["candidates"]) == 0
            and len(p_raw_del["candidates"]) == 0
        )

        # 4. Zero Top-200 cutoff via FTS5 + manual_correction pre-pass under 300-hit broad query
        gid2 = "p1acut02"
        conn.execute("INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)", (gid2, "OkP", "core", 1, 10, "fp1", "pfp1", "fresh", "complete", None, None))
        conn.execute("INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)", (gid2, "ExP", "exclude", 1, 10, "fp2", "pfp2", "fresh", "complete", None, None))
        rules2 = ScopeRules.from_dict({"core_pages": ["OkP"], "exclude_pages": ["ExP"]})
        for i in range(300):
            _add_item(conn, gid2, "ExP", "T", f"排除{i}", "共同针NEEDLE2")
        id_ok_tail = _add_item(conn, gid2, "OkP", "T", "合法301", "共同针NEEDLE2")
        # Also 300 valid noise items + 1 active manual_correction containing BROADX
        for i in range(300):
            _add_item(conn, gid2, "OkP", "T", f"普通{i}", "宽泛词BROADX")
        id_mc = _add_item(conn, gid2, "OkP", "T", "关键纠正", "宽泛词BROADX", kind="manual_correction", status="active")
        conn.commit()
        p_300, _ = recall_knowledge_compact_with_budget(conn, gid2, query="NEEDLE2", candidates_only=True, effective_rules=rules2)
        p_mc, _ = recall_knowledge_compact_with_budget(conn, gid2, query="BROADX", include_candidates=True, limit=10, effective_rules=rules2)
        checks["fts_no_top200_auth_cutoff_and_mc_preserved"] = (
            len(p_300["candidates"]) == 1
            and p_300["candidates"][0]["t"] == "合法301"
            and any(it["t"] == "关键纠正" for it in (p_mc.get("items") or []))
        )

        # 5. Pure local rebuild simulates old v9 backup without FTS5 rows
        conn.execute("DELETE FROM knowledge_fts")
        conn.execute("DELETE FROM meta WHERE key='fts_built'")
        conn.commit()
        rb_info = search_index.rebuild_fts_index(conn, commit=True)
        p_rb, _ = recall_knowledge_compact_with_budget(conn, gid, query="价格行为", candidates_only=True, effective_rules=rules)
        checks["local_rebuild_restores_index"] = (
            rb_info["fts5_available"] is True
            and rb_info["indexed_count"] > 0
            and rb_info["skipped_hidden"] >= 2
            and any(c["t"] == "价格行为基础" for c in p_rb["candidates"])
        )

        # 6. Safe degradation when FTS5 unavailable (exact same results via fallback scan)
        orig_cache = search_index._FTS5_AVAILABLE_CACHE.get("global")
        try:
            search_index._FTS5_AVAILABLE_CACHE["global"] = False
            p_fb, _ = recall_knowledge_compact_with_budget(conn, gid, query="价格行为", candidates_only=True, effective_rules=rules)
            p_fb_cpp, _ = recall_knowledge_compact_with_budget(conn, gid, query="C++", candidates_only=True, effective_rules=rules)
            checks["safe_degradation_without_fts5"] = (
                any(c["t"] == "价格行为基础" for c in p_fb["candidates"])
                and [c["t"] for c in p_fb_cpp["candidates"]] == ["C++ 内存模型"]
            )
        finally:
            if orig_cache is None:
                search_index._FTS5_AVAILABLE_CACHE.pop("global", None)
            else:
                search_index._FTS5_AVAILABLE_CACHE["global"] = orig_cache

        # 7. v0.3.24 regression: 300 candidates MUST NOT starve active formal items
        conn.close()
        gid3 = "p1afrm03"
        conn = open_store(db)
        conn.execute("INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)", (gid3, "Farm", "core", 1, 10, "fp_Farm", "pfp_Farm", "fresh", "complete", None, None))
        rules3 = ScopeRules.from_dict({"core_pages": ["Farm"]})
        for i in range(300):
            _add_item(conn, gid3, "Farm", "A", f"春季灌溉{i}", "春季灌溉")
        id_f_exp = _add_item(conn, gid3, "Farm", "A", "正式经验", "春季灌溉", kind="experience", status="active")
        id_f_pri = _add_item(conn, gid3, "Farm", "A", "正式原则", "春季灌溉", kind="user_principle", status="active")
        id_f_mc = _add_item(conn, gid3, "Farm", "A", "人工纠偏", "春季灌溉", kind="manual_correction", status="active")
        conn.commit()
        pf_def, bf_def = recall_knowledge_compact_with_budget(conn, gid3, query="春季灌溉", effective_rules=rules3)
        pf_20, bf_20 = recall_knowledge_compact_with_budget(conn, gid3, query="春季灌溉", include_candidates=True, limit=20, effective_rules=rules3)
        pf_50, _ = recall_knowledge_compact_with_budget(conn, gid3, query="春季灌溉", include_candidates=True, limit=50, effective_rules=rules3)
        ff_20, _ = recall_active_knowledge_with_budget(conn, gid3, query="春季灌溉", include_candidates=True, limit=20, max_chars=8000, effective_rules=rules3)
        pf_br, _ = recall_knowledge_compact_with_budget(conn, gid3, query=None, include_candidates=True, limit=10, effective_rules=rules3)
        pf_ex, _ = recall_knowledge_compact_with_budget(conn, gid3, query="春季灌溉", include_candidates=True, limit=20, exclude_ids=[id_f_mc], effective_rules=rules3)
        checks["candidates_never_starve_formal_items"] = (
            len(pf_def["items"]) == 3
            and len(pf_20["items"]) == 3
            and len(pf_20["candidates"]) == 17
            and bf_20.get("candidate_pool_capped") is True
            and len(pf_50["items"]) == 3
            and len(pf_50["candidates"]) == 47
            and sum(1 for it in ff_20 if it["status"] == "active") == 3
            and len(pf_br["items"]) == 3
            and len(pf_ex["items"]) == 2
            and all(it["t"] != "人工纠偏" for it in pf_ex["items"])
        )

        # 8. v0.3.24 regression: DROP TABLE knowledge_fts + version drift auto-rebuilds (no silent 0 hits)
        conn.execute("DROP TABLE knowledge_fts")
        conn.commit()
        conn.close()
        conn = open_store(db)
        p_after_drop, _ = recall_knowledge_compact_with_budget(conn, gid3, query="春季灌溉", effective_rules=rules3)
        # Simulate outdated index version -> auto-rebuild
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('fts_index_version', '0')")
        conn.commit()
        p_after_ver, _ = recall_knowledge_compact_with_budget(conn, gid3, query="春季灌溉", effective_rules=rules3)
        # Simulate interrupted rebuild (fts_built='0') -> auto-retries & recovers
        conn.execute("DELETE FROM knowledge_fts")
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('fts_built', '0')")
        conn.commit()
        p_after_int, _ = recall_knowledge_compact_with_budget(conn, gid3, query="春季灌溉", effective_rules=rules3)
        checks["fts_drop_version_drift_and_interrupt_recover"] = (
            len(p_after_drop["items"]) == 3
            and len(p_after_ver["items"]) == 3
            and len(p_after_int["items"]) == 3
        )

        # 9. v0.3.24 regression: tx safety (non-empty fts_dirty) + knowledge_sources trigger + read-only DB
        conn.execute("INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)", (gid3, "SrcNew", "core", 1, 10, "fp_SrcNew", "pfp_SrcNew", "fresh", "complete", None, None))
        conn.commit()
        id_src_tx = _add_item(conn, gid3, "Farm", "S", "来源变更", "唯一源测试")
        conn.commit()
        rules3_src = ScopeRules.from_dict({"core_pages": ["Farm", "SrcNew"]})
        conn.execute("UPDATE knowledge_sources SET source_page='SrcNew' WHERE knowledge_id=?", (id_src_tx,))
        conn.commit()
        p_src_upd, _ = recall_knowledge_compact_with_budget(conn, gid3, query="SrcNew", candidates_only=True, effective_rules=rules3_src)
        # Caller open transaction with NON-EMPTY fts_dirty must NOT be committed by ensure_fts_synced!
        conn.execute("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (str(uuid.uuid4()), gid3, "TX", "未提交事务", "回滚验证TX9", "candidate", "candidate", "[]", "[]", "2026-12-24", "a", "a", "2026-12-24", 1, "", "full", '["layer:judgment"]'))
        assert conn.in_transaction
        search_index.ensure_fts_synced(conn)
        still_open = conn.in_transaction
        conn.rollback()
        tx_gone = conn.execute("SELECT COUNT(*) FROM knowledge_items WHERE content='回滚验证TX9'").fetchone()[0] == 0
        # Read-only DB: clean FTS works AND dirty DB safely degrades to Path 4 scan (returns fresh row!)
        _add_item(conn, gid3, "Farm", "RO", "只读脏记录", "只读回退词RO77")
        conn.commit()
        conn.close()
        import sqlite3 as _sq
        ro = _sq.connect(f"file:{db.resolve().as_posix()}?mode=ro", uri=True)
        try:
            p_ro_dirty, _ = recall_knowledge_compact_with_budget(ro, gid3, query="只读回退词RO77", candidates_only=True, effective_rules=rules3)
        finally:
            ro.close()
        # Re-open writable to sync, then test clean read-only FTS query
        conn = open_store(db)
        recall_knowledge_compact_with_budget(conn, gid3, query="只读回退词RO77", candidates_only=True, effective_rules=rules3)
        conn.close()
        ro2 = _sq.connect(f"file:{db.resolve().as_posix()}?mode=ro", uri=True)
        try:
            p_ro_clean, _ = recall_knowledge_compact_with_budget(ro2, gid3, query="只读回退词RO77", candidates_only=True, effective_rules=rules3)
        finally:
            ro2.close()
        checks["tx_safety_source_trigger_and_readonly_fallback"] = (
            len(p_src_upd["candidates"]) == 1
            and still_open
            and tx_gone
            and len(p_ro_dirty["candidates"]) == 1
            and len(p_ro_clean["candidates"]) == 1
        )

        # 10. v0.3.24 regression: short-ID full disambiguation across topics & excluded peer & hard max_chars
        conn = open_store(db)
        gid4 = "p1asid04"
        conn.execute("INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)", (gid4, "Ok", "core", 1, 10, "fp1", "pfp1", "fresh", "complete", None, None))
        conn.execute("INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)", (gid4, "No", "exclude", 1, 10, "fp2", "pfp2", "fresh", "complete", None, None))
        rules4 = ScopeRules.from_dict({"core_pages": ["Ok"], "exclude_pages": ["No"]})
        # Two allowed items sharing 12-char prefix in DIFFERENT topics, plus 1 excluded peer sharing 12 chars
        sid_a = "aaaa1111-2222-4000-8000-000000000001"
        sid_b = "aaaa1111-2222-4000-8000-000000000002"
        sid_ex = "aaaa1111-2222-4000-8000-000000000003"
        _add_item(conn, gid4, "Ok", "TopicA", "碰撞甲", "检索词碰撞", kid=sid_a)
        _add_item(conn, gid4, "Ok", "TopicB", "碰撞乙", "其他无关主题内容", kid=sid_b)
        _add_item(conn, gid4, "No", "TopicA", "排除丙", "检索词碰撞", kid=sid_ex)
        # Also 1 oversized item that pushes past max_chars before our colliding item
        conn.commit()
        p_sid, b_sid = recall_knowledge_compact_with_budget(conn, gid4, topic="TopicA", query="检索词碰撞", candidates_only=True, limit=1, max_chars=200, effective_rules=rules4)
        ret_short = p_sid["candidates"][0]["id"] if p_sid["candidates"] else ""
        p_req, _ = recall_knowledge_compact_with_budget(conn, gid4, target_ids=[ret_short], candidates_only=True, effective_rules=rules4)
        # Excluded peer must NOT trigger longer prefix when TopicB peer is dropped
        checks["short_id_disambiguated_cross_topic_and_safe"] = (
            len(ret_short) > 8
            and b_sid["returned_chars"] <= 200
            and len(p_req["candidates"]) == 1
            and p_req["candidates"][0]["t"] == "碰撞甲"
        )

        # 10b. v0.3.25 regression: DROP TABLE fts_dirty / dropped trigger + ro residual tx cleanup
        gid_e = "p1aedge"
        conn.execute("INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)", (gid_e, "EP", "core", 1, 10, "fp", "pfp", "fresh", "complete", None, None))
        kid_e = _add_item(conn, gid_e, "EP", "T", "边缘", "春季灌溉E", kind="experience", status="active")
        conn.commit()
        p_e0, _ = recall_knowledge_compact_with_budget(conn, gid_e, query="春季灌溉E", effective_rules=ScopeRules.from_dict({"core_pages": ["EP"]}))
        conn.execute("UPDATE knowledge_items SET content='冬日堆肥E' WHERE knowledge_id=?", (kid_e,))
        conn.commit()
        conn.execute("DROP TABLE fts_dirty")
        conn.commit()
        conn.close()
        conn = open_store(db)
        p_e1, _ = recall_knowledge_compact_with_budget(conn, gid_e, query="冬日堆肥E", effective_rules=ScopeRules.from_dict({"core_pages": ["EP"]}))
        # Drop sync trigger too -> must still auto-detect & rebuild
        conn.execute("DROP TRIGGER trg_ki_fts_au")
        conn.commit()
        conn.execute("UPDATE knowledge_items SET content='初春育苗E' WHERE knowledge_id=?", (kid_e,))
        conn.commit()
        p_e_trig, _ = recall_knowledge_compact_with_budget(conn, gid_e, query="初春育苗E", effective_rules=ScopeRules.from_dict({"core_pages": ["EP"]}))
        # Read-only connection MUST NOT retain a residual snapshot transaction after dirty fallback
        conn.execute("UPDATE knowledge_items SET content='盛夏修枝E' WHERE knowledge_id=?", (kid_e,))
        conn.commit()
        ro_e = _sq.connect(f"file:{db.resolve().as_posix()}?mode=ro", uri=True)
        try:
            p_ro_e1, _ = recall_knowledge_compact_with_budget(ro_e, gid_e, query="盛夏修枝E", effective_rules=ScopeRules.from_dict({"core_pages": ["EP"]}))
            ro_tx_after_1 = ro_e.in_transaction
            conn.execute("UPDATE knowledge_items SET content='秋季剪枝E' WHERE knowledge_id=?", (kid_e,))
            conn.commit()
            p_ro_e2, _ = recall_knowledge_compact_with_budget(ro_e, gid_e, query="秋季剪枝E", effective_rules=ScopeRules.from_dict({"core_pages": ["EP"]}))
            ro_tx_after_2 = ro_e.in_transaction
        finally:
            ro_e.close()
        checks["fts_dirty_drop_trigger_drop_and_ro_no_residual_tx"] = (
            len(p_e0["items"]) == 1
            and len(p_e1["items"]) == 1
            and len(p_e_trig["items"]) == 1
            and len(p_ro_e1["items"]) == 1
            and not ro_tx_after_1
            and len(p_ro_e2["items"]) == 1
            and not ro_tx_after_2
        )

        # 11. v0.3.24 quality suite: 7 high-value classic retrieval samples
        gid5 = "p1aql05"
        conn.execute("INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)", (gid5, "Q", "core", 1, 10, "fpq", "pfpq", "fresh", "complete", None, None))
        rules5 = ScopeRules.from_dict({"core_pages": ["Q"]})
        _add_item(conn, gid5, "Q", "技术", "SQLite索引优化", "使用覆盖索引减少回表")
        _add_item(conn, gid5, "Q", "风控", "不要追高", "放量加速远离均线时不要追高")
        _add_item(conn, gid5, "Q", "风控", "可以追高", "仅在关键平台刚突破且止损清晰时可以追高")
        _add_item(conn, gid5, "Q", "检索", "精确术语ABC", "用于对照精确命中与近似命中")
        _add_item(conn, gid5, "Q", "检索", "普通说明", "这里提到了ABC但只是近似参考")
        _add_item(conn, gid5, "Q", "养护", "浇水节奏核心", "根据土壤干湿决定频率")
        _add_item(conn, gid5, "Q", "养护", "季节管理", "夏季浇水节奏需要适当加快")
        conn.commit()
        q_mix, _ = recall_knowledge_compact_with_budget(conn, gid5, query="SQLite索引", candidates_only=True, effective_rules=rules5)
        q_neg, _ = recall_knowledge_compact_with_budget(conn, gid5, query="不要追高", candidates_only=True, effective_rules=rules5)
        q_exact, _ = recall_knowledge_compact_with_budget(conn, gid5, query="精确术语ABC", candidates_only=True, effective_rules=rules5)
        q_title, _ = recall_knowledge_compact_with_budget(conn, gid5, query="浇水节奏", candidates_only=True, effective_rules=rules5)
        q_zero, b_zero = recall_knowledge_compact_with_budget(conn, gid5, query="量子力学超导实验", candidates_only=True, effective_rules=rules5)
        q_long, _ = recall_knowledge_compact_with_budget(conn, gid5, query="我今天想了解SQLite索引优化应该怎么避免回表问题", candidates_only=True, effective_rules=rules5)
        checks["quality_samples_classic_ir"] = (
            any(c["t"] == "SQLite索引优化" for c in q_mix["candidates"])
            and q_neg["candidates"][0]["t"] == "不要追高"
            and q_exact["candidates"][0]["t"] == "精确术语ABC"
            and q_title["candidates"][0]["t"] == "浇水节奏核心"
            and len(q_zero["candidates"]) == 0
            and b_zero["omission_reason"] == "no_match"
            and any(c["t"] == "SQLite索引优化" for c in q_long["candidates"])
        )

        conn.close()

        # 12. CLI smoke: doctor reports fts5_available + fts_indexed_count read-only, index-rebuild succeeds
        gdir = r / "graph"
        (gdir / "pages").mkdir(parents=True)
        (gdir / "pages" / "P1.md").write_text("- 园艺测试\n", encoding="utf-8")
        droot = r / "data"
        droot.mkdir()
        (droot / "state.db").write_bytes(db.read_bytes())
        r_doc = subprocess.run([sys.executable, str(LAUNCHER), "doctor", "--data-root", str(droot), "--json"], capture_output=True, text=True, encoding="utf-8")
        doc_obj = json.loads(r_doc.stdout)
        r_rb = subprocess.run([sys.executable, str(LAUNCHER), "index-rebuild", "--data-root", str(droot), "--json"], capture_output=True, text=True, encoding="utf-8")
        rb_obj = json.loads(r_rb.stdout)
        checks["cli_doctor_and_index_rebuild"] = (
            r_doc.returncode == 0
            and doc_obj.get("fts5_available") is True
            and isinstance(doc_obj.get("fts_indexed_count"), int)
            and r_rb.returncode == 0
            and rb_obj.get("ok") is True
            and rb_obj.get("fts5_available") is True
        )

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    run_tests()
