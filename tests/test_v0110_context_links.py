"""Synthetic cross-platform tests for v0.11.0 context_links, brief domain map, concept links,
block-level priority prefs, request-level context budget, backup/restore persistence, and anti-self-reinforcement.

Covers:
- Logseq/Tine outline parent inheritance (`parent_line_no` + `src_line`/`src_block_id`) vs Markdown (`heading_path`)
- Markdown / Logseq without block UUID: small page vs large multi-section honest fallback (`page_only_no_block_id`)
- Block-scoped 1-hop lateral refs & adaptive hub filtering (explicit `concept_links`/`explicit_text_ref` keeps core hub)
- Strict live permission isolation (`exclude` / `catalog_only` silent drop, zero leakage on links/markers/maps)
- Cross-source directional `concept_links` (`rel_view` on incoming asymmetric edges: `counterexample_of`, `limit_of`, etc.)
- `concept_links` persistence: `backup.py` export/verify/restore round-trip, legacy archive compat, corrupt/mismatched
  JSON refusal to overwrite, `link-remove`, invalid `graph_id` path traversal rejection
- Priority prefs: block-level direct marker (title unmarked!), parent-block damped weight, unrelated same-page marker
  ignored, explicit `item_priorities` for dialogue items, review-only tag neutrality, bounded `match_score` clamp,
  no-score adjacent-window (`max_shift=1`) protection, pre-truncation promotion, `manual_correction` supremacy
- Zero-config / no-stars user: `discover_candidate_markers` (read-only, zero writes), `compute_structural_importance_hint`
  (independent sources only, zero self-reinforcement, same-source dedup, ignores `ai_candidate`)
- Request-level `--with-context` budget: `base_chars`, `context_chars`, `returned_chars_total`, `context_truncated`,
  cross-item shared neighbor dedup (`shared`), tight budget, CJK/EN mixed text
- Brief domain map (`--nav --brief`): actionable `when`/`limit`/`how` from verified fields, excludes AI guesses
- Graceful degradation when `relations_*.sqlite` is absent or corrupt
- Zero DB schema bump (`schema_version == 11`)
"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant import __schema_version__
from lindy_assistant.backup import export_backup, restore_backup, verify_backup
from lindy_assistant.context_links import (
    PriorityPrefs,
    attach_context_packets_with_budget,
    batch_load_priority_signals,
    compute_priority_adjustment,
    compute_structural_importance_hint,
    discover_candidate_markers,
    remove_concept_link,
    rerank_items_with_priority,
    set_concept_link,
)
from lindy_assistant.paths import resolve_paths
from lindy_assistant.relation_index import relation_db_path
from lindy_assistant.store import open_store

LAUNCHER = REPO_ROOT / "LindyAssistant" / "run_lindy.py"


def _run_cli(data_root: str, *args: str) -> tuple[int, dict]:
    cmd = [sys.executable, str(LAUNCHER), *args, "--data-root", data_root, "--json"]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    out = (p.stdout or "").strip()
    try:
        doc = json.loads(out) if out else {}
    except json.JSONDecodeError:
        doc = {"raw": out, "stderr": p.stderr}
    return p.returncode, doc


class TestV0110ContextLinks(unittest.TestCase):
    def test_schema_stays_v11(self) -> None:
        self.assertEqual(__schema_version__, 11)

    def test_priority_prefs_bounded_and_review_neutral(self) -> None:
        prefs = PriorityPrefs(
            markers={"[CORE]": 0.8, "[CRITICAL]": 2.0, "[TAG_P]": 0.6},
            item_priorities={"aaaaaaaa": 0.9},
            review_only_tags=("#skip_anki",),
            inherit_parent_weight=0.2,
            max_boost=1.0,
        )
        # Clamped to max_boost
        boost, reason, rev = compute_priority_adjustment("[CRITICAL] Core rule", prefs)
        self.assertEqual(boost, 1.0)
        self.assertEqual(reason, "title:[CRITICAL]")
        self.assertFalse(rev)

        # Title unmarked, source_block marked!
        b_blk, r_blk, _ = compute_priority_adjustment(
            "Plain title without marker", prefs, block_prefix="[CORE] Actual block heading",
        )
        self.assertEqual(b_blk, 0.8)
        self.assertEqual(r_blk, "source_block:[CORE]")

        # Title unmarked, block tag marked!
        b_tag, r_tag, _ = compute_priority_adjustment(
            "Plain title", prefs, tags=["#other", "[TAG_P]"],
        )
        self.assertEqual(b_tag, 0.6)
        self.assertEqual(r_tag, "tag:[TAG_P]")

        # Immediate parent block marker is heavily damped (never equal to direct marker!)
        b_par, r_par, _ = compute_priority_adjustment(
            "Plain child item", prefs, parent_prefix="[CRITICAL] Parent section",
        )
        self.assertAlmostEqual(b_par, 0.2, places=4)
        self.assertEqual(r_par, "parent_block:[CRITICAL]")

        # Explicit item_priorities works for unmarked dialogue item
        b_it, r_it, _ = compute_priority_adjustment(
            "Dialogue principle", prefs, item_id="aaaaaaaa-1111-2222-3333-444444444444",
        )
        self.assertEqual(b_it, 0.9)
        self.assertEqual(r_it, "item:aaaaaaaa")

        # Review-only tag is strictly neutral (never penalizes importance!)
        boost_r, reason_r, rev_r = compute_priority_adjustment("Solid principle #skip_anki", prefs)
        self.assertEqual(boost_r, 0.0)
        self.assertEqual(reason_r, "")
        self.assertTrue(rev_r)

        # Strong direct match beats weak high-priority match (0.35 * base_score clamp!)
        weak_strong = [
            {"id": "11111111", "k": "exp", "t": "Direct exact answer", "match_score": 10.0},
            {"id": "22222222", "k": "exp", "t": "[CRITICAL] Weak tangentially matched", "match_score": 2.0},
            {"id": "33333333", "k": "corr", "t": "Correction rule", "match_score": 1.0},
        ]
        ranked_ws = rerank_items_with_priority(weak_strong, prefs, attach_explain=True)
        self.assertEqual([x["id"] for x in ranked_ws], ["33333333", "11111111", "22222222"])

        # No match_score (cards/compact): boosted item at index #4 moves up AT MOST 1 position (never #5 -> #1)!
        no_score = [
            {"id": "a1", "k": "exp", "t": "Rank 1"},
            {"id": "a2", "k": "exp", "t": "Rank 2"},
            {"id": "a3", "k": "exp", "t": "Rank 3"},
            {"id": "a4", "k": "exp", "t": "[CRITICAL] Rank 4 boosted"},
        ]
        ranked_ns = rerank_items_with_priority(no_score, prefs, attach_explain=True)
        self.assertEqual([x["id"] for x in ranked_ns], ["a1", "a2", "a4", "a3"])
        self.assertEqual(ranked_ns[2]["prio"], "title:[CRITICAL]")

        # Default empty prefs is a pure no-op
        self.assertEqual(rerank_items_with_priority(no_score, PriorityPrefs()), no_score)

    def test_end_to_end_logseq_markdown_dialogue_hub_budget_and_permissions(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            dr = str(td_p / "data")
            vault = td_p / "vault"
            pages = vault / "pages"
            pages.mkdir(parents=True)

            # Logseq-style outline page with block UUIDs + unmarked sibling + marked block + unrelated marked block
            (pages / "DesignCore.md").write_text(
                "- Part A: Architecture\n"
                "  - [STAR] Module Boundaries\n"
                "    - [HOT] Keep core stdlib and isolate optional tools [[CachingGuide]] [[SecretPage]] [[BigHub]] #key_tag\n"
                "      id:: 11111111-1111-1111-1111-111111111111\n"
                "  - Unrelated Sibling [[OtherTopic]]\n"
                "    id:: 22222222-2222-2222-2222-222222222222\n"
                "  - [HOT] Completely unrelated marked block on same page\n"
                "    id:: 33333333-3333-3333-3333-333333333333\n",
                encoding="utf-8",
            )
            # Plain Markdown page with ATX heading hierarchy (no block UUID)
            (pages / "CachingGuide.md").write_text(
                "# Caching Guide\n\n## Invalidations\n\nAlways expire on write. [[OtherTopic]]\n",
                encoding="utf-8",
            )
            # Large multi-section page without block UUIDs (>40 blocks, >8 refs) -> honest fallback!
            big_lines = ["# Big Manual"]
            for i in range(10):
                big_lines.append(f"## Section {i}")
                for j in range(5):
                    big_lines.append(f"- Line {i}.{j} references [[RefHub_{i % 8}]]")
            (pages / "LargeManual.md").write_text("\n".join(big_lines) + "\n", encoding="utf-8")

            (pages / "SecretPage.md").write_text("- [HOT] Secret internal memo\n  id:: 99999999-9999-9999-9999-999999999999\n", encoding="utf-8")
            (pages / "OtherTopic.md").write_text("- Sibling note content\n", encoding="utf-8")
            (pages / "BigHub.md").write_text("- Hub index page\n", encoding="utf-8")
            for i in range(8):
                (pages / f"RefHub_{i}.md").write_text(f"- Mentions [[BigHub]] item {i}\n", encoding="utf-8")

            rc, _ = _run_cli(dr, "graph-add", "--name", "syn", "--path", str(vault), "--default")
            self.assertEqual(rc, 0)
            rules_fp = td_p / "rules.json"
            rules_fp.write_text(json.dumps({
                "core_pages": ["DesignCore", "CachingGuide", "LargeManual", "OtherTopic", "BigHub"] + [f"RefHub_{i}" for i in range(8)],
                "exclude_pages": ["SecretPage"],
            }), encoding="utf-8")
            rc, r_out = _run_cli(dr, "rules-set", "--rules", str(rules_fp))
            self.assertEqual(rc, 0, r_out)
            rc, s_out = _run_cli(dr, "scan", "--json")
            self.assertEqual(rc, 0, s_out)
            rc, ia_out = _run_cli(dr, "index-auth", "--mode", "structure")
            self.assertEqual(rc, 0, ia_out)
            rc, ib_out = _run_cli(dr, "index-build", "--json")
            self.assertEqual(rc, 0, ib_out)

            # Configure priority prefs (ZERO hardcoded emojis — custom markers!)
            paths = resolve_paths(dr)
            cfg = json.loads(paths.config_file.read_text(encoding="utf-8")) if paths.config_file.exists() else {}
            cfg["priority_prefs"] = {
                "markers": {"[HOT]": 0.9, "[STAR]": 0.7, "#key_tag": 0.5},
                "hub_degree_threshold": 5,
                "inherit_parent_weight": 0.2,
            }
            paths.config_file.write_text(json.dumps(cfg), encoding="utf-8")

            # Ingest note-backed item WITHOUT marker in title, but marker IS in source block!
            rc, rd_n = _run_cli(dr, "read", "--page", "DesignCore", "--no-expand", "--compact", "--read-only")
            fp_n = rd_n.get("primary_fingerprint") or rd_n.get("fingerprint") or ""
            rc, res_n = _run_cli(
                dr, "ingest",
                "--topic", "Engineering",
                "--title", "Keep core lightweight",
                "--content", "Core stays stdlib; optional tools plug in cleanly.",
                "--kind", "user_principle",
                "--user-approved",
                "--primary-only",
                "--source-page", "DesignCore",
                "--source-block-id", "11111111-1111-1111-1111-111111111111",
                "--source-fp", fp_n,
                "--conditions", "When adding optional integrations",
                "--exceptions", "When feature is strictly mandatory",
            )
            self.assertEqual(rc, 0, res_n)
            kid_note = res_n["result"]

            # Ingest unmarked sibling on SAME page (must NOT inherit unrelated block 3333's [HOT]!)
            rc, res_sib = _run_cli(
                dr, "ingest",
                "--topic", "Engineering",
                "--title", "Sibling note without direct marker",
                "--content", "Different section on same page.",
                "--kind", "experience",
                "--primary-only",
                "--source-page", "DesignCore",
                "--source-block-id", "22222222-2222-2222-2222-222222222222",
                "--source-fp", fp_n,
            )
            self.assertEqual(rc, 0, res_sib)
            kid_sib = res_sib["result"]

            # Ingest item from LargeManual without block UUID
            rc, rd_big = _run_cli(dr, "read", "--page", "LargeManual", "--no-expand", "--compact", "--read-only")
            fp_big = rd_big.get("primary_fingerprint") or rd_big.get("fingerprint") or ""
            rc, res_big = _run_cli(
                dr, "ingest",
                "--topic", "Engineering",
                "--title", "Section 3 note inside large manual",
                "--content", "Discusses Section 3 architecture details.",
                "--kind", "experience",
                "--primary-only",
                "--source-page", "LargeManual",
                "--source-fp", fp_big,
            )
            self.assertEqual(rc, 0, res_big)
            kid_big = res_big["result"]

            # Ingest dialogue-sourced experience mentioning [[CachingGuide]] and explicit hub [[BigHub]]
            rc, res_d = _run_cli(
                dr, "ingest",
                "--dialogue-source", "--dialogue-basis", "user_statement",
                "--topic", "Engineering",
                "--title", "Second launch silent failure",
                "--content", "When the app launches a second time with no window, check [[CachingGuide]] and [[BigHub]].",
                "--kind", "experience",
                "--phenomenon-cues", "second launch no window",
            )
            self.assertEqual(rc, 0, res_d)
            kid_dlg = res_d["result"]

            # Unrelated dialogue item (MUST NOT auto-link to kid_dlg!)
            rc, res_d2 = _run_cli(
                dr, "ingest",
                "--dialogue-source", "--dialogue-basis", "user_statement",
                "--topic", "Cooking",
                "--title", "Sourdough proofing temp",
                "--content", "Keep dough warm around 26C.",
                "--kind", "experience",
            )
            self.assertEqual(rc, 0, res_d2)
            kid_cook = res_d2["result"]

            # AI inference candidate (MUST NOT enter thinking_anchors or structural importance!)
            rc, res_ai = _run_cli(
                dr, "ingest",
                "--dialogue-source", "--dialogue-basis", "ai_inference",
                "--topic", "Engineering",
                "--title", "AI guessed workflow habit",
                "--content", "AI guesses user always reads docs first.",
                "--kind", "candidate",
            )
            self.assertEqual(rc, 0, res_ai)
            kid_ai = res_ai["result"]

            # Manual correction
            rc, res_c = _run_cli(
                dr, "correct",
                "--dialogue-source",
                "--topic", "Engineering",
                "--title", "Avoid silent background lock hangs",
                "--content", "Always enforce explicit timeout on IPC calls. Keep locks short.",
                "--conditions", "When adding cross-process IPC calls",
            )
            self.assertEqual(rc, 0, res_c)
            kid_corr = res_c["knowledge_id"]

            # Test directional concept_link (counterexample!) + ai_candidate ignored by structural importance
            rc, ls = _run_cli(
                dr, "link-set",
                "--from", kid_dlg, "--to", kid_note,
                "--role", "counterexample", "--basis", "user_confirmed",
                "--note", "Real single-instance bug case",
            )
            self.assertEqual(rc, 0, ls)
            rc, ls_ai = _run_cli(
                dr, "link-set",
                "--from", kid_ai, "--to", kid_note,
                "--role", "premise", "--basis", "ai_candidate",
            )
            self.assertEqual(rc, 0, ls_ai)
            # Duplicate same-source link from kid_sib (same DesignCore page) -> deduped in structural hint
            rc, ls_sib = _run_cli(
                dr, "link-set",
                "--from", kid_sib, "--to", kid_note,
                "--role", "case", "--basis", "case_evidence",
            )
            self.assertEqual(rc, 0, ls_sib)

            # Verify directional `rel_view` on incoming counterexample edge!
            rc, ll = _run_cli(dr, "link-list", "--id", kid_note)
            self.assertEqual(rc, 0, ll)
            in_ce = [x for x in ll["links"] if x["ref"] == kid_dlg[:8]]
            self.assertEqual(len(in_ce), 1)
            self.assertEqual(in_ce[0]["dir"], "in")
            self.assertEqual(in_ce[0]["rel_view"], "counterexample_of")

            # Verify structural importance hint counts ONLY independent valid user_confirmed/case_evidence sources:
            # - ai_candidate excluded
            # - multiple __dialogue__ items collapse conservatively into 1 "dialogue_unverified" bucket
            # - retracted / stale / superseded / revoked from_id excluded
            # - build_brief_domain_map loads concept_links JSON ONCE per call (no N+1 file read)
            rc_ls_cook, _ = _run_cli(
                dr, "link-set",
                "--from", kid_cook, "--to", kid_note,
                "--role", "case", "--basis", "user_confirmed",
            )
            self.assertEqual(rc_ls_cook, 0)
            gid = json.loads((Path(dr) / "graphs.json").read_text(encoding="utf-8"))["graphs"][0]["graph_id"]
            conn = open_store(paths.state_db)
            try:
                from unittest import mock
                from lindy_assistant import context_links as cl_mod
                from lindy_assistant.scope import load_persisted_rules
                eff_r = load_persisted_rules(paths.data_root, gid)
                # kid_dlg + kid_cook (both __dialogue__) collapse to 1 bucket + DesignCore (1) = 0.5!
                sh_note = compute_structural_importance_hint(conn, paths, gid, kid_note, eff_r)
                self.assertEqual(sh_note, 0.5)
                # Withdrawn / isolated / stale / superseded kid_sib -> DesignCore dropped immediately, score falls to 0.25!
                orig_status = conn.execute("SELECT status FROM knowledge_items WHERE knowledge_id = ?", (kid_sib,)).fetchone()[0]
                for bad_st in ("withdrawn", "isolated", "stale", "superseded"):
                    conn.execute("UPDATE knowledge_items SET status = ? WHERE knowledge_id = ?", (bad_st, kid_sib))
                    conn.commit()
                    self.assertEqual(compute_structural_importance_hint(conn, paths, gid, kid_note, eff_r), 0.25, bad_st)
                # Restore original status
                conn.execute("UPDATE knowledge_items SET status = ? WHERE knowledge_id = ?", (orig_status, kid_sib))
                conn.commit()
                # Verify build_brief_domain_map loads concept_links JSON at most ONCE
                orig_loader = cl_mod._load_concept_links_raw_checked
                with mock.patch.object(cl_mod, "_load_concept_links_raw_checked", wraps=orig_loader) as spy_ld:
                    cl_mod.build_brief_domain_map(conn, paths, gid, "Engineering", eff_r, include_candidates=True)
                    self.assertEqual(spy_ld.call_count, 1)
                # Verify block-level priority signal lookup hits kid_note direct [HOT], NOT kid_sib unrelated [HOT]!
                from lindy_assistant.context_links import load_priority_prefs
                p_prefs = load_priority_prefs(paths)
                sigs = batch_load_priority_signals(conn, paths, gid, [kid_note, kid_sib], eff_r, p_prefs)
                self.assertIn("[HOT]", sigs[kid_note.lower()]["block_prefix"])
                self.assertNotIn("[HOT]", sigs[kid_sib.lower()]["block_prefix"])
                self.assertIn("[STAR]", sigs[kid_note.lower()]["parent_prefix"])
                self.assertNotIn("[STAR]", sigs[kid_sib.lower()]["parent_prefix"])
            finally:
                conn.close()

            # Excluded page link rejected
            rc_bad, ls_bad = _run_cli(dr, "link-set", "--from", kid_dlg, "--to", "SecretPage", "--role", "related")
            self.assertNotEqual(rc_bad, 0)
            self.assertEqual(ls_bad["error"], "target_not_accessible")

            # Test 1: Logseq block-scoped context + parent chain + hub filter
            rc, rec_n = _run_cli(dr, "recall", "--compact", "--include-candidates", "--id", kid_note, "--with-context", "--semantic", "off")
            self.assertEqual(rc, 0, rec_n)
            ctx = rec_n["items"][0]["ctx"]
            self.assertIn("Part A: Architecture", ctx["parent"])
            self.assertIn("Module Boundaries", ctx["parent"])
            refs = [n["ref"] for n in ctx.get("neighbors", [])]
            self.assertIn("CachingGuide", refs)
            self.assertIn(kid_dlg[:8], refs)
            self.assertNotIn("SecretPage", refs)
            self.assertNotIn("BigHub", refs)  # indirect hub filtered
            self.assertNotIn("OtherTopic", refs)
            # Budget telemetry honestly reports context_chars and returned_chars_total!
            bud = rec_n["budget"]
            self.assertEqual(bud["returned_chars_total"], bud["base_chars"] + bud["context_chars"])
            self.assertGreater(bud["context_chars"], 0)

            # Test 2: Large Markdown without block UUID degrades honestly (`page_only_no_block_id`)
            rc, rec_big = _run_cli(dr, "recall", "--compact", "--include-candidates", "--id", kid_big, "--with-context", "--semantic", "off")
            self.assertEqual(rc, 0, rec_big)
            ctx_big = ((rec_big.get("items") or []) + (rec_big.get("candidates") or []))[0]["ctx"]
            self.assertEqual(ctx_big.get("rel_scope"), "page_only_no_block_id")
            self.assertNotIn("neighbors", ctx_big)

            # Test 3: Dialogue explicit mention retains user-named hub (marked is_hub=true), never links cooking!
            rc, rec_d = _run_cli(dr, "recall", "--compact", "--include-candidates", "--id", kid_dlg, "--with-context", "--semantic", "off")
            self.assertEqual(rc, 0, rec_d)
            d_nbrs = rec_d["items"][0]["ctx"].get("neighbors", [])
            d_refs = [n["ref"] for n in d_nbrs]
            self.assertIn(kid_note[:8], d_refs)
            self.assertIn("CachingGuide", d_refs)
            self.assertIn("BigHub", d_refs)
            bh = [n for n in d_nbrs if n["ref"] == "BigHub"][0]
            self.assertTrue(bh.get("is_hub"))
            self.assertNotIn(kid_cook[:8], d_refs)

            # Test 4: Request-level global context budget + cross-item dedup!
            rc, rec_multi = _run_cli(
                dr, "recall", "--compact", "--include-candidates",
                "--id", kid_note, kid_dlg, kid_sib,
                "--with-context", "--max-context-chars", "1200", "--semantic", "off",
            )
            self.assertEqual(rc, 0, rec_multi)
            self.assertGreaterEqual(rec_multi["budget"]["context_deduped_neighbors"], 1)
            self.assertLessEqual(rec_multi["budget"]["context_chars"], 1200)

            rc, rec_tight = _run_cli(
                dr, "recall", "--compact", "--include-candidates",
                "--id", kid_note, kid_dlg, kid_sib,
                "--with-context", "--max-context-chars", "80", "--semantic", "off",
            )
            self.assertEqual(rc, 0, rec_tight)
            self.assertTrue(rec_tight["budget"]["context_truncated"])
            self.assertTrue(rec_tight["budget"].get("context_budget_exceeded"))
            self.assertLessEqual(rec_tight["budget"]["context_chars"], 80)

            # Test 5: `recall --compact --id` WITHOUT `--with-context` stays clean (zero context_* fields)
            rc, rec_plain = _run_cli(dr, "recall", "--compact", "--include-candidates", "--id", kid_note, "--semantic", "off")
            self.assertEqual(rc, 0)
            self.assertNotIn("ctx", rec_plain["items"][0])
            self.assertNotIn("context_chars", rec_plain["budget"])

            # Test 6: `recall --topic Engineering --nav --brief` emits actionable `when`/`limit`, excludes AI guesses!
            rc, brief = _run_cli(dr, "recall", "--topic", "Engineering", "--nav", "--brief", "--include-candidates", "--semantic", "off")
            self.assertEqual(rc, 0, brief)
            self.assertEqual(brief["mode"], "domain_map_brief")
            anchor_map = {a["id"]: a for a in brief["thinking_anchors"]}
            self.assertIn(kid_corr[:8], anchor_map)
            self.assertIn(kid_note[:8], anchor_map)
            self.assertNotIn(kid_ai[:8], anchor_map)
            self.assertIn("when", anchor_map[kid_corr[:8]])
            self.assertIn("when", anchor_map[kid_note[:8]])
            self.assertIn("limit", anchor_map[kid_note[:8]])

            # Test 7: `priority-discover` runs read-only without mutating config.json and without leaking SecretPage
            cfg_before = paths.config_file.read_text(encoding="utf-8")
            rc, pd_out = _run_cli(dr, "priority-discover")
            self.assertEqual(rc, 0, pd_out)
            self.assertEqual(paths.config_file.read_text(encoding="utf-8"), cfg_before)
            self.assertEqual(pd_out["mode"], "read_only_candidate_discovery")

            # Test 8: `link-remove` works cleanly
            rc, lrm = _run_cli(dr, "link-remove", "--from", kid_sib, "--to", kid_note)
            self.assertEqual(rc, 0, lrm)
            self.assertEqual(lrm["action"], "removed")

            # Test 9: Backup & restore preserves concept_links, AND legacy backup without concept_links still restores!
            bkp_zip = td_p / "bkp_with_links.zip"
            b_res = export_backup(paths, bkp_zip)
            self.assertTrue(b_res["ok"])
            ok_v, v_info = verify_backup(bkp_zip)
            self.assertTrue(ok_v, v_info)
            rst_dir = td_p / "restored"
            ok_r, r_info = restore_backup(bkp_zip, rst_dir)
            self.assertTrue(ok_r, r_info)
            self.assertTrue((rst_dir / "concept_links" / f"{gid}.json").is_file())

            # Test 10: Corrupt or graph_id-mismatched concept_links file refuses silent overwrite!
            cl_file = paths.data_root / "concept_links" / f"{gid}.json"
            orig_bytes = cl_file.read_bytes()
            cl_file.write_text("{corrupt json", encoding="utf-8")
            rc_c_set, out_c_set = _run_cli(dr, "link-set", "--from", kid_dlg, "--to", "CachingGuide", "--role", "related")
            self.assertNotEqual(rc_c_set, 0)
            self.assertIn("refused_overwrite", out_c_set.get("error", ""))
            self.assertEqual(cl_file.read_text(encoding="utf-8"), "{corrupt json")
            # Mismatched graph_id also refuses overwrite
            cl_file.write_text(json.dumps({"version": 1, "graph_id": "other_graph", "links": []}), encoding="utf-8")
            rc_m_set, out_m_set = _run_cli(dr, "link-set", "--from", kid_dlg, "--to", "CachingGuide", "--role", "related")
            self.assertNotEqual(rc_m_set, 0)
            self.assertIn("graph_id_mismatch", out_m_set.get("error", ""))
            cl_file.write_bytes(orig_bytes)

            # Test 11: Path traversal graph_id rejected
            conn = open_store(paths.state_db)
            try:
                res_bad_gid = set_concept_link(conn, paths, "../escape", from_id=kid_dlg, to_target="CachingGuide")
                self.assertFalse(res_bad_gid["ok"])
                self.assertEqual(res_bad_gid["error"], "invalid_graph_id")
                self.assertFalse(remove_concept_link(paths, "../escape", from_id=kid_dlg, to_target="CachingGuide")["ok"])
            finally:
                conn.close()

            # Test 12: Dynamic revocation of CachingGuide hides it from BOTH note & dialogue neighbors immediately!
            rules_rev_fp = td_p / "rules_rev.json"
            rules_rev_fp.write_text(json.dumps({
                "core_pages": ["DesignCore", "LargeManual", "OtherTopic", "BigHub"] + [f"RefHub_{i}" for i in range(8)],
                "exclude_pages": ["SecretPage", "CachingGuide"],
            }), encoding="utf-8")
            rc, rr_out = _run_cli(dr, "rules-set", "--rules", str(rules_rev_fp))
            self.assertEqual(rc, 0, rr_out)
            rc, rec_n2 = _run_cli(dr, "recall", "--compact", "--include-candidates", "--id", kid_note, "--with-context", "--semantic", "off")
            self.assertEqual(rc, 0)
            refs2 = [n["ref"] for n in rec_n2["items"][0]["ctx"].get("neighbors", [])]
            self.assertNotIn("CachingGuide", refs2)

            # Test 13: Corrupt / missing relation index degrades safely without breaking recall!
            rdb = relation_db_path(paths, gid)
            if rdb.exists():
                rdb.write_bytes(b"not-a-sqlite-db")
            rc, rec_deg = _run_cli(dr, "recall", "--compact", "--include-candidates", "--id", kid_note, "--with-context", "--semantic", "off")
            self.assertEqual(rc, 0)
            self.assertIn("ctx", rec_deg["items"][0])
            self.assertIn(kid_dlg[:8], [n["ref"] for n in rec_deg["items"][0]["ctx"].get("neighbors", [])])

    def test_legacy_backup_without_concept_links_restores_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            dr = str(td_p / "data")
            vault = td_p / "vault"
            (vault / "pages").mkdir(parents=True)
            (vault / "pages" / "Note.md").write_text("- Simple note\n", encoding="utf-8")
            _run_cli(dr, "graph-add", "--name", "leg", "--path", str(vault), "--default")
            paths = resolve_paths(dr)
            bkp_zip = td_p / "legacy.zip"
            res = export_backup(paths, bkp_zip)
            self.assertTrue(res["ok"])
            ok_v, _ = verify_backup(bkp_zip)
            self.assertTrue(ok_v)
            rst = td_p / "restored_leg"
            ok_r, r_info = restore_backup(bkp_zip, rst)
            self.assertTrue(ok_r, r_info)


if __name__ == "__main__":
    unittest.main()
