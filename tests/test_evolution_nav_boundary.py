"""Comprehensive isolated regression suite for evolution tracing, semantic topic navigation,
3-layer learning boundaries, and `--include-superseded` (S1-S15).

Uses ONLY synthetic data inside temporary directories. Zero formal DBs, zero external network.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = REPO_ROOT / "LindyAssistant" / "run_lindy.py"
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.evolution import (
    build_topic_nav_and_boundary,
    recall_superseded_history,
    trace_evolution_chain,
)
from lindy_assistant.knowledge import (
    KnowledgeItem,
    ingest_l2_item,
    record_manual_correction,
)
from lindy_assistant.paths import resolve_paths
from lindy_assistant.scope import ScopeRules, save_persisted_rules
from lindy_assistant.store import open_store


def _cli(args: list[str], data_root: Path) -> tuple[int, dict, float, int]:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    t0 = time.perf_counter()
    p = subprocess.run(
        [sys.executable, str(LAUNCHER), *args, "--data-root", str(data_root), "--json"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", env=env,
    )
    ms = (time.perf_counter() - t0) * 1000.0
    out = p.stdout.strip()
    doc = json.loads(out) if out.startswith("{") else {"raw": out, "stderr": p.stderr}
    return p.returncode, doc, ms, len(out)


class TestEvolutionNavBoundary(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="lindy_evnav_"))
        self.vault = self.tmp / "vault"
        self.data = self.tmp / "data"
        (self.vault / "pages").mkdir(parents=True)
        (self.vault / "Private").mkdir(parents=True)
        self.data.mkdir(parents=True)
        self.gid = "evnav01"
        pages = {
            "Overview": "- Summary: watering basics.\n",
            "WaterEvo": "- A -> B -> C -> D evolution.\n",
            "Branch": "- Base observation and branches.\n",
            "LongNote": "- Sec 1\n" + "".join(f"- Sec {i}: placeholder text.\n" for i in range(2, 60)),
            "FailCase": "- Rainy season rot case.\n",
            "Light": "- Winter low light near south window.\n",
            "Unlinked": "- Ceramic tray water pooling made petioles limp.\n",
        }
        for pn, body in pages.items():
            (self.vault / "pages" / f"{pn}.md").write_text(body, encoding="utf-8")
        (self.vault / "Private" / "SecretNote.md").write_text("- TOP_SECRET_EXCLUDE_TOKEN\n", encoding="utf-8")
        (self.vault / "pages" / "CatOnly.md").write_text("- CAT_ONLY_HIDDEN_BODY\n", encoding="utf-8")

        (self.data / "graphs.json").write_text(json.dumps({
            "default_graph_id": self.gid,
            "graphs": [{"graph_id": self.gid, "name": "G", "aliases": [], "path": str(self.vault), "binding_verified": True, "page_count": 9}],
        }), encoding="utf-8")
        self.rules = ScopeRules(
            core_pages=list(pages.keys()),
            exclude_prefixes=["Private/"],
            exclude_pages=["SecretNote"],
        )
        save_persisted_rules(self.data, self.gid, self.rules)
        rc, _, _, _ = _cli(["scan"], self.data)
        self.assertEqual(rc, 0)

        self.paths = resolve_paths(data_root_override=self.data)
        self.conn = open_store(self.paths.state_db)
        self.fp = {
            pn: str(self.conn.execute("SELECT fingerprint FROM catalog_state WHERE graph_id=? AND page=?", (self.gid, pn)).fetchone()[0])
            for pn in pages
        }
        # Also manually add SecretNote catalog row to test exclude zero-leak
        self.sec_fp = "deadbeef"
        self.conn.execute(
            "INSERT OR REPLACE INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (self.gid, "SecretNote", "exclude", 1, 10, self.sec_fp, self.sec_fp, "fresh", "complete", None, None),
        )
        self.conn.commit()

        # S1: A -> B -> C -> D via ingest --supersedes-id (keeps all active!)
        _, self.id_a = ingest_l2_item(self.conn, self.paths.knowledge_dir, KnowledgeItem(
            topic="Garden", title="StageA-DirectWater", content="A: water when wilted", kind="historical_view",
            source_graph_id=self.gid, source_page="WaterEvo", source_fingerprint=self.fp["WaterEvo"],
        ), effective_rules=self.rules)
        _, self.id_b = ingest_l2_item(self.conn, self.paths.knowledge_dir, KnowledgeItem(
            topic="Garden", title="StageB-Every5Days", content="B: fixed 5-day schedule", kind="historical_view",
            source_graph_id=self.gid, source_page="WaterEvo", source_fingerprint=self.fp["WaterEvo"],
            supersedes_id=self.id_a,
        ), effective_rules=self.rules)
        _, self.id_c = ingest_l2_item(self.conn, self.paths.knowledge_dir, KnowledgeItem(
            topic="Garden", title="StageC-TopSoilDry", content="C: check top soil", kind="experience",
            source_graph_id=self.gid, source_page="WaterEvo", source_fingerprint=self.fp["WaterEvo"],
            supersedes_id=self.id_b,
        ), effective_rules=self.rules)
        _, self.id_d = ingest_l2_item(self.conn, self.paths.knowledge_dir, KnowledgeItem(
            topic="Garden", title="StageD-Probe3cm", content="D: probe 3cm; check roots if wet", kind="experience",
            source_graph_id=self.gid, source_page="WaterEvo", source_fingerprint=self.fp["WaterEvo"],
            supersedes_id=self.id_c, conditions=["wilting or unsure"], exceptions=["summer shallow pot fast dry"],
        ), effective_rules=self.rules)

        # S2: Branching (root -> 3 distinct branches)
        _, self.br_root = ingest_l2_item(self.conn, self.paths.knowledge_dir, KnowledgeItem(
            topic="Drainage", title="ClayPotBase", content="Clay pots breathe well.", kind="experience",
            source_graph_id=self.gid, source_page="Branch", source_fingerprint=self.fp["Branch"],
        ), effective_rules=self.rules)
        _, self.br_1 = ingest_l2_item(self.conn, self.paths.knowledge_dir, KnowledgeItem(
            topic="Drainage", title="ClayPotScaleNote", content="Mineral buildup slows breathability.", kind="experience",
            source_graph_id=self.gid, source_page="Branch", source_fingerprint=self.fp["Branch"],
            supersedes_id=self.br_root, conditions=["old clay pot"],
        ), effective_rules=self.rules)
        _, self.br_2 = ingest_l2_item(self.conn, self.paths.knowledge_dir, KnowledgeItem(
            topic="Drainage", title="RainySeasonException", content="Bottom may pool water in humidity.", kind="case",
            source_graph_id=self.gid, source_page="Branch", source_fingerprint=self.fp["Branch"],
            supersedes_id=self.br_root, exceptions=["rainy humid season"],
        ), effective_rules=self.rules)
        _, self.br_3 = ingest_l2_item(self.conn, self.paths.knowledge_dir, KnowledgeItem(
            topic="Drainage", title="DoublePotPending", content="Unverified observation.", kind="candidate",
            source_graph_id=self.gid, source_page="Branch", source_fingerprint=self.fp["Branch"],
            supersedes_id=self.br_root, unverified_notes=["待验证"],
        ), effective_rules=self.rules)

        # S4: Overridden via unconditional manual_correction (`status='superseded'`)
        _, self.id_old_rain = ingest_l2_item(self.conn, self.paths.knowledge_dir, KnowledgeItem(
            topic="Garden", title="OldRainMistake", content="OLD_SUPERSEDED_BODY_WATER_ANYWAY", kind="historical_view",
            source_graph_id=self.gid, source_page="FailCase", source_fingerprint=self.fp["FailCase"],
        ), effective_rules=self.rules)
        self.id_mc_rain = record_manual_correction(
            self.conn, self.paths.knowledge_dir, self.gid, "Garden",
            "CorrectRainWatering", "Never water blindly in humid rainy season.",
            "FailCase", source_fingerprint=self.fp["FailCase"], supersedes_id=self.id_old_rain,
            effective_rules=self.rules,
        )

        # S8: Summary map + partial giant note + unverified image note
        ingest_l2_item(self.conn, self.paths.knowledge_dir, KnowledgeItem(
            topic="Garden", title="GardenSummaryMap", content="Overview summary only.", kind="candidate",
            source_graph_id=self.gid, source_page="Overview", source_fingerprint=self.fp["Overview"],
            unverified_notes=["layer:map", "未核实原始失败案例", "图片未读"],
        ), effective_rules=self.rules)
        ingest_l2_item(self.conn, self.paths.knowledge_dir, KnowledgeItem(
            topic="Repotting", title="SpringShadeRule", content="First section only.", kind="candidate",
            source_graph_id=self.gid, source_page="LongNote", source_fingerprint=self.fp["LongNote"],
            unverified_notes=["仅阅读首段"],
        ), primary_only=True, independent_primary_evidence=True, effective_rules=self.rules)

        # S10: Unlinked cross-topic diary & S12: simple Light rule
        ingest_l2_item(self.conn, self.paths.knowledge_dir, KnowledgeItem(
            topic="Diary-2026-10", title="TrayPoolingLimp", content="Tray water made petioles limp.", kind="case",
            source_graph_id=self.gid, source_page="Unlinked", source_fingerprint=self.fp["Unlinked"],
        ), effective_rules=self.rules)
        ingest_l2_item(self.conn, self.paths.knowledge_dir, KnowledgeItem(
            topic="Light", title="WinterSouthWindow", content="Move near south window behind sheer curtain.", kind="experience",
            source_graph_id=self.gid, source_page="Light", source_fingerprint=self.fp["Light"],
            conditions=["winter low light"],
        ), effective_rules=self.rules)

    def tearDown(self) -> None:
        self.conn.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_s1_s2_s3_evolution_and_branches(self) -> None:
        for lbl, kid, exp_e, exp_l in (
            ("A", self.id_a, 0, 3),
            ("B", self.id_b, 1, 2),
            ("C", self.id_c, 2, 1),
            ("D", self.id_d, 3, 0),
        ):
            ch = trace_evolution_chain(self.conn, self.gid, kid, self.rules, knowledge_dir=self.paths.knowledge_dir)
            self.assertIsNotNone(ch, lbl)
            self.assertEqual(ch["chain_len"], 4, lbl)
            self.assertEqual(ch["earlier"], exp_e, lbl)
            self.assertEqual(ch["later"], exp_l, lbl)
            self.assertEqual(ch["date_basis"], "record_updated_not_event_time")
            self.assertEqual(ch["tail_note"], "chain_tail_neq_most_correct")
            q_nodes = [n for n in ch["nodes"] if n.get("queried")]
            self.assertEqual(len(q_nodes), 1)
            self.assertNotIn("cur", q_nodes[0])
            tails = [n for n in ch["nodes"] if n.get("chain_tail")]
            self.assertEqual(tails[0]["id"], self.id_d[:8])

        # S2: Branching reports 2 extra branches and never merges into linear replace
        bch = trace_evolution_chain(self.conn, self.gid, self.br_root, self.rules, knowledge_dir=self.paths.knowledge_dir)
        self.assertEqual(bch["chain_len"], 4)
        self.assertEqual(bch["branches"], 2)
        self.assertTrue(any(n["dir"] == "branch" for n in bch["nodes"]))

        # S3: ingest --supersedes-id leaves earlier nodes active
        st_a = self.conn.execute("SELECT status FROM knowledge_items WHERE knowledge_id=?", (self.id_a,)).fetchone()[0]
        self.assertEqual(st_a, "active")

    def test_s4_s11_superseded_history_and_zero_leak_revocation(self) -> None:
        # Default recall hides OldRainMistake
        rc0, j0, _, _ = _cli(["recall", "--compact", "--id", self.id_old_rain[:8]], self.data)
        self.assertEqual(rc0, 0)
        self.assertEqual(j0.get("items", []), [])
        self.assertNotIn("superseded", j0)

        # Explicit --include-superseded returns it in separate `superseded` partition
        rc1, j1, _, _ = _cli(["recall", "--compact", "--id", self.id_old_rain[:8], "--include-superseded", "--trace-chain"], self.data)
        self.assertEqual(rc1, 0)
        self.assertEqual(j1.get("history_role"), "superseded_not_current")
        self.assertEqual(j1.get("items", []), [])
        self.assertEqual(len(j1.get("superseded", [])), 1)
        self.assertEqual(j1["superseded"][0]["st"], "superseded")
        self.assertIn("OLD_SUPERSEDED_BODY_WATER_ANYWAY", j1["superseded"][0]["c"])
        self.assertIn("evolution", j1["superseded"][0])

        # Revoke FailCase -> historical body MUST disappear immediately (zero leak!)
        rev_rules = ScopeRules(core_pages=["Overview", "WaterEvo", "Branch", "LongNote", "Light", "Unlinked"], exclude_pages=["FailCase", "SecretNote"], exclude_prefixes=["Private/"])
        save_persisted_rules(self.data, self.gid, rev_rules)
        rc2, j2, _, _ = _cli(["recall", "--compact", "--id", self.id_old_rain[:8], "--include-superseded"], self.data)
        self.assertEqual(rc2, 0)
        self.assertEqual(j2.get("superseded", []), [])
        self.assertNotIn("OLD_SUPERSEDED_BODY_WATER_ANYWAY", json.dumps(j2))

        # Restore rules
        save_persisted_rules(self.data, self.gid, self.rules)

    def test_s5_cycle_missing_restricted_middle_node_and_limits(self) -> None:
        # Insert an excluded middle node `M` between X -> M -> Y (must cut silently with ZERO leak!)
        _, id_x = ingest_l2_item(self.conn, self.paths.knowledge_dir, KnowledgeItem(
            topic="SecTest", title="X_PUBLIC", content="x", kind="experience",
            source_graph_id=self.gid, source_page="WaterEvo", source_fingerprint=self.fp["WaterEvo"],
        ), effective_rules=self.rules)
        id_m = "99999999-0000-0000-0000-000000000001"
        self.conn.execute(
            "INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (id_m, self.gid, "SecTest", "TOP_SECRET_MID_TITLE", "SECRET", "experience", "active",
             "[]", "[]", "2026-12-30T00:00:00+00:00", "u", "u", "2026-12-30T00:00:00+00:00", 1, id_x, "full", "[]"),
        )
        self.conn.execute(
            "INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)",
            (id_m, self.gid, "SecretNote", "", self.sec_fp, "primary"),
        )
        _, id_y = ingest_l2_item(self.conn, self.paths.knowledge_dir, KnowledgeItem(
            topic="SecTest", title="Y_PUBLIC", content="y", kind="experience",
            source_graph_id=self.gid, source_page="WaterEvo", source_fingerprint=self.fp["WaterEvo"],
            supersedes_id=id_m,
        ), effective_rules=self.rules)
        self.conn.commit()

        ch_y = trace_evolution_chain(self.conn, self.gid, id_y, self.rules, knowledge_dir=self.paths.knowledge_dir)
        raw_y = json.dumps(ch_y, ensure_ascii=False)
        self.assertEqual(ch_y["chain_len"], 1)
        self.assertEqual(ch_y["earlier"], 0)
        self.assertNotIn("chain_truncated", ch_y)
        self.assertNotIn("TOP_SECRET_MID_TITLE", raw_y)
        self.assertNotIn(id_m[:8], raw_y)

        # Cycle safety + missing ancestor
        self.conn.execute("UPDATE knowledge_items SET supersedes_id=? WHERE knowledge_id=?", (id_y, id_x))
        self.conn.execute("UPDATE knowledge_items SET supersedes_id=? WHERE knowledge_id=?", (id_x, id_y))
        self.conn.commit()
        ch_cyc = trace_evolution_chain(self.conn, self.gid, id_x, self.rules, knowledge_dir=self.paths.knowledge_dir)
        self.assertTrue(ch_cyc.get("cycle_detected"))

        # Max-hops truncation among authorized nodes
        ch_lim = trace_evolution_chain(self.conn, self.gid, self.id_a, self.rules, knowledge_dir=self.paths.knowledge_dir, max_hops=1)
        self.assertTrue(ch_lim.get("chain_truncated"))
        self.assertEqual(ch_lim.get("truncation_reason"), "max_hops")

    def test_s6_s7_s8_s9_semantic_nav_and_boundaries(self) -> None:
        rc, nav, _, nav_chars = _cli(["recall", "--topic", "Garden", "--nav", "--include-candidates"], self.data)
        self.assertEqual(rc, 0)
        self.assertEqual(nav["mode"], "topic_nav")
        self.assertTrue(any(s["kind"] == "evolution" for s in nav["series"]))
        self.assertTrue(any(s["kind"] == "map" for s in nav["series"]))
        # Non-redundant gist contract: omit `gist` when equal to `label`; emit when conditions/exceptions exist.
        map_s = next(s for s in nav["series"] if s["kind"] == "map")
        self.assertNotIn("gist", map_s)
        self.assertEqual(map_s.get("st"), "candidate")
        self.assertNotIn("status", map_s)
        ev_s = next(s for s in nav["series"] if s["kind"] == "evolution")
        self.assertIn("条件:", ev_s.get("gist", ""))
        self.assertNotIn(ev_s["label"], ev_s.get("gist", ""))
        self.assertEqual(nav["boundary"]["gaps"]["scope_completeness"], "unknown")
        self.assertEqual(nav["boundary"]["understanding"]["status"], "unverified_by_program")
        self.assertEqual(nav["boundary"]["evidence"]["img_note"], "zero_tracked_neq_no_images")
        self.assertEqual(nav["boundary"]["evidence"]["read_cov_note"], "no_cache_neq_unread")
        self.assertGreaterEqual(nav["counts"]["superseded_history"], 1)
        self.assertIn("history_hint", nav)
        self.assertLessEqual(nav_chars, 2800)
        self.assertNotIn("structured_evidence", nav)  # S13: Env A zero bytes!
        self.assertNotIn("TOP_SECRET", json.dumps(nav))

        # S8: Partial giant note flagged honestly!
        rc_rep, nav_rep, _, _ = _cli(["recall", "--topic", "Repotting", "--nav", "--include-candidates"], self.data)
        self.assertEqual(rc_rep, 0)
        self.assertIn("LongNote", nav_rep["boundary"]["evidence"]["partial_pages"])
        self.assertTrue(nav_rep["boundary"]["gaps"]["partial_or_unverified"])
        self.assertTrue(nav_rep["boundary"]["evidence"]["summary_only_hint"])

        # S7: Missing --topic rejected; uninitialized dir zero writes; catalog mutex
        rc_nt, j_nt, _, _ = _cli(["recall", "--nav"], self.data)
        self.assertEqual(rc_nt, 2)
        self.assertEqual(j_nt["error"], "topic_required_for_nav")
        uninit = self.tmp / "never_init"
        rc_un, j_un, _, _ = _cli(["recall", "--topic", "X", "--nav"], uninit)
        self.assertEqual(rc_un, 2)
        self.assertFalse(uninit.exists())
        rc_mx, _, _, _ = _cli(["recall", "--catalog", "--trace-chain"], self.data)
        self.assertEqual(rc_mx, 2)

    def test_s12_s14_simple_efficiency_and_env_b_sidecar(self) -> None:
        # S12: Default resume & simple single-point recall carry ZERO nav/boundary bloat
        rc_r, res_j, _, _ = _cli(["resume", "--mode", "daily"], self.data)
        self.assertEqual(rc_r, 0)
        self.assertNotIn("L1_scope", res_j)
        self.assertNotIn("partial_or_unverified", res_j)
        self.assertNotIn("structured_research", res_j)

        rc_q, q_j, _, q_chars = _cli(["recall", "--compact", "--query", "WinterSouthWindow", "--limit", "3"], self.data)
        self.assertEqual(rc_q, 0)
        self.assertNotIn("evolution", json.dumps(q_j))
        self.assertNotIn("boundary", json.dumps(q_j))
        self.assertLess(q_chars, 900)

        # S14: Enable sidecar config + contradicting evidence -> appears ONLY on --nav, leaves core active!
        sr_dir = self.data / "structured_research"
        sr_dir.mkdir(exist_ok=True)
        (sr_dir / "config.json").write_text(json.dumps({"mode": "read_only", "allowed_graphs": [self.gid]}), encoding="utf-8")
        (sr_dir / f"evidence_links_{self.gid}.json").write_text(json.dumps({
            self.id_a: [{"evidence_freshness": "review_suggested", "relation_status": "contradicting"}],
        }), encoding="utf-8")
        rc_nb, nav_b, _, _ = _cli(["recall", "--topic", "Garden", "--nav", "--include-candidates"], self.data)
        self.assertEqual(rc_nb, 0)
        self.assertEqual(nav_b["structured_evidence"]["review_suggested"], 1)
        st_a = self.conn.execute("SELECT status FROM knowledge_items WHERE knowledge_id=?", (self.id_a,)).fetchone()[0]
        self.assertEqual(st_a, "active")

        # Disable extension -> structured_evidence disappears immediately!
        (sr_dir / "config.json").write_text(json.dumps({"mode": "disabled", "allowed_graphs": [self.gid]}), encoding="utf-8")
        rc_off, nav_off, _, _ = _cli(["recall", "--topic", "Garden", "--nav", "--include-candidates"], self.data)
        self.assertEqual(rc_off, 0)
        self.assertNotIn("structured_evidence", nav_off)

        # Enabled only for a DIFFERENT graph -> must NOT leak global mode on this graph!
        (sr_dir / "config.json").write_text(json.dumps({"mode": "full", "allowed_graphs": ["other_graph"]}), encoding="utf-8")
        rc_og, nav_og, _, _ = _cli(["recall", "--topic", "Garden", "--nav", "--include-candidates"], self.data)
        self.assertEqual(rc_og, 0)
        self.assertNotIn("structured_evidence", nav_og)

    def test_p0_quickkv_isolation_fail_closed(self) -> None:
        from lindy_assistant.adapters import quickkv as qkv_adapter
        from lindy_assistant.structured.quickkv_client import _run_qkv_ro

        # Build isolated stub that logs argv/env and simulates QuickKV profile.root reporting.
        stub_py = self.tmp / "stub_qkv.py"
        log_fp = self.tmp / "stub_log.jsonl"
        dir_a = self.tmp / "qkv_a"
        dir_b = self.tmp / "qkv_b"
        dir_a.mkdir()
        dir_b.mkdir()
        stub_py.write_text(
            "import json, os, sys\n"
            f"log_fp = r'{log_fp}'\n"
            "args = sys.argv[1:]\n"
            "dr = os.environ.get('QKV_DATA_ROOT', '')\n"
            "if os.environ.get('STUB_MISMATCH') == '1':\n"
            f"    prof_root = r'{dir_b}'\n"
            "else:\n"
            "    prof_root = dr\n"
            "with open(log_fp, 'a', encoding='utf-8') as f:\n"
            "    f.write(json.dumps({'argv': args, 'QKV_DATA_ROOT': dr, 'QKV_MODE': os.environ.get('QKV_MODE'), 'QKV_READ_ONLY': os.environ.get('QKV_READ_ONLY')}) + '\\n')\n"
            "print(json.dumps({'ok': True, 'mode': 'offline', 'profile': {'root': prof_root}, 'data': {'version': 'stub', 'items': []}}))\n",
            encoding="utf-8",
        )
        if os.name == "nt":
            stub_exe = self.tmp / "stub_qkv.cmd"
            stub_exe.write_text(f'@echo off\n"{sys.executable}" "{stub_py}" %*\n', encoding="utf-8")
        else:
            stub_exe = self.tmp / "stub_qkv.sh"
            stub_exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{stub_py}" "$@"\n', encoding="utf-8")
            stub_exe.chmod(0o755)

        (self.data / "config.json").write_text(json.dumps({"quickkv_exe": str(stub_exe)}), encoding="utf-8")
        sr_dir = self.data / "structured_research"
        sr_dir.mkdir(exist_ok=True)
        (sr_dir / "config.json").write_text(json.dumps({
            "mode": "full", "allowed_graphs": [self.gid],
            "quickkv_data_root": str(dir_a), "quickkv_mode": "offline",
        }), encoding="utf-8")

        # qkv-search & tool-status --deep MUST honor structured_research quickkv_data_root & mode!
        rc_qs, j_qs, _, _ = _cli(["qkv-search", "--query", "hello"], self.data)
        self.assertEqual(rc_qs, 0)
        self.assertTrue(j_qs["ok"])
        rc_ts, j_ts, _, _ = _cli(["tool-status", "--deep"], self.data)
        self.assertEqual(rc_ts, 0)
        self.assertTrue(j_ts["tools"]["quickkv"]["functional"])
        calls = [json.loads(ln) for ln in log_fp.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(calls), 2)
        for c in calls:
            self.assertEqual(c["QKV_READ_ONLY"], "1")
            self.assertEqual(c["QKV_MODE"], "offline")
            self.assertEqual(Path(c["QKV_DATA_ROOT"]).resolve(), dir_a.resolve())
            self.assertIn("--data-root", c["argv"])
            self.assertIn("--mode", c["argv"])

        # Explicit --quickkv-data-root overrides config to dir_b
        rc_qb, _, _, _ = _cli(["qkv-search", "--query", "hi", "--quickkv-data-root", str(dir_b)], self.data)
        self.assertEqual(rc_qb, 0)
        last_call = json.loads(log_fp.read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(Path(last_call["QKV_DATA_ROOT"]).resolve(), dir_b.resolve())

        # Fail closed on nonexistent, placeholder, relative roots, and corrupt config (ZERO extra stub calls!)
        calls_before = len(log_fp.read_text(encoding="utf-8").splitlines())
        for bad_root in (str(self.tmp / "missing_qkv"), "<QKV_DIR>", "relative/qkv"):
            rc_bad, j_bad, _, _ = _cli(["qkv-search", "--query", "hi", "--quickkv-data-root", bad_root], self.data)
            self.assertEqual(rc_bad, 2, bad_root)
            self.assertFalse(j_bad["ok"], bad_root)
            ok_sr, _, err_sr = _run_qkv_ro(stub_exe, ["status"], data_root=bad_root, mode="offline")
            self.assertFalse(ok_sr, bad_root)
            self.assertTrue(err_sr, bad_root)
        (sr_dir / "config.json").write_text("{corrupt", encoding="utf-8")
        rc_cor, j_cor, _, _ = _cli(["qkv-search", "--query", "hi"], self.data)
        self.assertEqual(rc_cor, 2)
        self.assertEqual(j_cor["error"], "invalid_structured_config")
        rc_tsc, j_tsc, _, _ = _cli(["tool-status", "--deep"], self.data)
        self.assertEqual(rc_tsc, 0)
        self.assertFalse(j_tsc["tools"]["quickkv"]["functional"])
        self.assertEqual(j_tsc["tools"]["quickkv"]["note"], "invalid_structured_config")
        self.assertEqual(len(log_fp.read_text(encoding="utf-8").splitlines()), calls_before)

        # Fail closed if QuickKV responds with mismatched profile.root
        os.environ["STUB_MISMATCH"] = "1"
        try:
            res_mm = qkv_adapter.search(stub_exe, "hi", data_root=str(dir_a), mode="offline")
            self.assertFalse(res_mm.ok)
            self.assertEqual(res_mm.warning, "quickkv_data_root_mismatch")
            self.assertIsNone(res_mm.data)
            ok_mm, data_mm, err_mm = _run_qkv_ro(stub_exe, ["status"], data_root=str(dir_a), mode="offline")
            self.assertFalse(ok_mm)
            self.assertIsNone(data_mm)
            self.assertEqual(err_mm, "quickkv_data_root_mismatch")
        finally:
            os.environ.pop("STUB_MISMATCH", None)

    def test_p1_regressions_side_channel_checkpoint_cov_branches_prefix(self) -> None:
        from lindy_assistant.checkpoints import save_checkpoint

        # 1. Backward walk max_nodes MUST NOT leak excluded ancestor existence
        id_sec_anc = "88888888-0000-0000-0000-000000000001"
        self.conn.execute(
            "INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (id_sec_anc, self.gid, "SideChan", "TOP_SECRET_ANC", "SECRET", "experience", "active",
             "[]", "[]", "2026-12-30T00:00:00+00:00", "u", "u", "2026-12-30T00:00:00+00:00", 1, "", "full", "[]"),
        )
        self.conn.execute(
            "INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)",
            (id_sec_anc, self.gid, "SecretNote", "", self.sec_fp, "primary"),
        )
        _, id_pub_child = ingest_l2_item(self.conn, self.paths.knowledge_dir, KnowledgeItem(
            topic="SideChan", title="PublicChild", content="public only", kind="experience",
            source_graph_id=self.gid, source_page="WaterEvo", source_fingerprint=self.fp["WaterEvo"],
            supersedes_id=id_sec_anc,
        ), effective_rules=self.rules)
        self.conn.commit()
        ch_sc = trace_evolution_chain(self.conn, self.gid, id_pub_child, self.rules, knowledge_dir=self.paths.knowledge_dir, max_nodes=1)
        self.assertNotIn("chain_truncated", ch_sc)

        # 2. Branch neutrality in --nav (must report branch count instead of picking arbitrary UUID leaf)
        nav_br = build_topic_nav_and_boundary(self.conn, self.paths, self.gid, "Drainage", self.rules)
        br_ev = next(s for s in nav_br["series"] if s["kind"] == "evolution")
        self.assertEqual(br_ev["branches"], 2)
        self.assertIn("分支", br_ev["label"])
        self.assertNotIn("→", br_ev["label"])

        # 3. checkpoint_pending_overlap actually returns overlapping authorized pending pages
        save_checkpoint(self.paths, "ckpt-ov", graph_id=self.gid, goal="learn", pending_pages=["LongNote", "SecretNote"], completed_pages=[])
        # 4. read_coverage_pages_known stays "unknown" when only unrelated page is cached; complete:False -> partial_pages; stale primary_fp -> stale_or_failed_pages
        (self.paths.cache_root / f"read_coverage_{self.gid}.json").write_text(json.dumps({
            "pages": {
                "Light": {"primary_fp": "wrong_old_fp", "complete": False, "refs_complete": True},
            }
        }), encoding="utf-8")
        nav_rep = build_topic_nav_and_boundary(self.conn, self.paths, self.gid, "Repotting", self.rules)
        self.assertEqual(nav_rep["boundary"]["evidence"]["read_coverage_pages_known"], "unknown")
        self.assertIn("read_cov_note", nav_rep["boundary"]["evidence"])
        self.assertEqual(nav_rep["boundary"]["gaps"]["checkpoint_pending_overlap"], ["LongNote"])
        nav_light = build_topic_nav_and_boundary(self.conn, self.paths, self.gid, "Light", self.rules)
        self.assertIn("Light", nav_light["boundary"]["evidence"]["partial_pages"])
        self.assertIn("Light", nav_light["boundary"]["evidence"]["stale_or_failed_pages"])

        # 5. Paired prefix collision in compact --id --trace-chain: excluded peer sharing 8-char prefix MUST NOT hijack!
        coll_pfx = "aabbccdd"
        id_coll_sec = f"{coll_pfx}-0000-0000-0000-000000000001"
        id_coll_pub = f"{coll_pfx}-0000-0000-0000-000000000002"
        self.conn.execute(
            "INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (id_coll_sec, self.gid, "CollTest", "SECRET_COLL", "SECRET", "experience", "active",
             "[]", "[]", "2026-12-30T00:00:00+00:00", "u", "u", "2026-12-30T00:00:00+00:00", 1, "", "full", "[]"),
        )
        self.conn.execute(
            "INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)",
            (id_coll_sec, self.gid, "SecretNote", "", self.sec_fp, "primary"),
        )
        self.conn.execute(
            "INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (id_coll_pub, self.gid, "CollTest", "PUBLIC_COLL", "PUB", "experience", "active",
             "[]", "[]", "2026-12-30T00:00:00+00:00", "u", "u", "2026-12-30T00:00:00+00:00", 1, "", "full", "[]"),
        )
        self.conn.execute(
            "INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)",
            (id_coll_pub, self.gid, "WaterEvo", "", self.fp["WaterEvo"], "primary"),
        )
        self.conn.commit()
        rc_c, j_c, _, _ = _cli(["recall", "--compact", "--id", coll_pfx, "--trace-chain"], self.data)
        self.assertEqual(rc_c, 0)
        self.assertEqual(len(j_c["items"]), 1)
        self.assertIn("evolution", j_c["items"][0])
        self.assertEqual(j_c["items"][0]["evolution"]["nodes"][0]["t"], "PUBLIC_COLL")
        self.assertNotIn("SECRET_COLL", json.dumps(j_c))

    def test_paired_vault_zero_leak_diff(self) -> None:
        # Build two fresh synthetic stores: Vault 1 (public only) vs Vault 2 (public + excluded items everywhere)
        def _make_pair(has_secret: bool) -> tuple[Path, dict[str, str]]:
            sub = self.tmp / ("pair_sec" if has_secret else "pair_pub")
            v = sub / "vault"
            d = sub / "data"
            (v / "pages").mkdir(parents=True)
            (v / "Private").mkdir(parents=True)
            d.mkdir(parents=True)
            (v / "pages" / "Pub.md").write_text("- pub\n", encoding="utf-8")
            (v / "Private" / "Sec.md").write_text("- SECRET_EXCLUDED_VAL\n", encoding="utf-8")
            gid = "pair01"
            (d / "graphs.json").write_text(json.dumps({
                "default_graph_id": gid,
                "graphs": [{"graph_id": gid, "name": "G", "aliases": [], "path": str(v), "binding_verified": True, "page_count": 2}],
            }), encoding="utf-8")
            r = ScopeRules(core_pages=["Pub"], exclude_prefixes=["Private/"], exclude_pages=["Sec"])
            save_persisted_rules(d, gid, r)
            _cli(["scan"], d)
            ps = resolve_paths(data_root_override=d)
            cn = open_store(ps.state_db)
            fp_pub = str(cn.execute("SELECT fingerprint FROM catalog_state WHERE graph_id=? AND page='Pub'", (gid,)).fetchone()[0])
            cn.execute("INSERT OR REPLACE INTO catalog_state VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       (gid, "Sec", "exclude", 1, 10, "deadbeef", "deadbeef", "fresh", "complete", None, None))
            # Public chain A -> B + superseded H
            id_a = "11111111-1111-1111-1111-111111111101"
            id_b = "11111111-1111-1111-1111-111111111102"
            id_h = "11111111-1111-1111-1111-111111111103"
            for kid, tp, t, st, sup in (
                (id_a, "TopicP", "NodeA", "active", ""),
                (id_b, "TopicP", "NodeB", "active", id_a),
                (id_h, "TopicP", "OldHist", "superseded", ""),
            ):
                cn.execute("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (kid, gid, tp, t, f"Body-{t}", "experience", st, "[]", "[]", "2026-12-30T00:00:00+00:00", "u", "u", "2026-12-30T00:00:00+00:00", 1, sup, "full", "[]"))
                cn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (kid, gid, "Pub", "", fp_pub, "primary"))
            if has_secret:
                # Excluded sibling, excluded branch off B, excluded ancestor before A, excluded superseded, excluded related topic
                cn.execute("UPDATE knowledge_items SET supersedes_id='99999999-1111-1111-1111-111111111101' WHERE knowledge_id=?", (id_a,))
                for kid, tp, t, st, sup in (
                    ("99999999-1111-1111-1111-111111111101", "TopicP", "SecAnc", "active", ""),
                    ("99999999-1111-1111-1111-111111111102", "TopicP", "SecBranch", "active", id_b),
                    ("99999999-1111-1111-1111-111111111103", "TopicP", "SecSib", "active", ""),
                    ("99999999-1111-1111-1111-111111111104", "TopicP", "SecSup", "superseded", ""),
                    ("99999999-1111-1111-1111-111111111105", "SecretTopic", "SecRel", "active", ""),
                ):
                    cn.execute("INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                               (kid, gid, tp, t, "SECRET", "experience", st, "[]", "[]", "2026-12-30T00:00:00+00:00", "u", "u", "2026-12-30T00:00:00+00:00", 1, sup, "full", "[]"))
                    cn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (kid, gid, "Sec", "", "deadbeef", "primary"))
                    # Also cross-link SecRel to Pub so TopicP->SecretTopic would appear if visibility failed
                    if kid.endswith("05"):
                        cn.execute("INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)", (kid, gid, "Pub", "", fp_pub, "supporting"))
            cn.commit()
            cn.close()
            return d, {"a": id_a, "b": id_b, "h": id_h}

        d_pub, ids = _make_pair(False)
        d_sec, _ = _make_pair(True)
        for cmd in (
            ["recall", "--topic", "TopicP", "--nav", "--include-candidates"],
            ["recall", "--compact", "--id", ids["b"][:8], "--trace-chain"],
            ["recall", "--compact", "--id", ids["h"][:8], "--include-superseded", "--trace-chain"],
        ):
            _, j_pub, _, _ = _cli(cmd, d_pub)
            _, j_sec, _, _ = _cli(cmd, d_sec)
            self.assertEqual(j_pub, j_sec, f"Leak diff detected for {cmd}")

    def test_s15_scale_and_bounded_nav(self) -> None:
        # Insert 1,000 synthetic items across 20 topics + 14-hop chain in topic "Scale0"
        t0 = time.perf_counter()
        prev = ""
        first = ""
        for i in range(1000):
            tp = f"Scale{i % 20}"
            kid = f"sc000000-0000-0000-0000-{i:012d}"
            sup = prev if (tp == "Scale0" and i < 280) else ""
            if tp == "Scale0" and i < 280:
                if not first:
                    first = kid
                prev = kid
            self.conn.execute(
                "INSERT INTO knowledge_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (kid, self.gid, tp, f"ScaleItem{i}", f"Body {i}", "experience", "active",
                 "[]", "[]", "2026-12-30T00:00:00+00:00", "u", "u", "2026-12-30T00:00:00+00:00", 1, sup, "full", "[]"),
            )
            self.conn.execute(
                "INSERT INTO knowledge_sources VALUES (?,?,?,?,?,?)",
                (kid, self.gid, "WaterEvo", "", self.fp["WaterEvo"], "primary"),
            )
        self.conn.commit()

        t1 = time.perf_counter()
        nav_s = build_topic_nav_and_boundary(self.conn, self.paths, self.gid, "Scale0", self.rules, max_chars=2400)
        nav_ms = (time.perf_counter() - t1) * 1000.0
        self.assertTrue(nav_s["ok"])
        self.assertLessEqual(len(json.dumps(nav_s, ensure_ascii=False, separators=(",", ":"))), 2400)
        self.assertNotIn("Scale1", json.dumps(nav_s["series"]))
        self.assertLess(nav_ms, 1500.0)

        ch_s = trace_evolution_chain(self.conn, self.gid, first, self.rules, knowledge_dir=self.paths.knowledge_dir, max_hops=10)
        self.assertTrue(ch_s.get("chain_truncated"))
        self.assertLessEqual(ch_s["chain_len"], 12)
        self.assertGreater(time.perf_counter() - t0, 0.0)


if __name__ == "__main__":
    unittest.main()
