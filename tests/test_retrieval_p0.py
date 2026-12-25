"""P0 regression tests: O(N log N) short IDs, indexed PK lookup, batch SQL,
no-Top-200-leak, rank-preserving budget-aware soft layer reservation,
topic+ID filtering, omission diagnostics, and JSON-escape pre-filter (v0.3.21)."""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import uuid
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.knowledge import (  # noqa: E402
    _compute_short_id_map,
    recall_active_knowledge_with_budget,
    recall_knowledge_compact_with_budget,
)
from lindy_assistant.scope import ScopeRules  # noqa: E402
from lindy_assistant.store import open_store  # noqa: E402


def _naive_short_id_map(ids: list[str], min_len: int = 8) -> dict[str, str]:
    u = sorted(set(ids))
    out: dict[str, str] = {}
    for k in u:
        plen = min_len
        while plen < len(k):
            if sum(1 for o in u if o.startswith(k[:plen])) == 1:
                break
            plen += 1
        out[k] = k[:plen]
    return out


def run_p0_tests() -> None:
    checks: dict[str, bool] = {}

    # 1. Exact equivalence of O(N log N) adjacent-LCP short IDs with forced collisions
    sample_ids = [
        "abcdef12-0000-4000-8000-000000000001",
        "abcdef12-0000-4000-8000-000000000002",
        "abcdef12-9999-4000-8000-000000000003",
        "abcdef13-0000-4000-8000-000000000004",
        "12345678-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        *[str(uuid.UUID(int=i * 7919 + 1, version=4)) for i in range(100)],
    ]
    checks["short_id_lcp_exact_equiv"] = (_compute_short_id_map(sample_ids, 8) == _naive_short_id_map(sample_ids, 8))

    with tempfile.TemporaryDirectory(prefix="lindy-p0-ret-") as td:
        r = Path(td)
        db = r / "state.db"
        conn = open_store(db)
        gid = "p0test01"

        # 2. Verify secondary indexes exist & eliminate full table scans in EXPLAIN QUERY PLAN
        q_plans = {
            "ki_graph_status": conn.execute("EXPLAIN QUERY PLAN SELECT knowledge_id FROM knowledge_items WHERE graph_id=? AND status IN (?,?)", (gid, "active", "candidate")).fetchall(),
            "ks_graph_page": conn.execute("EXPLAIN QUERY PLAN SELECT DISTINCT k.knowledge_id FROM knowledge_items k JOIN knowledge_sources s ON k.knowledge_id=s.knowledge_id WHERE s.graph_id=? AND s.source_page=?", (gid, "P1")).fetchall(),
            "ie_graph_page": conn.execute("EXPLAIN QUERY PLAN SELECT * FROM image_evidence WHERE graph_id=? AND source_page=?", (gid, "P1")).fetchall(),
        }
        checks["secondary_indexes_used"] = (
            any("idx_ki_graph_status_topic" in str(row) for row in q_plans["ki_graph_status"])
            and any("idx_ks_graph_page" in str(row) for row in q_plans["ks_graph_page"])
            and any("idx_ie_graph_page" in str(row) for row in q_plans["ie_graph_page"])
        )

        # 3. 250 invisible leading rows + 1 valid trailing row -> STILL found (no naive Top-200 cutoff!)
        conn.execute("INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)", (gid, "Allowed", "core", 1, 10, "fp", "pfp", "fresh", "complete", None, None))
        conn.execute("INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)", (gid, "Hidden", "exclude", 1, 10, "fph", "pfph", "fresh", "complete", None, None))
        rules = ScopeRules.from_dict({"core_pages": ["Allowed"], "exclude_pages": ["Hidden"]})
        for i in range(250):
            kid = f"000000{i:02x}-0000-4000-8000-000000000000" if i < 256 else str(uuid.uuid4())
            conn.execute("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (kid, gid, "T", f"隐藏{i}", "不可见目标词NEEDLE", "candidate", "withdrawn" if i % 2 == 0 else "candidate", "[]", "[]", "2026-12-24", "a", "a", "2026-12-24", 1, "", "full", '["layer:judgment"]'))
            conn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (kid, gid, "Hidden", "", "fph", "primary"))
        # Colliding 8-char prefix: one excluded (`deadbeef-...1`) and one allowed (`deadbeef-...2`)
        kid_excl = "deadbeef-0000-4000-8000-000000000001"
        kid_ok = "deadbeef-0000-4000-8000-000000000002"
        conn.execute("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (kid_excl, gid, "T", "排除前缀", "目标词NEEDLE", "candidate", "candidate", "[]", "[]", "2026-12-24", "a", "a", "2026-12-24", 1, "", "full", '["layer:judgment"]'))
        conn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (kid_excl, gid, "Hidden", "", "fph", "primary"))
        conn.execute("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (kid_ok, gid, "T", "合法251", "目标词NEEDLE", "candidate", "candidate", "[]", "[]", "2026-12-24", "a", "a", "2026-12-24", 1, "", "full", '["layer:judgment"]'))
        conn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (kid_ok, gid, "Allowed", "", "fp", "primary"))
        conn.commit()

        items_found, b_found = recall_active_knowledge_with_budget(conn, gid, query="NEEDLE", include_candidates=True, limit=20, max_chars=8000, effective_rules=rules)
        checks["no_top200_cutoff_past_invisible"] = (len(items_found) == 1 and items_found[0]["knowledge_id"] == kid_ok)

        # Short-ID lookup `deadbeef` must NOT leak `kid_excl` or report ambiguous_id!
        pay_id, b_id = recall_knowledge_compact_with_budget(conn, gid, target_ids=["deadbeef"], include_candidates=True, effective_rules=rules)
        checks["short_id_no_unauthorized_side_channel"] = (
            b_id.get("error") is None
            and len(pay_id.get("candidates") or []) == 1
            and (pay_id["candidates"][0]["id"] == "deadbeef")
        )

        # Full-UUID lookup uses O(1) indexed SQL queries even with a colliding excluded peer (<= 10 total)
        sql_cnt = [0]
        conn.set_trace_callback(lambda _s: sql_cnt.__setitem__(0, sql_cnt[0] + 1))
        pay_full, _ = recall_knowledge_compact_with_budget(conn, gid, target_ids=[kid_ok], include_candidates=True, effective_rules=rules)
        conn.set_trace_callback(None)
        checks["full_uuid_direct_indexed_low_sql"] = (
            len(pay_full.get("candidates") or []) == 1 and sql_cnt[0] <= 10
        )

        # 4. Soft layer reservation on 32-item fixture (4 map + 17 judgment + 11 case, limit=20)
        gid2 = "starve02"
        conn.execute("INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)", (gid2, "P1", "core", 1, 10, "fp1", "pfp1", "fresh", "complete", None, None))
        for i in range(4):
            kid = str(uuid.uuid4())
            conn.execute("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (kid, gid2, "主题-map", f"地图{i}", "体系框架", "candidate", "candidate", "[]", "[]", "2026-12-24", "a", "a", "2026-12-24", 1, "", "full", '["layer:map"]'))
            conn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (kid, gid2, "P1", "", "fp1", "primary"))
        for i in range(17):
            kid = str(uuid.uuid4())
            conn.execute("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (kid, gid2, "主题-judgment", f"判断{i}", "核心规则", "candidate", "candidate", '["前提"]', '["例外"]', "2026-12-24", "a", "a", "2026-12-24", 1, "", "full", '["layer:judgment"]'))
            conn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (kid, gid2, "P1", "", "fp1", "primary"))
        for i in range(11):
            kid = str(uuid.uuid4())
            conn.execute("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (kid, gid2, "主题-case", f"案例{i}", "关键反例", "candidate", "candidate", '["场景"]', '["反例"]', "2026-12-24", "a", "a", "2026-12-24", 1, "", "full", '["layer:case"]'))
            conn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (kid, gid2, "P1", "", "fp1", "primary"))
        conn.commit()

        p_res, b_res = recall_knowledge_compact_with_budget(conn, gid2, candidates_only=True, limit=20, max_chars=8000)
        by_lyr = {"map": 0, "judgment": 0, "case": 0}
        for c in (p_res.get("candidates") or []):
            by_lyr[c.get("l", "")] = by_lyr.get(c.get("l", ""), 0) + 1
        checks["soft_reservation_prevents_case_starvation"] = (
            b_res["returned_count"] == 20
            and by_lyr["case"] >= 4
            and by_lyr["map"] >= 1
            and by_lyr["judgment"] >= 1
            and b_res.get("omitted_by_layer", {}).get("case", 0) > 0
            and b_res.get("omitted_critical", 0) > 0
            and b_res.get("suggest_expand") is True
        )

        # Explicit --layer judgment MUST NOT inject cases
        p_jonly, _ = recall_knowledge_compact_with_budget(conn, gid2, candidates_only=True, layers=["judgment"], limit=20, max_chars=8000)
        checks["explicit_layer_honored"] = (
            all(c.get("l") == "judgment" for c in (p_jonly.get("candidates") or []))
        )

        # 4b. v0.3.21 regression: rank-preserving, budget-aware soft reservation
        gid3 = "rank03"
        conn.execute("INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)", (gid3, "P1", "core", 1, 10, "fp1", "pfp1", "fresh", "complete", None, None))
        top_case_id = ""
        for i in range(4):
            kid = str(uuid.uuid4())
            conn.execute("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (kid, gid3, "主题-map", f"地图{i}", "共用词 " * 6, "candidate", "candidate", "[]", "[]", "2026-12-24", "a", "a", "2026-12-24", 1, "", "full", '["layer:map"]'))
            conn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (kid, gid3, "P1", "", "fp1", "primary"))
        for i in range(17):
            kid = str(uuid.uuid4())
            conn.execute("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (kid, gid3, "主题-judgment", f"判断{i}", "共用词 " * 6, "candidate", "candidate", "[]", '["例外"]', "2026-12-24", "a", "a", "2026-12-24", 1, "", "full", '["layer:judgment"]'))
            conn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (kid, gid3, "P1", "", "fp1", "primary"))
        case_ids_g3: list[str] = []
        for i in range(11):
            kid = str(uuid.uuid4())
            case_ids_g3.append(kid)
            ttl = "共用词" if i == 0 else f"案例{i}"
            if i == 0:
                top_case_id = kid
            conn.execute("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (kid, gid3, "主题-case", ttl, "共用词 " * 6, "candidate", "candidate", "[]", "[]", "2026-12-24", "a", "a", "2026-12-24", 1, "", "full", '["layer:case"]'))
            conn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (kid, gid3, "P1", "", "fp1", "primary"))
        conn.commit()

        # (1) Top-ranked case stays #1 under limit=20, max_chars=8000 (not demoted to #16!)
        p_l20_8k, b_l20_8k = recall_knowledge_compact_with_budget(conn, gid3, query="共用词", candidates_only=True, limit=20, max_chars=8000)
        f_l20_8k, _ = recall_active_knowledge_with_budget(conn, gid3, query="共用词", candidates_only=True, limit=20, max_chars=8000)
        checks["top_case_stays_first_l20_8k"] = (
            bool(p_l20_8k["candidates"])
            and p_l20_8k["candidates"][0]["t"] == "共用词"
            and bool(f_l20_8k)
            and f_l20_8k[0]["knowledge_id"] == top_case_id
            and sum(1 for c in p_l20_8k["candidates"] if c.get("l") == "case") >= 4
            and b_l20_8k.get("omitted_with_exceptions", 0) > 0
        )

        # (2) Top-ranked case survives at #1 under tight budget max_chars=1000
        p_l20_1k, b_l20_1k = recall_knowledge_compact_with_budget(conn, gid3, query="共用词", candidates_only=True, limit=20, max_chars=1000)
        checks["top_case_survives_tight_1k"] = (
            bool(p_l20_1k["candidates"])
            and p_l20_1k["candidates"][0]["t"] == "共用词"
            and b_l20_1k["returned_chars"] <= 1000
            and sum(1 for c in p_l20_1k["candidates"] if c.get("l") == "case") >= 2
        )

        # (3) Browse mode under tight 1k budget still preserves diverse layers (case >= 1, map >= 1)
        p_br_1k, b_br_1k = recall_knowledge_compact_with_budget(conn, gid3, query=None, candidates_only=True, limit=20, max_chars=1000)
        checks["browse_tight_1k_diverse_layers"] = (
            b_br_1k["returned_chars"] <= 1000
            and sum(1 for c in p_br_1k["candidates"] if c.get("l") == "case") >= 1
            and sum(1 for c in p_br_1k["candidates"] if c.get("l") == "map") >= 1
        )

        # (4) When enough cases already appear naturally, exact natural order is preserved
        p_pref_case, _ = recall_knowledge_compact_with_budget(conn, gid3, query="共用词", candidates_only=True, prefer_layer="case", limit=20, max_chars=8000)
        p_pref_all, _ = recall_knowledge_compact_with_budget(conn, gid3, query="共用词", candidates_only=True, prefer_layer="case", limit=50, max_chars=8000)
        checks["no_reorder_when_cases_naturally_met"] = (
            [c["id"] for c in p_pref_case["candidates"]] == [c["id"] for c in p_pref_all["candidates"][:20]]
        )

        # (5) Zero matching cases -> never force-inserts irrelevant cases
        gid4 = "nocase04"
        conn.execute("INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)", (gid4, "P1", "core", 1, 10, "fp1", "pfp1", "fresh", "complete", None, None))
        for i in range(10):
            kid = str(uuid.uuid4())
            conn.execute("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (kid, gid4, "主题-j", f"规则{i}", "目标词ALPHA", "candidate", "candidate", "[]", "[]", "2026-12-24", "a", "a", "2026-12-24", 1, "", "full", '["layer:judgment"]'))
            conn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (kid, gid4, "P1", "", "fp1", "primary"))
        kid_unrel = str(uuid.uuid4())
        conn.execute("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (kid_unrel, gid4, "主题-c", "无关案例", "完全不同的内容", "candidate", "candidate", "[]", "[]", "2026-12-24", "a", "a", "2026-12-24", 1, "", "full", '["layer:case"]'))
        conn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (kid_unrel, gid4, "P1", "", "fp1", "primary"))
        conn.commit()
        p_nc, _ = recall_knowledge_compact_with_budget(conn, gid4, query="ALPHA", candidates_only=True, limit=8, max_chars=8000)
        checks["no_irrelevant_case_forced"] = (
            all(c.get("l") != "case" for c in p_nc["candidates"])
        )

        # (6) Mixed formal + candidate under tight remaining slots: formal stays intact, candidate uses real remaining slots
        gid5 = "mixed05"
        conn.execute("INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)", (gid5, "P1", "core", 1, 10, "fp1", "pfp1", "fresh", "complete", None, None))
        for i in range(5):
            kid = str(uuid.uuid4())
            conn.execute("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (kid, gid5, "T", f"正式{i}", "混合词", "experience", "active", "[]", "[]", "2026-12-24", "a", "a", "2026-12-24", 1, "", "full", '["layer:judgment"]'))
            conn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (kid, gid5, "P1", "", "fp1", "primary"))
        for i in range(4):
            kid = str(uuid.uuid4())
            conn.execute("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (kid, gid5, "T", f"候选判断{i}", "混合词", "candidate", "candidate", "[]", "[]", "2026-12-24", "a", "a", "2026-12-24", 1, "", "full", '["layer:judgment"]'))
            conn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (kid, gid5, "P1", "", "fp1", "primary"))
        for i in range(3):
            kid = str(uuid.uuid4())
            conn.execute("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (kid, gid5, "T", f"候选案例{i}", "混合词", "candidate", "candidate", "[]", '["反例"]', "2026-12-24", "a", "a", "2026-12-24", 1, "", "full", '["layer:case"]'))
            conn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (kid, gid5, "P1", "", "fp1", "primary"))
        conn.commit()
        p_mix_tight, b_mix_tight = recall_knowledge_compact_with_budget(conn, gid5, query="混合词", include_candidates=True, limit=5, max_chars=8000)
        f_mix_tight, _ = recall_active_knowledge_with_budget(conn, gid5, query="混合词", include_candidates=True, limit=5, max_chars=8000)
        checks["mixed_formal_protected_and_rem_slots"] = (
            len(p_mix_tight.get("items") or []) == 5
            and len(p_mix_tight.get("candidates") or []) == 0
            and b_mix_tight["omitted_count"] == 7
            and b_mix_tight["omitted_due_to_limit"] == 7
            and all(it["status"] == "active" for it in f_mix_tight)
            and len(f_mix_tight) == 5
        )
        # With limit=10 (5 formal + 5 remaining for candidates), candidate cases are reserved cleanly
        p_mix_10, _ = recall_knowledge_compact_with_budget(conn, gid5, query="混合词", include_candidates=True, limit=10, max_chars=8000)
        checks["mixed_cand_reserves_within_remaining"] = (
            len(p_mix_10.get("items") or []) == 5
            and len(p_mix_10.get("candidates") or []) == 5
            and sum(1 for c in (p_mix_10.get("candidates") or []) if c.get("l") == "case") >= 1
        )

        # (7) Oversized matching case exceeding max_chars reports accurate omission hints
        gid6 = "big06"
        conn.execute("INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)", (gid6, "P1", "core", 1, 10, "fp1", "pfp1", "fresh", "complete", None, None))
        kid_big = str(uuid.uuid4())
        conn.execute("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (kid_big, gid6, "T", "超大案例", "关键超长 " + ("详" * 1200), "candidate", "candidate", "[]", '["关键反例"]', "2026-12-24", "a", "a", "2026-12-24", 1, "", "full", '["layer:case"]'))
        conn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (kid_big, gid6, "P1", "", "fp1", "primary"))
        kid_sm = str(uuid.uuid4())
        conn.execute("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (kid_sm, gid6, "T", "短判断", "关键超长", "candidate", "candidate", "[]", "[]", "2026-12-24", "a", "a", "2026-12-24", 1, "", "full", '["layer:judgment"]'))
        conn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (kid_sm, gid6, "P1", "", "fp1", "primary"))
        conn.commit()
        p_big, b_big = recall_knowledge_compact_with_budget(conn, gid6, query="关键超长", candidates_only=True, limit=10, max_chars=500)
        checks["oversized_case_accurate_omission"] = (
            len(p_big["candidates"]) == 1
            and p_big["candidates"][0]["t"] == "短判断"
            and b_big["omitted_due_to_budget"] == 1
            and b_big.get("omitted_by_layer", {}).get("case") == 1
            and b_big.get("omitted_critical") == 1
            and b_big.get("suggest_expand") is True
            and int(b_big.get("min_budget_for_next_item") or 0) > 500
        )

        # (8) Explicit --id preserves exact requested match even under different layer/reservation
        p_exp_id, _ = recall_knowledge_compact_with_budget(conn, gid3, target_ids=[top_case_id], candidates_only=True)
        checks["explicit_id_honored"] = (
            len(p_exp_id["candidates"]) == 1 and p_exp_id["candidates"][0]["t"] == "共用词"
        )

        # 4c. P0 #2: topic + ID filtering (full UUID, short prefix, batch IDs) in BOTH compact and full modes
        short_case = top_case_id[:8]
        other_case_id = case_ids_g3[1]
        pc_top_full, _ = recall_knowledge_compact_with_budget(conn, gid3, topic="主题-map", target_ids=[top_case_id], candidates_only=True)
        pf_top_full, _ = recall_active_knowledge_with_budget(conn, gid3, topic="主题-map", target_ids=[top_case_id], candidates_only=True)
        pc_top_short, _ = recall_knowledge_compact_with_budget(conn, gid3, topic="主题-map", target_ids=[short_case], candidates_only=True)
        pf_top_short, _ = recall_active_knowledge_with_budget(conn, gid3, topic="主题-map", target_ids=[short_case], candidates_only=True)
        pc_top_match, _ = recall_knowledge_compact_with_budget(conn, gid3, topic="主题-case", target_ids=[top_case_id, other_case_id], candidates_only=True)
        # Also test non-hex LIKE fallback path with topic filter
        pc_top_nonhex, _ = recall_knowledge_compact_with_budget(conn, gid3, topic="主题-map", target_ids=["zzzz"], candidates_only=True)
        checks["topic_plus_id_enforced_all_paths"] = (
            len(pc_top_full["candidates"]) == 0
            and len(pf_top_full) == 0
            and len(pc_top_short["candidates"]) == 0
            and len(pf_top_short) == 0
            and len(pc_top_match["candidates"]) == 2
            and len(pc_top_nonhex["candidates"]) == 0
        )

        # 4d. Check 3.1: large shared-prefix PK range scan uses O(1) SQL (no per-row SELECT 1!)
        gid7 = "pref07"
        conn.execute("INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)", (gid7, "P1", "core", 1, 10, "fp1", "pfp1", "fresh", "complete", None, None))
        for i in range(50):
            kid = f"cafe0000-0000-4000-8000-{i:012x}"
            conn.execute("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (kid, gid7, "T", f"前缀{i}", "共同前缀测试", "candidate", "candidate", "[]", "[]", "2026-12-24", "a", "a", "2026-12-24", 1, "", "full", '["layer:judgment"]'))
            conn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (kid, gid7, "P1", "", "fp1", "primary"))
        conn.commit()
        sql_pref = [0]
        conn.set_trace_callback(lambda _s: sql_pref.__setitem__(0, sql_pref[0] + 1))
        p_pref, b_pref = recall_knowledge_compact_with_budget(conn, gid7, target_ids=["cafe0000-0000-4000-8000-00000000000"], candidates_only=True)
        conn.set_trace_callback(None)
        checks["shared_prefix_no_n_plus_1_sql"] = (
            b_pref.get("error") == "ambiguous_id" and sql_pref[0] <= 10
        )

        # 4e. Check 3.2: omitted_with_exceptions counts omitted judgment items with exceptions honestly
        gid8 = "exc08"
        conn.execute("INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)", (gid8, "P1", "core", 1, 10, "fp1", "pfp1", "fresh", "complete", None, None))
        for i in range(3):
            kid = str(uuid.uuid4())
            conn.execute("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (kid, gid8, "T", f"判断带例外{i}", "共用词EXC", "candidate", "candidate", "[]", '["例外条件"]' if i > 0 else "[]", "2026-12-24", "a", "a", "2026-12-24", 1, "", "full", '["layer:judgment"]'))
            conn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (kid, gid8, "P1", "", "fp1", "primary"))
        conn.commit()
        _, b_exc = recall_knowledge_compact_with_budget(conn, gid8, query="共用词EXC", candidates_only=True, limit=1, max_chars=8000)
        checks["omitted_with_exceptions_honest"] = (
            b_exc["omitted_count"] == 2
            and b_exc["omitted_critical"] == 0
            and b_exc["omitted_with_exceptions"] == 2
        )

        # 4f. Check 3.3: q_needles pre-filter handles JSON ensure_ascii=True escapes & space-separated phrase
        gid9 = "esc09"
        conn.execute("INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)", (gid9, "P1", "core", 1, 10, "fp1", "pfp1", "fresh", "complete", None, None))
        k_esc1 = str(uuid.uuid4())
        conn.execute("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (k_esc1, gid9, "T", "ASCII转义", "无关内容", "candidate", "candidate", json.dumps(["排水条件"], ensure_ascii=True), "[]", "2026-12-24", "a", "a", "2026-12-24", 1, "", "full", '["layer:judgment"]'))
        conn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (k_esc1, gid9, "P1", "", "fp1", "primary"))
        k_esc2 = str(uuid.uuid4())
        conn.execute("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (k_esc2, gid9, "T", "空格短语", "无关内容", "candidate", "candidate", json.dumps(["排水", "积水"], ensure_ascii=False), "[]", "2026-12-24", "a", "a", "2026-12-24", 1, "", "full", '["layer:judgment"]'))
        conn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (k_esc2, gid9, "P1", "", "fp1", "primary"))
        k_esc3 = str(uuid.uuid4())
        conn.execute("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (k_esc3, gid9, "T", "引号转义", "无关内容", "candidate", "candidate", "[]", json.dumps(['注意"止损"'], ensure_ascii=False), "2026-12-24", "a", "a", "2026-12-24", 1, "", "full", '["layer:judgment"]'))
        conn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (k_esc3, gid9, "P1", "", "fp1", "primary"))
        conn.commit()
        p_esc1, _ = recall_knowledge_compact_with_budget(conn, gid9, query="排水", candidates_only=True)
        p_esc2, _ = recall_knowledge_compact_with_budget(conn, gid9, query="排水 积水", candidates_only=True)
        p_esc3, _ = recall_knowledge_compact_with_budget(conn, gid9, query='注意"止损"', candidates_only=True)
        checks["prefilter_json_escape_and_space_phrase"] = (
            len(p_esc1["candidates"]) == 2
            and any(c["t"] == "ASCII转义" for c in p_esc1["candidates"])
            and len(p_esc2["candidates"]) == 2
            and any(c["t"] == "空格短语" for c in p_esc2["candidates"])
            and len(p_esc3["candidates"]) == 1
            and p_esc3["candidates"][0]["t"] == "引号转义"
        )

        # 4g. v0.3.22 P0 final boundary: backfill NEVER evicts rank #1 core judgment (compact & full & reverse map)
        gid10 = "topprot10"
        conn.execute("INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)", (gid10, "P1", "core", 1, 10, "fp1", "pfp1", "fresh", "complete", None, None))
        for i in range(4):
            kid = str(uuid.uuid4())
            conn.execute("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (kid, gid10, "主题-map", f"地图{i}", "共用词", "candidate", "candidate", "[]", "[]", "2026-12-24", "a", "a", "2026-12-24", 1, "", "full", '["layer:map"]'))
            conn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (kid, gid10, "P1", "", "fp1", "primary"))
        for i in range(17):
            kid = str(uuid.uuid4())
            cnt_j = ("共用词" + "字" * 397) if i == 0 else "共用词"
            conn.execute("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (kid, gid10, "主题-judgment", f"判断{i}", cnt_j, "candidate", "candidate", '["前提"]', '["例外"]', "2026-12-24", "a", "a", "2026-12-24", 1, "", "full", '["layer:judgment"]'))
            conn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (kid, gid10, "P1", "", "fp1", "primary"))
        for i in range(11):
            kid = str(uuid.uuid4())
            conn.execute("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (kid, gid10, "主题-case", f"案例{i}", "共用词" + "图" * 270, "candidate", "candidate", '["场景"]', '["反例"]', "2026-12-24", "a", "a", "2026-12-24", 1, "", "full", '["layer:case"]'))
            conn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (kid, gid10, "P1", "", "fp1", "primary"))
        conn.commit()
        pc_off, _ = recall_knowledge_compact_with_budget(conn, gid10, candidates_only=True, query="共用词", limit=6, max_chars=1100, layers=["map", "case", "judgment"])
        pc_on, bc_on = recall_knowledge_compact_with_budget(conn, gid10, candidates_only=True, query="共用词", limit=6, max_chars=1100)
        pf_on, bf_on = recall_active_knowledge_with_budget(conn, gid10, candidates_only=True, query="共用词", limit=6, max_chars=4300)
        checks["backfill_never_evicts_top_judgment"] = (
            pc_on["candidates"][0]["t"] == "判断0"
            and [c["t"] for c in pc_on["candidates"]] == [c["t"] for c in pc_off["candidates"]]
            and bc_on.get("omitted_by_layer", {}).get("case", 0) > 0
            and bc_on.get("suggest_expand") is True
            and pf_on[0]["title"] == "判断0"
            and bf_on["returned_chars"] <= 4300
        )

        # Reverse direction: map backfill in browse mode cannot evict rank #1 core judgment
        gid11 = "mapprot11"
        conn.execute("INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)", (gid11, "P1", "core", 1, 10, "fp1", "pfp1", "fresh", "complete", None, None))
        for i in range(6):
            kid = str(uuid.uuid4())
            ttl = f"核心纠正{i}" if i == 0 else f"判断{i}"
            knd = "manual_correction" if i == 0 else "experience"
            cnt_j = ("长" * 350) if i == 0 else "短"
            conn.execute("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (kid, gid11, "T", ttl, cnt_j, knd, "active", "[]", "[]", "2026-12-24", "a", "a", "2026-12-24", 1, "", "full", '["layer:judgment"]'))
            conn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (kid, gid11, "P1", "", "fp1", "primary"))
        # Add 1 big map that doesn't fit when replacing a short tail judgment, plus 1 big regular judgment at #2
        kid_j_big = str(uuid.uuid4())
        conn.execute("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (kid_j_big, gid11, "T", "AA大判断", "主" * 350, "user_principle", "active", "[]", "[]", "2026-12-24", "a", "a", "2026-12-24", 1, "", "full", '["layer:judgment"]'))
        conn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (kid_j_big, gid11, "P1", "", "fp1", "primary"))
        kid_m_big = str(uuid.uuid4())
        conn.execute("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (kid_m_big, gid11, "T", "大地图", "地" * 280, "experience", "active", "[]", "[]", "2026-12-24", "a", "a", "2026-12-24", 1, "", "full", '["layer:map"]'))
        conn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (kid_m_big, gid11, "P1", "", "fp1", "primary"))
        conn.commit()
        p_mprot, _ = recall_knowledge_compact_with_budget(conn, gid11, query=None, limit=6, max_chars=950)
        checks["map_backfill_cannot_evict_top_items"] = (
            bool(p_mprot["items"])
            and p_mprot["items"][0]["t"] == "核心纠正0"
            and any(it["t"] == "AA大判断" for it in p_mprot["items"])
        )

        # Bounded backfill trials when 100 oversized cases cannot fit
        gid12 = "bftrial12"
        conn.execute("INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)", (gid12, "P1", "core", 1, 10, "fp1", "pfp1", "fresh", "complete", None, None))
        for i in range(6):
            kid = str(uuid.uuid4())
            conn.execute("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (kid, gid12, "T", f"短判{i}", "共词", "candidate", "candidate", "[]", "[]", "2026-12-24", "a", "a", "2026-12-24", 1, "", "full", '["layer:judgment"]'))
            conn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (kid, gid12, "P1", "", "fp1", "primary"))
        for i in range(100):
            kid = str(uuid.uuid4())
            conn.execute("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (kid, gid12, "T", f"超长案{i}", "共词" + "案" * 450, "candidate", "candidate", "[]", '["反例"]', "2026-12-24", "a", "a", "2026-12-24", 1, "", "full", '["layer:case"]'))
            conn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (kid, gid12, "P1", "", "fp1", "primary"))
        conn.commit()
        from lindy_assistant.knowledge import _select_with_budget_and_reservation  # noqa: E402
        measure_calls = [0]
        rows_g12 = [
            (float(i), {"knowledge_id": f"id{i}", "title": f"t{i}", "content": "x" * (450 if i >= 6 else 5), "kind": "candidate", "status": "candidate", "layer": "case" if i >= 6 else "judgment", "match_score": 1.0})
            for i in range(106)
        ]
        def _count_measure(items):
            measure_calls[0] += 1
            return sum(len(x["content"]) + 10 for x in items)
        sel12, _, _, _, _ = _select_with_budget_and_reservation(
            rows_g12, limit=6, max_chars=500, measure_fn=_count_measure, has_explicit_layer=False, has_query=True, allow_reservation=True
        )
        checks["backfill_trials_bounded_for_many_oversized"] = (
            len(sel12) == 6 and measure_calls[0] <= 30
        )

        conn.close()

        # 5. Legacy DB without secondary indexes opens cleanly & stays schema v9
        leg = r / "legacy_v9.db"
        lc = sqlite3.connect(leg)
        lc.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        lc.execute("INSERT INTO meta VALUES ('schema_version', '9')")
        lc.execute("CREATE TABLE knowledge_items (knowledge_id TEXT PRIMARY KEY, graph_id TEXT NOT NULL, topic TEXT NOT NULL, title TEXT NOT NULL, content TEXT NOT NULL, kind TEXT NOT NULL, status TEXT NOT NULL, conditions_json TEXT NOT NULL DEFAULT '[]', exceptions_json TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL, created_by TEXT NOT NULL DEFAULT 'unknown', updated_by TEXT NOT NULL DEFAULT 'unknown', updated_at TEXT NOT NULL DEFAULT '', revision INTEGER NOT NULL DEFAULT 1, supersedes_id TEXT NOT NULL DEFAULT '', evidence_scope TEXT NOT NULL DEFAULT 'full', unverified_notes_json TEXT NOT NULL DEFAULT '[]')")
        lc.commit()
        lc.close()
        lc2 = open_store(leg)
        idxs = {row[1] for row in lc2.execute("PRAGMA index_list(knowledge_items)").fetchall()}
        ver = lc2.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0]
        lc2.close()
        checks["legacy_v9_auto_indexed_no_schema_bump"] = (
            int(ver) >= 9 and "idx_ki_graph_status_topic" in idxs
        )

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    run_p0_tests()
