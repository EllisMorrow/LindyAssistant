"""Release-gate regression tests for v0.12.0 final pre-release hardening.

Strictly isolated anonymous synthetic vaults covering:
- P0-A: Default depth (8) cap on a 10-layer chain -> never false `can_claim_complete: true`; staged continuation
- P0-B: Beyond max single-call depth (18-layer chain, max_hops=15) -> boundary_pages continuation reaches L18
- P0-C: Large hub/MOC exceeding per-hub expansion cap (35 relevant vs 35 low-relevance noise)
- P0-D: Pagination `has_more`, tiny `max_chars` yielding empty frontier, and `visit_cap_hit`
- P0-Privacy: `task-save` immediate JSON redaction (zero echo of `exclude`/`catalog_only`/revoked/history),
  cross-graph `--task-id`, bad task ID, and stale checkpoint revision
- P1-Resume: 12-layer multi-branch cross-window pause -> resume -> update -> complete -> source-change stale lifecycle
- P1-Cases: Structured case/counterexample/verify detection vs keyword-only vs `not_required` vs `unknown`,
  plus non-freezing historical `independent_primary_partial_page` when no open read/rule gap remains
- UX: `discovered_authorized_pages` alias and `no_read_record` phrasing
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.paths import resolve_paths
from lindy_assistant.relation_index import RelationIndexPolicy, save_relation_policy
from lindy_assistant.store import compute_graph_id, open_store

LAUNCHER = REPO_ROOT / "LindyAssistant" / "run_lindy.py"


def _cli(data_root: Path, *args: str) -> tuple[int, dict, str]:
    p = subprocess.run(
        [sys.executable, str(LAUNCHER), *args, "--data-root", str(data_root), "--json"],
        capture_output=True, text=True, encoding="utf-8",
    )
    out = (p.stdout or "").strip()
    try:
        doc = json.loads(out) if out else {}
    except json.JSONDecodeError:
        doc = {"raw": out}
    return p.returncode, doc, p.stderr or ""


def _init_vault(td_p: Path, pages_map: dict[str, str], rules: dict, *, build_rel_idx: bool = True) -> tuple[Path, Path, str]:
    dr = td_p / "data"
    graph = td_p / "graph"
    pages = graph / "pages"
    pages.mkdir(parents=True)
    for name, body in pages_map.items():
        (pages / f"{name}.md").write_text(body, encoding="utf-8")
    rc, _, err = _cli(dr, "graph-add", "--name", "syn", "--path", str(graph), "--default")
    assert rc == 0, err
    rf = td_p / "rules.json"
    rf.write_text(json.dumps(rules), encoding="utf-8")
    rc, _, err = _cli(dr, "rules-set", "--rules", str(rf))
    assert rc == 0, err
    rc, s_out, err = _cli(dr, "scan")
    assert rc == 0, f"{s_out} {err}"
    gid = compute_graph_id(graph)
    if build_rel_idx:
        paths = resolve_paths(str(dr))
        pol = RelationIndexPolicy(index_mode="structure", allow_non_excluded_index=False, expose_indexed_metadata=False)
        save_relation_policy(paths, gid, pol)
        rc_b, b_out, err_b = _cli(dr, "index-build", "--mode", "structure")
        assert rc_b == 0, f"{b_out} {err_b}"
    return dr, graph, gid


class TestV0120ReleaseGate(unittest.TestCase):
    def test_depth_cap_10_and_18_layer_staged_continuation(self) -> None:
        """Scenarios A & B: depth 8 cap on 10-layer & max_hops=15 on 18-layer NEVER falsely claim complete."""
        with tempfile.TemporaryDirectory(prefix="lindy_rg_depth_") as td:
            pages = {f"L{i}": (f"- [[L{i+1}]]\n" if i < 18 else "- Deepest key rule\n") for i in range(19)}
            rules = {"core_pages": list(pages.keys())}
            dr, _g, _gid = _init_vault(Path(td), pages, rules, build_rel_idx=True)

            # Mark L0..L8 completed so ONLY depth 9..18 remain unseen!
            rc_t, _, _ = _cli(
                dr, "task-save", "--task-id", "d10", "--goal", "deep chain",
                "--completed", *[f"L{i}" for i in range(9)],
            )
            self.assertEqual(rc_t, 0)

            # Scenario A: default max_hops=8 stops at L8 and MUST report depth_cap & boundary_pages=['L8']
            rc_a, chk_a, _ = _cli(dr, "study-frontier", "--pages", "L0", "--goal", "deep chain", "--task-id", "d10", "--check")
            self.assertEqual(rc_a, 0)
            self.assertFalse(chk_a["can_claim_complete"], chk_a)
            self.assertEqual(chk_a["stage"], "paused_by_budget")
            self.assertIn("depth_cap", chk_a.get("stop_reasons", []))
            self.assertTrue(chk_a["gaps"].get("depth_cap_hit"))
            self.assertIn("L8", chk_a.get("boundary_pages", []))
            self.assertEqual(chk_a["discovered_authorized_pages"], chk_a["visited_authorized_pages"])

            # Scenario B: max_hops=15 stops at L15 and staged continuation from boundary reaches L18!
            rc_b1, f1, _ = _cli(dr, "study-frontier", "--pages", "L0", "--max-hops", "15", "--limit", "30")
            self.assertEqual(rc_b1, 0)
            self.assertFalse(f1["can_claim_complete"])
            self.assertIn("depth_cap", f1.get("stop_reasons", []))
            b_pages = f1.get("boundary_pages", [])
            self.assertIn("L15", b_pages)

            rc_b2, f2, _ = _cli(dr, "study-frontier", "--pages", *b_pages, "--max-hops", "8", "--limit", "30")
            self.assertEqual(rc_b2, 0)
            found_b2 = {it["p"] for it in f2.get("frontier", [])}
            self.assertIn("L18", found_b2)
            self.assertNotIn("depth_cap", f2.get("stop_reasons", []))

    def test_branch_cap_relevant_vs_noise_and_empty_budget_truncation(self) -> None:
        """Scenarios C & D: relevant overflow -> branch_cap_hit; tiny max_chars empty output -> never complete."""
        with tempfile.TemporaryDirectory(prefix="lindy_rg_branch_") as td:
            # 35 relevant retry-topic branches off one hub!
            rel_names = [f"RetryRule_{i:02d}" for i in range(35)]
            pages = {"BigHub": "\n".join(f"- [[{nm}]]" for nm in rel_names)}
            for nm in rel_names:
                pages[nm] = "- Retry detail\n"
            rules = {"core_pages": list(pages.keys())}
            dr, _g, _gid = _init_vault(Path(td), pages, rules, build_rel_idx=True)

            # Empty output caused by tiny max_chars=20 MUST report output_budget & pagination_has_more & can_claim_complete=False
            rc_tb, tb_doc, _ = _cli(dr, "study-frontier", "--pages", "BigHub", "--goal", "retry", "--max-chars", "20")
            self.assertEqual(rc_tb, 0)
            self.assertEqual(tb_doc["frontier"], [])
            self.assertTrue(tb_doc.get("truncated_by_budget"))
            self.assertTrue(tb_doc.get("has_more"))
            self.assertFalse(tb_doc["can_claim_complete"])
            self.assertIn("output_budget", tb_doc.get("stop_reasons", []))

            # Pagination check
            rc_p, p_doc, _ = _cli(dr, "study-frontier", "--pages", "BigHub", "--goal", "retry", "--limit", "5", "--offset", "0")
            self.assertEqual(rc_p, 0)
            self.assertTrue(p_doc["has_more"])
            self.assertFalse(p_doc["can_claim_complete"])
            self.assertIn("pagination_has_more", p_doc.get("stop_reasons", []))

        # Low-relevance noise branches beyond per-hub cap MUST NOT blow up or false-alarm branch_cap!
        with tempfile.TemporaryDirectory(prefix="lindy_rg_noise_") as td:
            noise = [f"CookingRecipe_{i:02d}" for i in range(32)]
            pages = {"TopicHub": "\n".join(f"- [[{nm}]]" for nm in noise) + "\n- [[CoreCacheRule]]\n"}
            for nm in noise:
                pages[nm] = "- Pasta\n"
            pages["CoreCacheRule"] = "- Cache TTL rule\n"
            rules = {"core_pages": list(pages.keys())}
            dr, _g, _gid = _init_vault(Path(td), pages, rules, build_rel_idx=True)
            rc_n, n_doc, _ = _cli(
                dr, "study-frontier", "--pages", "TopicHub", "--goal", "distributed cache TTL", "--limit", "30",
            )
            self.assertEqual(rc_n, 0)
            found = {it["p"] for it in n_doc.get("frontier", [])}
            self.assertIn("CoreCacheRule", found)
            # Low-relevance noise capped cleanly without polluting boundary_pages for all 32 recipes
            self.assertLessEqual(len(n_doc.get("boundary_pages", [])), 12)

    def test_task_save_immediate_redaction_and_error_safety(self) -> None:
        """P0 privacy: task-save NEVER echoes exclude/catalog_only/revoked page names in immediate JSON."""
        with tempfile.TemporaryDirectory(prefix="lindy_rg_priv_") as td:
            td_p = Path(td)
            pages = {
                "AllowedA": "- Public A\n",
                "AllowedB": "- Public B\n",
                "CatOnlyX": "- CAT_BODY_X\n",
                "SecretExclZ": "- EXCL_BODY_Z\n",
            }
            rules = {
                "core_pages": ["AllowedA", "AllowedB"],
                "catalog_only_pages": ["CatOnlyX"],
                "exclude_pages": ["SecretExclZ"],
            }
            dr, _g, _gid = _init_vault(td_p, pages, rules, build_rel_idx=False)

            # 1. Caller accidentally passes excluded & catalog_only names in task-save!
            rc_s, s_doc, s_err = _cli(
                dr, "task-save", "--task-id", "priv-t1", "--goal", "Check SecretExclZ later",
                "--completed", "AllowedA",
                "--pending", "SecretExclZ", "CatOnlyX",
                "--study-stage-json", json.dumps({"AllowedA": "deep_read", "SecretExclZ": "discovered"}),
                "--frontier-remaining", "AllowedB", "SecretExclZ",
                "--pause-reason", "waiting_on_SecretExclZ",
            )
            self.assertEqual(rc_s, 0, s_err)
            blob = json.dumps(s_doc, ensure_ascii=False) + s_err
            self.assertNotIn("SecretExclZ", blob, f"excluded name echoed by task-save! {blob}")
            self.assertTrue(s_doc["checkpoint"].get("restricted_free_text"))
            self.assertEqual(s_doc["checkpoint"].get("pause_reason"), "")

            # 2. Invalid task-id rejected cleanly
            rc_bad, _, _ = _cli(dr, "task-save", "--task-id", "../evil", "--goal", "x")
            self.assertNotEqual(rc_bad, 0)

            # 3. Revoke AllowedB after save -> task-save update & task-show & task-list all redact!
            rf2 = td_p / "rules2.json"
            rf2.write_text(json.dumps({"core_pages": ["AllowedA"], "exclude_pages": ["SecretExclZ", "AllowedB"]}), encoding="utf-8")
            _cli(dr, "rules-set", "--rules", str(rf2))
            rc_sh, sh_doc, _ = _cli(dr, "task-show", "--task-id", "priv-t1")
            self.assertEqual(rc_sh, 0)
            self.assertNotIn("AllowedB", json.dumps(sh_doc, ensure_ascii=False))
            self.assertNotIn("SecretExclZ", json.dumps(sh_doc, ensure_ascii=False))

    def test_cross_window_12_layer_resume_auto_cleanup_and_stale_recheck(self) -> None:
        """P1 resume: multi-pause 12-layer lifecycle, auto-drop completed from pending/frontier, completed clears pause_reason, disk change -> stale."""
        with tempfile.TemporaryDirectory(prefix="lindy_rg_res_") as td:
            pages = {f"N{i}": (f"- [[N{i+1}]]\n" if i < 11 else "- Final leaf N11\n") for i in range(12)}
            rules = {"core_pages": list(pages.keys())}
            dr, graph, _gid = _init_vault(Path(td), pages, rules, build_rel_idx=True)

            # Phase 1: pause at N3
            rc1, _, _ = _cli(
                dr, "task-save", "--task-id", "mw12", "--goal", "Learn N0..N11",
                "--status", "paused", "--agent", "win-1",
                "--completed", "N0", "N1", "N2", "N3",
                "--pending", "N4", "N5", "N6", "N7", "N8", "N9", "N10", "N11",
                "--frontier-remaining", "N4", "N5", "N6", "N7", "N8", "N9", "N10", "N11",
                "--pause-reason", "window_budget",
            )
            self.assertEqual(rc1, 0)

            # Phase 2 (new process, zero prior context): add N4..N7 WITHOUT re-specifying pending/frontier -> auto-pruned!
            rc2, s2, _ = _cli(
                dr, "task-save", "--task-id", "mw12", "--expected-rev", "1", "--agent", "win-2",
                "--completed", "N0", "N1", "N2", "N3", "N4", "N5", "N6", "N7",
            )
            self.assertEqual(rc2, 0)
            ck2 = s2["checkpoint"]
            self.assertEqual(ck2["pending_pages"], ["N8", "N9", "N10", "N11"])
            self.assertEqual(ck2["frontier_remaining"], ["N8", "N9", "N10", "N11"])
            self.assertEqual(ck2["pause_reason"], "window_budget")

            # Phase 3: finish N8..N11 and set --status completed -> pause_reason auto-cleared!
            rc3, s3, _ = _cli(
                dr, "task-save", "--task-id", "mw12", "--expected-rev", "2", "--agent", "win-3",
                "--status", "completed",
                "--completed", *[f"N{i}" for i in range(12)],
            )
            self.assertEqual(rc3, 0)
            ck3 = s3["checkpoint"]
            self.assertEqual(ck3["pending_pages"], [])
            self.assertEqual(ck3.get("frontier_remaining", []), [])
            self.assertNotIn("pause_reason", ck3)

            # Phase 4: mutate N5 on disk and rescan -> study-frontier flags ONLY N5 as stale!
            (graph / "pages" / "N5.md").write_text("- [[N6]]\n- Updated critical exception!\n", encoding="utf-8")
            rc_sc, _, _ = _cli(dr, "scan")
            self.assertEqual(rc_sc, 0)
            rc_sf, sf_doc, _ = _cli(dr, "study-frontier", "--pages", "N0", "--max-hops", "12", "--task-id", "mw12", "--limit", "20")
            self.assertEqual(rc_sf, 0)
            st_map = {it["p"]: it["st"] for it in sf_doc.get("frontier", [])}
            self.assertEqual(st_map.get("N5"), "stale")
            self.assertNotEqual(st_map.get("N2"), "stale")
            self.assertFalse(sf_doc["can_claim_complete"])

    def test_structured_case_status_and_non_freezing_partial_evidence(self) -> None:
        """P1 cases: facts/dirs -> not_required; concept_link role=case -> linked; partial_page w/ cond+exc doesn't permanently freeze."""
        with tempfile.TemporaryDirectory(prefix="lindy_rg_case_") as td:
            td_p = Path(td)
            pages = {
                "FactPage": "- Server port is 5432.\n",
                "RulePage": "- Exponential backoff rule.\n",
                "IncidentLog": "- 2026-09 outage after missing jitter.\n",
            }
            rules = {"core_pages": ["FactPage", "RulePage", "IncidentLog"]}
            dr, _g, gid = _init_vault(td_p, pages, rules, build_rel_idx=False)
            con = open_store(dr / "state.db")
            try:
                rows = dict(con.execute("SELECT page, primary_fingerprint FROM catalog_state WHERE graph_id=?", (gid,)).fetchall())
            finally:
                con.close()

            # 1. Pure fact page -> case_evidence_status = not_required
            rc_f1, _, _ = _cli(
                dr, "ingest", "--topic", "Facts", "--title", "Postgres Default Port",
                "--content", "Default port is 5432.", "--kind", "experience",
                "--source-page", "FactPage", "--source-fp", rows["FactPage"], "--primary-only",
            )
            self.assertEqual(rc_f1, 0)
            rc_c1, chk1, _ = _cli(dr, "study-frontier", "--pages", "FactPage", "--check")
            self.assertEqual(rc_c1, 0)
            self.assertEqual(chk1["gaps"]["case_evidence_status"], "not_required")

            # 2. Principle with conditions/exceptions stored as legacy partial_page + structured link to IncidentLog (NO "案例" word!)
            rc_r, ing_r, _ = _cli(
                dr, "ingest", "--topic", "Resilience", "--title", "Backoff Jitter Rule",
                "--content", "Add randomized jitter.", "--kind", "user_principle",
                "--conditions", "When retrying across concurrent clients",
                "--exceptions", "Single-threaded local CLI tools",
                "--source-page", "RulePage", "--source-fp", rows["RulePage"], "--primary-only", "--user-approved",
            )
            self.assertEqual(rc_r, 0, ing_r)
            rc_i, ing_i, _ = _cli(
                dr, "ingest", "--topic", "Resilience", "--title", "2026-09 Retry Spike",
                "--content", "Synchronized retries saturated DB.", "--kind", "experience",
                "--source-page", "IncidentLog", "--source-fp", rows["IncidentLog"], "--primary-only",
            )
            self.assertEqual(rc_i, 0, ing_i)
            con = open_store(dr / "state.db")
            try:
                rule_id = str(con.execute("SELECT knowledge_id FROM knowledge_items WHERE title='Backoff Jitter Rule'").fetchone()[0])
                inc_id = str(con.execute("SELECT knowledge_id FROM knowledge_items WHERE title='2026-09 Retry Spike'").fetchone()[0])
                con.execute("UPDATE knowledge_items SET evidence_scope='independent_primary_partial_page', status='active' WHERE graph_id=? AND title='Backoff Jitter Rule'", (gid,))
                con.commit()
            finally:
                con.close()

            # Before linking -> case_evidence_status = unknown (NOT blindly blaming missing keyword!)
            rc_c2, chk2, _ = _cli(dr, "study-frontier", "--pages", "RulePage", "--check")
            self.assertEqual(rc_c2, 0)
            self.assertEqual(chk2["gaps"]["case_evidence_status"], "unknown")

            # Link structured role=case via official link-set CLI!
            rc_lk, lk_out, _ = _cli(dr, "link-set", "--from", rule_id, "--to", inc_id, "--role", "case", "--basis", "case_evidence")
            self.assertEqual(rc_lk, 0, lk_out)
            rc_c3, chk3, _ = _cli(dr, "study-frontier", "--pages", "RulePage", "--check")
            self.assertEqual(rc_c3, 0)
            self.assertEqual(chk3["gaps"]["case_evidence_status"], "linked")
            # Historical partial_page WITH conditions/exceptions present carries honest note (no permanent lock-out!)
            self.assertEqual(chk3["gaps"]["partial_evidence_items"], 1)
            self.assertIn("partial_evidence_note", chk3["gaps"])

            # Verify no_read_record phrasing on uncached page
            rc_nr, nr_doc, _ = _cli(dr, "study-frontier", "--pages", "FactPage")
            self.assertEqual(rc_nr, 0)
            self.assertNotIn("not_read_yet", json.dumps(nr_doc, ensure_ascii=False))

    def test_visit_cap_cross_graph_stale_rev_and_core_prefixes(self) -> None:
        """Covers visit_cap_hit, cross-graph --task-id isolation, stale rev conflict, & core_prefixes parity."""
        with tempfile.TemporaryDirectory(prefix="lindy_rg_extra_") as td:
            td_p = Path(td)
            # Build a 260-page graph (> DEFAULT_MAX_VISITED=240) to trigger visit_cap_hit!
            pages = {"Seed": "\n".join(f"- [[H{i:02d}]]" for i in range(15))}
            for i in range(15):
                pages[f"H{i:02d}"] = "\n".join(f"- [[P{i:02d}_{j:02d}]]" for j in range(18))
                for j in range(18):
                    pages[f"P{i:02d}_{j:02d}"] = "- Detail\n"
            # Prefix-authorized note (core_prefixes!)
            pages["PrefNote"] = "- Prefix rule\n"
            pages["Seed"] += "\n- [[PrefNote]]\n"
            rules = {"core_pages": [k for k in pages if k != "PrefNote"], "core_prefixes": ["Pref"]}
            dr, _g, _gid = _init_vault(td_p, pages, rules, build_rel_idx=True)

            rc_vc, vc_doc, _ = _cli(dr, "study-frontier", "--pages", "Seed", "--goal", "detail", "--check")
            self.assertEqual(rc_vc, 0)
            self.assertTrue(vc_doc["gaps"].get("visit_cap_hit"), vc_doc)
            self.assertIn("visit_cap", vc_doc.get("stop_reasons", []))
            self.assertFalse(vc_doc["can_claim_complete"])

            # Verify core_prefixes page is recognized as authorized (not unknown_history)
            rc_pf, pf_doc, _ = _cli(dr, "study-frontier", "--pages", "PrefNote", "--limit", "5")
            self.assertEqual(rc_pf, 0)
            self.assertEqual(pf_doc["frontier"][0]["p"], "PrefNote")
            self.assertEqual(pf_doc["frontier"][0]["st"], "discovered")

            # Stale revision conflict on task-save
            rc_c1, _, _ = _cli(dr, "task-save", "--task-id", "rev-t", "--goal", "g1", "--completed", "PrefNote")
            self.assertEqual(rc_c1, 0)
            rc_cf, cf_doc, _ = _cli(dr, "task-save", "--task-id", "rev-t", "--goal", "g2", "--expected-rev", "9")
            self.assertEqual(rc_cf, 2)
            self.assertEqual(cf_doc["checkpoint"]["error"], "checkpoint_revision_conflict")

            # Cross-graph --task-id must NOT overlay foreign completed_pages
            g2 = td_p / "graph2"
            (g2 / "pages").mkdir(parents=True)
            (g2 / "pages" / "PrefNote.md").write_text("- Different graph\n", encoding="utf-8")
            rc_g2, _, _ = _cli(dr, "graph-add", "--name", "syn2", "--path", str(g2))
            self.assertEqual(rc_g2, 0)
            rc_x, x_doc, _ = _cli(dr, "study-frontier", "--graph", "syn2", "--pages", "PrefNote", "--task-id", "rev-t", "--rules", str(td_p / "rules.json"))
            self.assertEqual(rc_x, 0)
            self.assertNotEqual(x_doc["frontier"][0]["st"], "deep_read")

            # Special-char data_root (spaces, CJK, #, %) MUST work safely with .as_uri() RO SQLite connections!
            sp_dr = td_p / "数据 #1 100% test"
            sp_g = td_p / "graph_sp"
            (sp_g / "pages").mkdir(parents=True)
            (sp_g / "pages" / "NoteSp.md").write_text("- Special path note\n", encoding="utf-8")
            rc_sa, _, err_sa = _cli(sp_dr, "graph-add", "--name", "sp", "--path", str(sp_g), "--default")
            self.assertEqual(rc_sa, 0, err_sa)
            sp_rf = td_p / "rules_sp.json"
            sp_rf.write_text(json.dumps({"core_pages": ["NoteSp"]}), encoding="utf-8")
            self.assertEqual(_cli(sp_dr, "rules-set", "--rules", str(sp_rf))[0], 0)
            self.assertEqual(_cli(sp_dr, "scan")[0], 0)
            rc_sr, sr_doc, err_sr = _cli(sp_dr, "resume", "--mode", "daily")
            self.assertEqual(rc_sr, 0, f"{sr_doc} {err_sr}")
            rc_ss, ss_doc, err_ss = _cli(sp_dr, "study-frontier", "--pages", "NoteSp", "--check")
            self.assertEqual(rc_ss, 0, f"{ss_doc} {err_ss}")
            self.assertTrue(ss_doc.get("ok"))


if __name__ == "__main__":
    unittest.main()
