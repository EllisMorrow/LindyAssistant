"""Final release-candidate patch regression suite (v0.3.34 / schema v11).

Covers:
1. AI inference & formal knowledge governance (dialogue & non-dialogue default candidate,
   explicit active rejection without user_approved, candidate/ai_inference promotion guards,
   no side effects on rejected writes, legal user_approved promotion, approval marker spoof
   prevention, legacy unapproved ai_inference+active read-only conservative visibility & catalog
   diagnostics, withdrawn/isolated non-resurrection).
2. Sparse `reference_pages` narrowing & permission matrix (core/progressive -> reference/catalog_only/exclude,
   explicit allow + sparse restrictions, stale rule escalation block, duplicates, instant multi-source
   downgrade without scan, rules_unreadable / rules_missing_unexpectedly).
3. Checkpoint Python API `conn=None` fail-closed boundary (core_pages removal, no page lists,
   list_checkpoints & show_checkpoint, CLI with conn untouched).
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = REPO_ROOT / "LindyAssistant" / "run_lindy.py"
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.checkpoints import list_checkpoints, save_checkpoint, show_checkpoint  # noqa: E402
from lindy_assistant.knowledge import (  # noqa: E402
    DIALOGUE_SOURCE_PAGE,
    KnowledgeItem,
    USER_APPROVAL_NOTE_MARKER,
    build_knowledge_catalog,
    ingest_l2_item,
    recall_active_knowledge_with_budget,
    recall_knowledge_cards_with_budget,
    recall_knowledge_compact_with_budget,
    retract_knowledge_item,
)
from lindy_assistant.paths import resolve_paths  # noqa: E402
from lindy_assistant.scope import ScopeRules, can_distill, classify_page, merge_rules  # noqa: E402
from lindy_assistant.store import open_store  # noqa: E402


def _cli(*args: str) -> tuple[int, dict[str, object]]:
    r = subprocess.run(
        [sys.executable, str(LAUNCHER), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    out = json.loads(r.stdout) if r.stdout.strip().startswith("{") else {"raw": r.stdout}
    return r.returncode, out


def main() -> None:
    checks: dict[str, bool] = {}

    # === 1. AI inference & formal knowledge governance ===
    with tempfile.TemporaryDirectory(prefix="lindy-v0334-gov-") as td:
        r = Path(td)
        data = r / "data"; data.mkdir()
        kdir = data / "knowledge"; kdir.mkdir()
        (data / "rules").mkdir()
        gdir = r / "graph"; (gdir / "pages").mkdir(parents=True)
        p1 = gdir / "pages" / "P1.md"; p1.write_text("- Main note\n", encoding="utf-8")
        p2 = gdir / "pages" / "P2.md"; p2.write_text("- Second note\n", encoding="utf-8")
        fp1 = hashlib.sha256(p1.read_bytes()).hexdigest()[:16]
        fp2 = hashlib.sha256(p2.read_bytes()).hexdigest()[:16]
        gid = "gov34"
        rules_d = {"core_pages": ["P1", "P2"]}
        rules = ScopeRules.from_dict(rules_d)
        (data / "graphs.json").write_text(json.dumps({"default_graph_id": gid, "graphs": [{"graph_id": gid, "name": "G", "aliases": [], "path": str(gdir), "binding_verified": True, "page_count": 2}]}), encoding="utf-8")
        (data / "rules" / f"{gid}.json").write_text(json.dumps(rules_d), encoding="utf-8")

        conn = open_store(data / "state.db")
        try:
            conn.execute("INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)", (gid, "P1", "core", 1, 10, fp1, fp1, "fresh", "complete", None, None))
            conn.execute("INSERT INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)", (gid, "P2", "core", 1, 10, fp2, fp2, "fresh", "complete", None, None))
            conn.commit()

            # 1a. Non-dialogue ai_inference default -> candidate
            ok_nd, id_nd = ingest_l2_item(
                conn, kdir,
                KnowledgeItem(topic="T", title="非对话AI推断", content="推断A", kind="ai_inference", source_graph_id=gid, source_page="P1", source_fingerprint=fp1),
                effective_rules=rules,
            )
            st_nd = conn.execute("SELECT kind, status, revision FROM knowledge_items WHERE knowledge_id=?", (id_nd,)).fetchone()
            # 1b. Dialogue ai_inference default -> candidate
            dlg_fp = "dlg:" + hashlib.sha256("对话AI推断\n推断B".encode("utf-8")).hexdigest()[:16]
            ok_dg, id_dg = ingest_l2_item(
                conn, kdir,
                KnowledgeItem(topic="T", title="对话AI推断", content="推断B", kind="ai_inference", source_graph_id=gid, source_page=DIALOGUE_SOURCE_PAGE, source_fingerprint=dlg_fp, evidence_scope="dialogue_ai_inference"),
                effective_rules=rules,
            )
            st_dg = conn.execute("SELECT kind, status, revision FROM knowledge_items WHERE knowledge_id=?", (id_dg,)).fetchone()
            # 1c. Explicit active on unapproved ai_inference -> rejected
            cnt_before = conn.execute("SELECT COUNT(*) FROM knowledge_items").fetchone()[0]
            ok_ex, err_ex = ingest_l2_item(
                conn, kdir,
                KnowledgeItem(topic="T", title="显式Active推断", content="不可直入正式", kind="ai_inference", status="active", source_graph_id=gid, source_page="P1", source_fingerprint=fp1),
                user_approved=False, effective_rules=rules,
            )
            cnt_after = conn.execute("SELECT COUNT(*) FROM knowledge_items").fetchone()[0]
            # 1d. Candidate -> experience / historical_view without user_approved -> rejected, zero mutation
            ok_c, id_c = ingest_l2_item(
                conn, kdir,
                KnowledgeItem(topic="T", title="普通候选", content="待确认", kind="candidate", source_graph_id=gid, source_page="P1", source_fingerprint=fp1),
                effective_rules=rules,
            )
            ok_ce, err_ce = ingest_l2_item(
                conn, kdir,
                KnowledgeItem(topic="T", title="普通候选", content="升经验", kind="experience", source_graph_id=gid, source_page="P1", source_fingerprint=fp1, knowledge_id=id_c, expected_rev=1),
                user_approved=False, effective_rules=rules,
            )
            ok_ch, err_ch = ingest_l2_item(
                conn, kdir,
                KnowledgeItem(topic="T", title="普通候选", content="升历史观点", kind="historical_view", source_graph_id=gid, source_page="P1", source_fingerprint=fp1, knowledge_id=id_c, expected_rev=1),
                user_approved=False, effective_rules=rules,
            )
            ok_ae, err_ae = ingest_l2_item(
                conn, kdir,
                KnowledgeItem(topic="T", title="非对话AI推断", content="AI升正式", kind="experience", source_graph_id=gid, source_page="P1", source_fingerprint=fp1, knowledge_id=id_nd, expected_rev=1),
                user_approved=False, effective_rules=rules,
            )
            st_c_unchanged = conn.execute("SELECT kind, status, revision FROM knowledge_items WHERE knowledge_id=?", (id_c,)).fetchone()
            st_nd_unchanged = conn.execute("SELECT kind, status, revision FROM knowledge_items WHERE knowledge_id=?", (id_nd,)).fetchone()

            checks["ai_default_candidate_and_reject_silent_promotion"] = (
                ok_nd and st_nd == ("ai_inference", "candidate", 1)
                and ok_dg and st_dg == ("ai_inference", "candidate", 1)
                and not ok_ex and err_ex == "ai_inference_active_requires_explicit_approval" and cnt_before == cnt_after
                and ok_c and not ok_ce and err_ce == "promotion_requires_explicit_user_approval"
                and not ok_ch and err_ch == "promotion_requires_explicit_user_approval"
                and not ok_ae and err_ae == "promotion_requires_explicit_user_approval"
                and st_c_unchanged == ("candidate", "candidate", 1)
                and st_nd_unchanged == ("ai_inference", "candidate", 1)
            )

            # 1e. Spoofed approval marker stripped without user_approved; legal user_approved promotion succeeds
            ok_sp, id_sp = ingest_l2_item(
                conn, kdir,
                KnowledgeItem(topic="T", title="伪造标记", content="想绕过", kind="ai_inference", source_graph_id=gid, source_page="P1", source_fingerprint=fp1, unverified_notes=[USER_APPROVAL_NOTE_MARKER]),
                user_approved=False, effective_rules=rules,
            )
            sp_notes = json.loads(conn.execute("SELECT unverified_notes_json FROM knowledge_items WHERE knowledge_id=?", (id_sp,)).fetchone()[0])
            ok_prom, _ = ingest_l2_item(
                conn, kdir,
                KnowledgeItem(topic="T", title="普通候选", content="用户正式认可", kind="experience", source_graph_id=gid, source_page="P1", source_fingerprint=fp1, knowledge_id=id_c, expected_rev=1),
                user_approved=True, effective_rules=rules,
            )
            ok_exp_rev, _ = ingest_l2_item(
                conn, kdir,
                KnowledgeItem(topic="T", title="普通候选", content="正式条目正常修订", kind="experience", source_graph_id=gid, source_page="P1", source_fingerprint=fp1, knowledge_id=id_c, expected_rev=2),
                user_approved=False, effective_rules=rules,
            )
            ok_ai_prom, _ = ingest_l2_item(
                conn, kdir,
                KnowledgeItem(topic="T", title="非对话AI推断", content="用户认可此推断", kind="ai_inference", status="active", source_graph_id=gid, source_page="P1", source_fingerprint=fp1, knowledge_id=id_nd, expected_rev=1),
                user_approved=True, effective_rules=rules,
            )
            nd_prom_row = conn.execute("SELECT status, revision, unverified_notes_json FROM knowledge_items WHERE knowledge_id=?", (id_nd,)).fetchone()
            # Withdrawn item cannot be resurrected even with user_approved=True
            ok_wd, _ = retract_knowledge_item(conn, kdir, gid, id_sp, 1, reason="test", effective_rules=rules)
            ok_res, err_res = ingest_l2_item(
                conn, kdir,
                KnowledgeItem(topic="T", title="伪造标记", content="想复活", kind="experience", source_graph_id=gid, source_page="P1", source_fingerprint=fp1, knowledge_id=id_sp, expected_rev=2),
                user_approved=True, effective_rules=rules,
            )
            checks["spoof_stripped_legal_promotion_and_no_resurrect"] = (
                ok_sp and USER_APPROVAL_NOTE_MARKER not in sp_notes
                and ok_prom and ok_exp_rev
                and ok_ai_prom and nd_prom_row[0] == "active" and nd_prom_row[1] == 2 and USER_APPROVAL_NOTE_MARKER in json.loads(nd_prom_row[2])
                and ok_wd and not ok_res and err_res == "revise_target_withdrawn"
            )

            # 1f. Legacy historical row (kind=ai_inference, status=active, NO approval marker) -> read-only conservative handling
            leg_id = "aaaaaaaa-0000-4000-8000-000000000099"
            conn.execute(
                "INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (leg_id, gid, "Legacy", "历史未授权推断", "旧版本残留activeAI推断", "ai_inference", "active", "[]", "[]", "2025-01-01T00:00:00+00:00", "old", "old", "2025-01-01T00:00:00+00:00", 1, "", "full", "[]"),
            )
            conn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (leg_id, gid, "P1", "", fp1, "primary"))
            conn.commit()

            p_formal, _ = recall_knowledge_compact_with_budget(conn, gid, query="历史未授权推断", effective_rules=rules, include_candidates=False)
            p_cand, _ = recall_knowledge_compact_with_budget(conn, gid, query="历史未授权推断", effective_rules=rules, candidates_only=True)
            p_both, _ = recall_knowledge_compact_with_budget(conn, gid, query="历史未授权推断", effective_rules=rules, include_candidates=True)
            c_cards, _ = recall_knowledge_cards_with_budget(conn, gid, query="历史未授权推断", effective_rules=rules, include_candidates=True)
            f_full, _ = recall_active_knowledge_with_budget(conn, gid, query="历史未授权推断", effective_rules=rules, include_candidates=False)
            cat_formal = build_knowledge_catalog(conn, gid, effective_rules=rules, include_candidates=False)
            cat_all = build_knowledge_catalog(conn, gid, effective_rules=rules, include_candidates=True)
            row_untouched = conn.execute("SELECT kind, status, unverified_notes_json FROM knowledge_items WHERE knowledge_id=?", (leg_id,)).fetchone()
            checks["legacy_unapproved_ai_read_only_conservative"] = (
                len(p_formal.get("items", [])) == 0
                and len(f_full) == 0
                and len(p_cand.get("candidates", [])) == 1 and p_cand["candidates"][0].get("st") == "legacy_ai"
                and len(p_both.get("items", [])) == 0 and len(p_both.get("candidates", [])) == 1
                and len(c_cards.get("items", [])) == 0 and len(c_cards.get("candidates", [])) == 1 and c_cards["candidates"][0].get("st") == "c"
                and cat_formal["counts"]["total"] == 2  # only approved Experience + approved AI inference
                and cat_all["counts"].get("legacy_unapproved_ai") == 1
                and row_untouched == ("ai_inference", "active", "[]")  # ZERO silent DB mutation!
            )
        finally:
            conn.close()

        # 1g. CLI parity check: non-dialogue --kind ai_inference defaults to candidate
        rc_s, _ = _cli("scan", "--data-root", str(data), "--json")
        _, out_rd = _cli("read", "--page", "P1", "--data-root", str(data), "--json")
        fp_live = str(out_rd.get("fingerprint", ""))
        rc_i, out_i = _cli(
            "ingest", "--topic", "CLI", "--title", "CLI非对话推断", "--content", "默认应为候选",
            "--kind", "ai_inference", "--source-page", "P1", "--source-fp", fp_live,
            "--data-root", str(data), "--json",
        )
        rc_rf, out_rf = _cli("recall", "--formal-only", "--query", "CLI非对话推断", "--data-root", str(data), "--json")
        rc_rc, out_rc = _cli("recall", "--include-candidates", "--query", "CLI非对话推断", "--data-root", str(data), "--json")
        checks["cli_ai_inference_defaults_to_candidate"] = (
            rc_s == 0 and rc_i == 0 and rc_rf == 0 and rc_rc == 0
            and len(out_rf.get("items") or []) == 0
            and len(out_rc.get("candidates") or []) == 1
            and out_rc["candidates"][0]["status"] == "candidate"
        )
        if not checks["cli_ai_inference_defaults_to_candidate"]:
            print("DEBUG_1G:", json.dumps({"rc_s": rc_s, "rc_i": rc_i, "out_i": out_i, "rc_rf": rc_rf, "out_rf": out_rf, "rc_rc": rc_rc, "out_rc": out_rc, "fp_live": fp_live}, ensure_ascii=False))

    # === 2. Sparse reference_pages narrowing & permission matrix ===
    m_ref = merge_rules(
        ScopeRules.from_dict({"core_pages": ["P1", "P2"]}),
        ScopeRules.from_dict({"reference_pages": ["P1"]}),
    )
    m_prog_ref = merge_rules(
        ScopeRules.from_dict({"progressive_pages": ["P1", "P2"]}),
        ScopeRules.from_dict({"reference_pages": ["P1"]}),
    )
    m_cat = merge_rules(
        ScopeRules.from_dict({"core_pages": ["P1"], "progressive_pages": ["P2"]}),
        ScopeRules.from_dict({"catalog_only_pages": ["P1", "P2"]}),
    )
    m_exc = merge_rules(
        ScopeRules.from_dict({"core_pages": ["P1"], "progressive_pages": ["P2"]}),
        ScopeRules.from_dict({"exclude_pages": ["P1"], "exclude_prefixes": ["P2"]}),
    )
    m_mix = merge_rules(
        ScopeRules.from_dict({"core_pages": ["P1", "P2", "P3"]}),
        ScopeRules.from_dict({"core_pages": ["P1", "P2", "P4"], "reference_pages": ["P2"]}),
    )
    checks["sparse_reference_and_narrowing_matrix"] = (
        classify_page("P1", m_ref) == "reference" and not can_distill(classify_page("P1", m_ref))
        and classify_page("P2", m_ref) == "core" and can_distill(classify_page("P2", m_ref))
        and classify_page("P1", m_prog_ref) == "reference" and classify_page("P2", m_prog_ref) == "progressive"
        and classify_page("P1", m_cat) == "catalog_only" and classify_page("P2", m_cat) == "catalog_only"
        and classify_page("P1", m_exc) == "exclude" and classify_page("P2", m_exc) == "exclude"
        and classify_page("P1", m_mix) == "core"
        and classify_page("P2", m_mix) == "reference"
        and classify_page("P3", m_mix) == "catalog_only"
        and classify_page("P4", m_mix) == "catalog_only"  # stale extra cannot escalate!
    )

    # === 3. Checkpoint Python API conn=None fail-closed boundary ===
    with tempfile.TemporaryDirectory(prefix="lindy-v0334-cp-") as td:
        r = Path(td)
        paths = resolve_paths(r / "data", r / "cache")
        paths.data_root.mkdir(parents=True, exist_ok=True)
        paths.knowledge_dir.mkdir(parents=True, exist_ok=True)
        (paths.data_root / "rules").mkdir(parents=True, exist_ok=True)
        kid_dummy = "22222222-2222-4222-8222-222222222222"
        save_checkpoint(paths, task_id="cp1", graph_id="g", goal="secret", topic="T", completed_pages=["P1"], pending_pages=[], next_step="step", knowledge_ids=[kid_dummy], expected_rev=0)
        save_checkpoint(paths, task_id="cp2", graph_id="g", goal="secret2", topic="T", completed_pages=[], pending_pages=[], next_step="step2", knowledge_ids=[kid_dummy], expected_rev=0)

        s1 = show_checkpoint(paths, "cp1", conn=None, effective_rules=ScopeRules.from_dict({"core_pages": ["P2"]}))
        s2 = show_checkpoint(paths, "cp2", conn=None, effective_rules=None)
        ls = list_checkpoints(paths, graph_id="g", conn=None, effective_rules=ScopeRules.from_dict({"core_pages": ["P2"]}))
        checks["checkpoint_conn_none_fail_closed"] = (
            s1 is not None and s1["knowledge_ids"] == [] and s1.get("knowledge_ids_unverified") is True
            and s1.get("restricted_free_text") is True and s1["goal"] == "[restricted_free_text]"
            and s2 is not None and s2["knowledge_ids"] == [] and s2.get("knowledge_ids_unverified") is True
            and s2.get("restricted_free_text") is True and s2["goal"] == "[restricted_free_text]"
            and len(ls) == 2 and all(e.get("restricted_free_text") is True and e["goal"] == "[restricted_free_text]" for e in ls)
        )

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
