"""P1-C regression tests: L0 minimal knowledge catalog (--catalog), L1 low-cost index cards (--cards),
L1->L2 expansion preserving negation/conditions/exceptions, strict max_chars, omission diagnostics,
authorized single-hop supersedes hints, zero leakage, read-only compatibility, and rules guards (v0.3.30)."""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = REPO_ROOT / "LindyAssistant" / "run_lindy.py"
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.cues import set_knowledge_cues  # noqa: E402
from lindy_assistant.knowledge import (  # noqa: E402
    DIALOGUE_SOURCE_PAGE,
    EvidenceSource,
    KnowledgeItem,
    build_knowledge_catalog,
    ingest_l2_item,
    recall_knowledge_cards_with_budget,
    recall_knowledge_compact_with_budget,
    record_manual_correction,
    retract_knowledge_item,
    sync_rules_revocation,
)
from lindy_assistant.scope import ScopeRules  # noqa: E402
from lindy_assistant.store import open_store  # noqa: E402


def _cli(*args: str) -> tuple[int, dict[str, object]]:
    proc = subprocess.run(
        [sys.executable, str(LAUNCHER), *args, "--json"],
        capture_output=True, text=True, encoding="utf-8",
    )
    return proc.returncode, json.loads(proc.stdout)


def run_tests() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy-p1c-") as td:
        r = Path(td)
        data = r / "data"
        data.mkdir()
        kdir = data / "knowledge"
        kdir.mkdir()
        (data / "rules").mkdir()
        gdir = r / "graph"
        (gdir / "pages").mkdir(parents=True)
        for pn in ("P1", "P2", "P3", "Sec"):
            (gdir / "pages" / f"{pn}.md").write_text(f"- {pn} content\n", encoding="utf-8")

        gid = "p1cg01"
        (data / "graphs.json").write_text(json.dumps({
            "default_graph_id": gid,
            "graphs": [{
                "graph_id": gid, "name": "G1C", "aliases": [],
                "path": str(gdir), "binding_verified": True, "page_count": 4,
            }],
        }), encoding="utf-8")
        base_rules = {"core_pages": ["P1", "P2", "P3"], "exclude_pages": ["Sec"]}
        (data / "rules" / f"{gid}.json").write_text(json.dumps(base_rules), encoding="utf-8")
        rules = ScopeRules.from_dict(base_rules)

        rc_sc, _ = _cli("scan", "--data-root", str(data))
        assert rc_sc == 0

        conn = open_store(data / "state.db")
        fp = {
            pn: str(conn.execute("SELECT fingerprint FROM catalog_state WHERE graph_id=? AND page=?", (gid, pn)).fetchone()[0])
            for pn in ("P1", "P2", "P3")
        }

        # Seed formal, candidate, manual correction, negated rule with condition/exception, multi-source, withdrawn, isolated, superseded
        _, k_old = ingest_l2_item(
            conn, kdir,
            KnowledgeItem(topic="园艺-根系", title="旧浇水规则", content="绝对机密旧正文OLD_BODY_XYZ", kind="experience", source_graph_id=gid, source_page="P1", source_fingerprint=fp["P1"]),
            effective_rules=rules,
        )
        _, k_neg = ingest_l2_item(
            conn, kdir,
            KnowledgeItem(
                topic="园艺-根系", title="不要频繁浇水",
                content="冬天低温下绝对不要频繁浇水以免烂根。SECRET_BODY_NEG",
                kind="experience", source_graph_id=gid, source_page="P1", source_fingerprint=fp["P1"],
                conditions=["室内温度低于10度"], exceptions=["夏季浅盆透气土需及时补水"],
                supersedes_id=k_old,
                evidence=[EvidenceSource(page="P2", fingerprint=fp["P2"], role="supporting")],
                unverified_notes=["layer:judgment"],
            ),
            effective_rules=rules,
        )
        set_knowledge_cues(conn, gid, k_neg, aliases=["冬季控水"], knowledge_dir=kdir)

        k_mc = record_manual_correction(
            conn, kdir, gid, "园艺-根系", "纠偏：先摸盆土再决定", "SECRET_BODY_MC不要凭天数盲浇",
            "P1", source_fingerprint=fp["P1"], conditions=["换盆后一周内"], exceptions=["高温暴晒"],
            effective_rules=rules,
        )
        _, k_cand = ingest_l2_item(
            conn, kdir,
            KnowledgeItem(
                topic="烘焙-发酵", title="冷藏缓酵案例", content="SECRET_BODY_CAND记录一次冷藏发酵改善风味。",
                kind="candidate", source_graph_id=gid, source_page="P1", source_fingerprint=fp["P1"],
                unverified_notes=["layer:case"],
            ),
            effective_rules=rules,
        )
        _, k_wd = ingest_l2_item(
            conn, kdir,
            KnowledgeItem(topic="敏感-撤回", title="已撤回秘密标题", content="已撤回正文", kind="experience", source_graph_id=gid, source_page="P1", source_fingerprint=fp["P1"]),
            effective_rules=rules,
        )
        retract_knowledge_item(conn, kdir, gid, k_wd, 1, reason="测试撤回", effective_rules=rules)

        _, k_p3 = ingest_l2_item(
            conn, kdir,
            KnowledgeItem(topic="敏感-撤权", title="动态撤权秘密标题", content="动态撤权正文", kind="experience", source_graph_id=gid, source_page="P3", source_fingerprint=fp["P3"]),
            effective_rules=rules,
        )
        _, k_iso = ingest_l2_item(
            conn, kdir,
            KnowledgeItem(topic="敏感-隔离", title="已隔离秘密标题", content="已隔离正文", kind="experience", source_graph_id=gid, source_page="P3", source_fingerprint=fp["P3"]),
            effective_rules=rules,
        )
        _, k_sup_sec = ingest_l2_item(
            conn, kdir,
            KnowledgeItem(topic="园艺-根系", title="引用被撤回项", content="含隐秘替代引用", kind="experience", source_graph_id=gid, source_page="P1", source_fingerprint=fp["P1"], supersedes_id=k_wd),
            effective_rules=rules,
        )
        # Set k_wd stays withdrawn; isolate k_iso directly via status check
        conn.execute("UPDATE knowledge_items SET status='isolated' WHERE knowledge_id=?", (k_iso,))
        conn.commit()
        conn.close()

        # 1. L0 catalog works on normal CLI AND read-only SQLite connection; NO body leaked; budget exact
        rc_cat, j_cat = _cli("recall", "--catalog", "--max-chars", "1200", "--data-root", str(data))
        raw_cat = json.dumps(j_cat, ensure_ascii=False, separators=(",", ":"))
        ro = sqlite3.connect(f"file:{(data / 'state.db').resolve().as_posix()}?mode=ro", uri=True)
        try:
            ro_cat = build_knowledge_catalog(ro, gid, max_chars=900, effective_rules=rules)
        finally:
            ro.close()
        checks["l0_catalog_deterministic_readonly_no_body_budgeted"] = (
            rc_cat == 0
            and j_cat.get("mode") == "catalog"
            and j_cat.get("role") == "catalog_hint_not_fact"
            and j_cat["budget"]["budget_basis"] == "chars_not_exact_tokens"
            and len(raw_cat) <= 1200
            and "SECRET_BODY_" not in raw_cat
            and "OLD_BODY_XYZ" not in raw_cat
            and "已撤回秘密标题" not in raw_cat
            and "已隔离秘密标题" not in raw_cat
            and j_cat["counts"]["formal"] >= 3
            and j_cat["counts"]["candidate"] == 1
            and j_cat["counts"]["correction"] == 1
            and ro_cat["budget"]["returned_chars"] <= 900
        )

        # 2. L0 catalog & L1 cards zero leakage under dynamic revocation (NO scan!) and stale/read_failed
        p3_rev_rules = {"core_pages": ["P1", "P2"], "exclude_pages": ["Sec", "P3"]}
        (data / "rules" / f"{gid}.json").write_text(json.dumps(p3_rev_rules), encoding="utf-8")
        _, j_cat_rev = _cli("recall", "--catalog", "--data-root", str(data))
        _, j_crd_rev = _cli("recall", "--cards", "--include-candidates", "--data-root", str(data))
        raw_cat_rev = json.dumps(j_cat_rev, ensure_ascii=False)
        raw_crd_rev = json.dumps(j_crd_rev, ensure_ascii=False)

        # Multi-source partial revoke (P2 excluded) hides k_neg from BOTH catalog and cards!
        p2_rev_rules = {"core_pages": ["P1", "P3"], "exclude_pages": ["Sec", "P2"]}
        (data / "rules" / f"{gid}.json").write_text(json.dumps(p2_rev_rules), encoding="utf-8")
        _, j_cat_ms = _cli("recall", "--catalog", "--data-root", str(data))
        _, j_crd_ms = _cli("recall", "--cards", "--query", "不要频繁浇水", "--data-root", str(data))
        # Corrupt rules block catalog & cards
        (data / "rules" / f"{gid}.json").write_text("{", encoding="utf-8")
        rc_cat_bad, j_cat_bad = _cli("recall", "--catalog", "--data-root", str(data))
        rc_crd_bad, j_crd_bad = _cli("recall", "--cards", "--data-root", str(data))
        (data / "rules" / f"{gid}.json").write_text(json.dumps(base_rules), encoding="utf-8")

        # Mark P1 read_failed: normal items hidden from catalog, manual_correction STILL protected!
        c_st = open_store(data / "state.db")
        c_st.execute("UPDATE catalog_state SET status='read_failed' WHERE graph_id=? AND page='P1'", (gid,))
        c_st.commit()
        cat_rf = build_knowledge_catalog(c_st, gid, max_chars=1200, effective_rules=rules)
        c_st.execute("UPDATE catalog_state SET status='fresh' WHERE graph_id=? AND page='P1'", (gid,))
        c_st.commit()
        c_st.close()

        checks["l0_l1_zero_leak_revocation_corrupt_and_mc_protection"] = (
            "动态撤权秘密标题" not in raw_cat_rev
            and "敏感-撤权" not in raw_cat_rev
            and "动态撤权秘密标题" not in raw_crd_rev
            and "不要频繁浇水" not in json.dumps(j_cat_ms, ensure_ascii=False)
            and len(j_crd_ms.get("items", [])) == 0
            and rc_cat_bad == 2 and j_cat_bad.get("error") == "rules_unreadable"
            and rc_crd_bad == 2 and j_crd_bad.get("error") == "rules_unreadable"
            and cat_rf["counts"]["correction"] == 1
            and cat_rf["counts"]["candidate"] == 0
        )

        # 3. L1 cards format, authorized single-hop sup flag, no body truncation, L1->L2 exact expansion
        rc_c1, j_c1 = _cli("recall", "--cards", "--include-candidates", "--query", "不要频繁浇水", "--max-chars", "1000", "--data-root", str(data))
        rc_c_sup, j_c_sup = _cli("recall", "--cards", "--query", "引用被撤回项", "--data-root", str(data))
        card_neg = next((x for x in j_c1.get("items", []) if x.get("t") == "不要频繁浇水"), None)
        card_sup_sec = next((x for x in j_c_sup.get("items", []) if x.get("t") == "引用被撤回项"), None)
        raw_c1 = json.dumps(j_c1, ensure_ascii=False, separators=(",", ":"))
        # Expand selected card ID at L2
        rc_l2, j_l2 = _cli("recall", "--compact", "--id", str(card_neg["id"]) if card_neg else "none", "--data-root", str(data))
        l2_item = (j_l2.get("items") or [{}])[0]

        checks["l1_cards_compact_flags_sup_guard_and_l2_expand"] = (
            rc_c1 == 0
            and j_c1.get("mode") == "cards"
            and j_c1.get("role") == "index_cards_expand_before_deciding"
            and "SECRET_BODY_" not in raw_c1
            and card_neg is not None
            and card_neg.get("f", {}).get("cond") == 1
            and card_neg.get("f", {}).get("exc") == 1
            and card_neg.get("f", {}).get("src") == 2
            and "c" not in card_neg
            # k_sup_sec references withdrawn k_wd -> sup flag MUST NOT leak!
            and card_sup_sec is not None and "sup" not in (card_sup_sec.get("f") or {})
            # L2 expansion recovers exact negation, condition & exception!
            and rc_l2 == 0
            and "绝对不要频繁浇水" in str(l2_item.get("c", ""))
            and l2_item.get("cond") == ["室内温度低于10度"]
            and l2_item.get("exc") == ["夏季浅盆透气土需及时补水"]
        )

        # 4. Tight budget omission diagnostics (corrections / exceptions / conditions / cases) + mutual exclusion + uninitialized
        c_om = open_store(data / "state.db")
        _, b_tiny = recall_knowledge_cards_with_budget(
            c_om, gid, limit=10, max_chars=90, effective_rules=rules, include_candidates=True
        )
        c_om.close()
        rc_mx, j_mx = _cli("recall", "--catalog", "--cards", "--data-root", str(data))
        rc_un, j_un = _cli("recall", "--catalog", "--data-root", str(r / "never_init_dir"))
        checks["omission_diagnostics_mutex_and_uninitialized"] = (
            b_tiny["budget_exceeded"] is True
            and b_tiny["omitted_corrections"] >= 1
            and b_tiny["omitted_with_exceptions"] >= 1
            and b_tiny["omitted_with_conditions"] >= 1
            and b_tiny["returned_chars"] <= 90
            and rc_mx == 2 and j_mx.get("error") == "choose_either_catalog_or_cards"
            and rc_un == 2 and j_un.get("initialized") is False and j_un.get("error") == "no_default_graph" and not (r / "never_init_dir").exists()
        )

        # 5. Cards strictly smaller than legacy compact for the same matched set
        c_sz = open_store(data / "state.db")
        p_cmp, b_cmp = recall_knowledge_compact_with_budget(c_sz, gid, limit=20, max_chars=8000, effective_rules=rules, include_candidates=True)
        p_crd, b_crd = recall_knowledge_cards_with_budget(c_sz, gid, limit=20, max_chars=8000, effective_rules=rules, include_candidates=True)
        c_sz.close()
        checks["cards_smaller_than_compact_same_items"] = (
            b_crd["returned_count"] == b_cmp["returned_count"]
            and b_crd["returned_chars"] < b_cmp["returned_chars"]
        )

        # 6. v0.3.31: pure-candidate, pure-formal, and mixed end-to-end SKILL.md command chains
        def _cli_raw(*args: str) -> tuple[int, str, dict[str, object]]:
            proc = subprocess.run(
                [sys.executable, str(LAUNCHER), *args, "--json"],
                capture_output=True, text=True, encoding="utf-8",
            )
            txt = proc.stdout.rstrip("\r\n")
            return proc.returncode, txt, json.loads(txt)

        # Pure-candidate DB
        pc_data = r / "pc_data"
        pc_data.mkdir()
        (pc_data / "knowledge").mkdir()
        (pc_data / "rules").mkdir()
        (pc_data / "graphs.json").write_text(json.dumps({
            "default_graph_id": gid,
            "graphs": [{"graph_id": gid, "name": "G", "aliases": [], "path": str(gdir), "binding_verified": True, "page_count": 4}],
        }), encoding="utf-8")
        (pc_data / "rules" / f"{gid}.json").write_text(json.dumps(base_rules), encoding="utf-8")
        _cli("scan", "--data-root", str(pc_data))
        cpc = open_store(pc_data / "state.db")
        _, k_pc = ingest_l2_item(
            cpc, pc_data / "knowledge",
            KnowledgeItem(topic="园艺-候选", title="纯候选灌溉观察", content="不要在正午烈日下浇冷水。", kind="candidate", source_graph_id=gid, source_page="P1", source_fingerprint=fp["P1"], conditions=["夏季正午"]),
            effective_rules=rules,
        )
        cpc.close()
        # Full SKILL.md chain: L0 -> L1 (--include-candidates) -> L2 (--include-candidates --id)
        _, pc_cat_txt, pc_cat = _cli_raw("recall", "--catalog", "--data-root", str(pc_data))
        _, _, pc_crd = _cli_raw("recall", "--cards", "--include-candidates", "--query", "正午烈日", "--data-root", str(pc_data))
        pc_sid = str((pc_crd.get("candidates") or [{}])[0].get("id", ""))
        _, _, pc_l2 = _cli_raw("recall", "--compact", "--include-candidates", "--id", pc_sid, "--data-root", str(pc_data))
        # Default CLI without --include-candidates remains formal-only (contract preserved!)
        _, _, pc_def = _cli_raw("recall", "--compact", "--query", "正午烈日", "--data-root", str(pc_data))
        checks["pure_candidate_end_to_end_chain_and_default_contract"] = (
            pc_cat["counts"]["candidate"] == 1 and pc_cat["counts"]["formal"] == 0
            and len(pc_cat_txt) == pc_cat["budget"]["returned_chars"]
            and len(pc_crd.get("candidates") or []) == 1 and len(pc_crd.get("items") or []) == 0
            and len(pc_l2.get("candidates") or []) == 1
            and "不要在正午烈日下浇冷水" in str(pc_l2["candidates"][0].get("c", ""))
            and pc_l2["candidates"][0].get("cond") == ["夏季正午"]
            and len(pc_def.get("items") or []) == 0 and "candidates" not in pc_def
        )

        # Pure-formal DB: --catalog --candidates-only & --topic <missing> & incompatible flags
        pf_data = r / "pf_data"
        pf_data.mkdir()
        (pf_data / "knowledge").mkdir()
        (pf_data / "rules").mkdir()
        (pf_data / "graphs.json").write_text(json.dumps({
            "default_graph_id": gid,
            "graphs": [{"graph_id": gid, "name": "G", "aliases": [], "path": str(gdir), "binding_verified": True, "page_count": 4}],
        }), encoding="utf-8")
        (pf_data / "rules" / f"{gid}.json").write_text(json.dumps(base_rules), encoding="utf-8")
        _cli("scan", "--data-root", str(pf_data))
        cpf = open_store(pf_data / "state.db")
        ingest_l2_item(cpf, pf_data / "knowledge", KnowledgeItem(topic="园艺", title="正式A", content="正式A正文", kind="experience", source_graph_id=gid, source_page="P1", source_fingerprint=fp["P1"]), effective_rules=rules)
        ingest_l2_item(cpf, pf_data / "knowledge", KnowledgeItem(topic="烘焙", title="正式B", content="正式B正文", kind="experience", source_graph_id=gid, source_page="P1", source_fingerprint=fp["P1"]), effective_rules=rules)
        cpf.close()
        _, _, pf_cand_only = _cli_raw("recall", "--catalog", "--candidates-only", "--data-root", str(pf_data))
        _, _, pf_miss_tp = _cli_raw("recall", "--catalog", "--topic", "不存在的主题", "--data-root", str(pf_data))
        _, _, pf_hit_tp = _cli_raw("recall", "--catalog", "--topic", "园艺", "--data-root", str(pf_data))
        rc_inc_q, _, j_inc_q = _cli_raw("recall", "--catalog", "--query", "正式A", "--data-root", str(pf_data))
        rc_inc_id, _, j_inc_id = _cli_raw("recall", "--catalog", "--id", "abcd1234", "--data-root", str(pf_data))
        rc_inc_ex, _, j_inc_ex = _cli_raw("recall", "--catalog", "--explain", "--data-root", str(pf_data))
        checks["catalog_scope_consistency_and_incompatible_flags"] = (
            pf_cand_only["counts"]["total"] == 0 and pf_cand_only["topics"] == [] and pf_cand_only.get("scope") == "candidates_only"
            and pf_miss_tp["counts"]["total"] == 0 and pf_miss_tp["topics"] == [] and pf_miss_tp.get("topic") == "不存在的主题"
            and pf_hit_tp["counts"]["total"] == 1 and [t["tp"] for t in pf_hit_tp["topics"]] == ["园艺"]
            and rc_inc_q == 2 and "catalog_incompatible_flags" in str(j_inc_q.get("error"))
            and rc_inc_id == 2 and "catalog_incompatible_flags" in str(j_inc_id.get("error"))
            and rc_inc_ex == 2 and "catalog_incompatible_flags" in str(j_inc_ex.get("error"))
        )

        # 7. v0.3.31: exact CLI output length == budget.returned_chars across empty, 200/500/600, CN/EN, many topics, long titles, rules_changed
        bm_data = r / "bm_data"
        bm_data.mkdir()
        (bm_data / "knowledge").mkdir()
        (bm_data / "rules").mkdir()
        (bm_data / "graphs.json").write_text(json.dumps({
            "default_graph_id": gid,
            "graphs": [{"graph_id": gid, "name": "G", "aliases": [], "path": str(gdir), "binding_verified": True, "page_count": 4}],
        }), encoding="utf-8")
        (bm_data / "rules" / f"{gid}.json").write_text(json.dumps(base_rules), encoding="utf-8")
        _cli("scan", "--data-root", str(bm_data))
        _, em_txt, em_j = _cli_raw("recall", "--catalog", "--max-chars", "1200", "--data-root", str(bm_data))
        budget_ok = (len(em_txt) == em_j["budget"]["returned_chars"] and em_j["budget"]["payload_chars"] <= len(em_txt) and len(em_txt) <= 1200)

        cbm = open_store(bm_data / "state.db")
        for i in range(25):
            tp_name = f"主题-{i}-CN" if i % 2 == 0 else f"Topic-{i}-EnglishDomain"
            long_title = ("超长标题测试" * 8) if i == 0 else f"LongEnglishTitleConcept_{i}_Example"
            ingest_l2_item(cbm, bm_data / "knowledge", KnowledgeItem(topic=tp_name, title=long_title, content="正文内容", kind="experience", source_graph_id=gid, source_page="P1", source_fingerprint=fp["P1"]), effective_rules=rules)
        cbm.close()
        # Trigger rules_changed_rescan_recommended=True (without scan)
        (bm_data / "rules" / f"{gid}.json").write_text(json.dumps({"core_pages": ["P1", "P2"], "exclude_pages": ["Sec"]}), encoding="utf-8")
        for b_lim in (200, 500, 600, 1200):
            _, b_txt, b_j = _cli_raw("recall", "--catalog", "--max-chars", str(b_lim), "--data-root", str(bm_data))
            rep = int(b_j["budget"]["returned_chars"])
            if rep != len(b_txt):
                budget_ok = False
            if b_j["budget"]["payload_chars"] > rep:
                budget_ok = False
            if b_j["budget"]["rules_changed_rescan_recommended"] is not True:
                budget_ok = False
            if b_lim == 200:
                min_e = int(b_j["budget"].get("min_budget_for_empty") or 0)
                if not (b_j["budget"].get("budget_exceeded") is True and b_j["budget"].get("omission_reason") == "budget_too_small" and 0 < min_e < rep):
                    budget_ok = False
                else:
                    # Exact boundary check: min_e - 1 overflows, min_e succeeds cleanly!
                    _, bt_m1, bj_m1 = _cli_raw("recall", "--catalog", "--max-chars", str(min_e - 1), "--data-root", str(bm_data))
                    _, bt_eq, bj_eq = _cli_raw("recall", "--catalog", "--max-chars", str(min_e), "--data-root", str(bm_data))
                    if bj_m1["budget"].get("budget_exceeded") is not True:
                        budget_ok = False
                    if bj_eq["budget"].get("budget_exceeded") is True or len(bt_eq) != min_e or bj_eq["budget"]["returned_chars"] != min_e:
                        budget_ok = False
            elif len(b_txt) > b_lim:
                if b_j["budget"].get("budget_exceeded") is not True:
                    budget_ok = False
        checks["catalog_exact_cli_budget_all_edges"] = budget_ok

        # 8. v0.3.32: symmetric --formal-only on --catalog + mutual exclusion
        _, _, pc_fo_cat = _cli_raw("recall", "--catalog", "--formal-only", "--data-root", str(pc_data))
        _, _, mix_fo_cat = _cli_raw("recall", "--catalog", "--formal-only", "--data-root", str(data))
        rc_conf1, _, j_conf1 = _cli_raw("recall", "--catalog", "--formal-only", "--include-candidates", "--data-root", str(data))
        rc_conf2, _, j_conf2 = _cli_raw("recall", "--cards", "--formal-only", "--candidates-only", "--data-root", str(data))
        checks["catalog_formal_only_and_mutex"] = (
            pc_fo_cat["counts"]["total"] == 0 and pc_fo_cat.get("scope") == "formal_only"
            and mix_fo_cat["counts"]["candidate"] == 0 and mix_fo_cat["counts"]["formal"] >= 3 and mix_fo_cat.get("scope") == "formal_only"
            and rc_conf1 == 2 and j_conf1.get("error") == "conflicting_candidate_scope_flags"
            and rc_conf2 == 2 and j_conf2.get("error") == "conflicting_candidate_scope_flags"
        )

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    run_tests()
