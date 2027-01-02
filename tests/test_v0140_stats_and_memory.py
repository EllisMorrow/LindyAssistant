"""Isolated synthetic tests for v0.13.1 + v0.14.0: stats parity, task visibility,
full local paths, Memory Browser, snapshot cleanup, XSS/CSP, and multi-vault isolation.
Uses ONLY anonymous synthetic data inside temp directories (zero formal data touched).
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.checkpoints import save_checkpoint
from lindy_assistant.context_links import set_concept_link
from lindy_assistant.dashboard import write_dashboard_snapshot
from lindy_assistant.graphs import register_graph
from lindy_assistant.memory_browser import (
    clean_owned_snapshots,
    collect_memory_snapshot,
    write_memory_browser,
)
from lindy_assistant.paths import ensure_dirs, ensure_instance_id, resolve_paths
from lindy_assistant.runtime_status import (
    _safe_knowledge_counts,
    classify_task_bucket,
    collect_runtime_status,
    format_status_summary,
)
from lindy_assistant.scope import ScopeRules, save_persisted_rules
from lindy_assistant.store import compute_graph_id, open_store


def _run_cli(*args: str, data_root: Path | None = None, extra_env: dict[str, str] | None = None) -> tuple[int, str, str]:
    cmd = [sys.executable, "-B", str(REPO_ROOT / "LindyAssistant" / "run_lindy.py"), *args]
    if data_root is not None:
        cmd.extend(["--data-root", str(data_root)])
    env = dict(os.environ)
    env.pop("LINDY_DATA_ROOT", None)
    env.pop("LINDY_SESSION_RO", None)
    env.pop("LINDY_EXPECT_INSTANCE", None)
    env["PYTHONUTF8"] = "1"
    if extra_env:
        env.update(extra_env)
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, cwd=str(REPO_ROOT))
    return proc.returncode, proc.stdout, proc.stderr


def _seed_vault(root: Path, graph_dir: Path, *, alias: str = "demo", xss: bool = False) -> tuple[object, str]:
    pages_dir = graph_dir / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    for pg, body in {
        "NoteA": "- Core note A\n",
        "NoteB": "- Note B content\n",
        "PrivateExcluded": "- Secret excluded text\n",
        "CatalogOnly": "- Catalog only text\n",
    }.items():
        (pages_dir / f"{pg}.md").write_text(body, encoding="utf-8")

    paths = resolve_paths(str(root))
    ensure_dirs(paths)
    ensure_instance_id(paths)
    reg = register_graph(paths, graph_dir, name=alias, set_default=True)
    assert reg.get("graph_id"), reg
    gid = compute_graph_id(graph_dir)

    rules = ScopeRules(
        core_pages=["NoteA", "NoteB"],
        progressive_pages=[],
        reference_pages=[],
        catalog_only_pages=["CatalogOnly"],
        exclude_pages=["PrivateExcluded"],
    )
    save_persisted_rules(paths.data_root, gid, rules)

    conn = open_store(paths.state_db)
    try:
        # Register catalog_state
        for pg, st in [
            ("NoteA", "core"),
            ("NoteB", "core"),
            ("CatalogOnly", "catalog_only"),
            ("PrivateExcluded", "exclude"),
        ]:
            conn.execute(
                "INSERT OR REPLACE INTO catalog_state (graph_id, page, scope_state, primary_fingerprint, status) "
                "VALUES (?, ?, ?, 'fp1', 'ok')",
                (gid, pg, st),
            )

        bad_t = "</script><script>alert(1)</script><img src=x onerror=alert(2)>" if xss else ""
        items = [
            # Formal (non-correction)
            ("11111111-1111-1111-1111-111111111101", "topic_alpha", f"Formal Principle {bad_t}", "FULL_BODY_FORMAL_SECRET_MARKER_01", "principle", "active", "NoteA", "2026-06-01T01:00:00Z"),
            ("11111111-1111-1111-1111-111111111102", "topic_alpha", "Formal Experience 2", "Body formal exp 2", "experience", "active", "NoteB", "2026-06-01T02:00:00Z"),
            # Manual correction (active)
            ("11111111-1111-1111-1111-111111111103", "topic_alpha", "Manual Correction 1", "Body correction 1", "manual_correction", "active", "NoteA", "2026-06-01T03:00:00Z"),
            # Candidate via status='candidate' (v0.13.1 regression!) with candidate-ONLY topics
            ("11111111-1111-1111-1111-111111111104", "topic_cand_only_1", f"Candidate One {bad_t}", "FULL_BODY_CAND_MARKER_04", "experience", "candidate", "NoteA", "2026-06-01T04:00:00Z"),
            ("11111111-1111-1111-1111-111111111105", "topic_cand_only_2", "Candidate Two", "Body cand 2", "experience", "candidate", "__dialogue__", "2026-06-01T05:00:00Z"),
            # Candidate via kind='ai_inference' and status='active'
            ("11111111-1111-1111-1111-111111111106", "topic_cand_only_3", "AI Candidate Active", "Body cand active", "ai_inference", "active", "__dialogue__", "2026-06-01T06:00:00Z"),
            # Needs review (stale)
            ("11111111-1111-1111-1111-111111111107", "topic_stale_only", "Stale Item", "Body stale", "principle", "stale", "NoteA", "2026-06-01T07:00:00Z"),
            # Superseded & withdrawn
            ("11111111-1111-1111-1111-111111111108", "topic_alpha", "Old Superseded", "Body old", "principle", "superseded", "NoteA", "2026-05-01T00:00:00Z"),
            ("11111111-1111-1111-1111-111111111109", "topic_alpha", "Withdrawn Item", "Body withdrawn", "principle", "withdrawn", "NoteB", "2026-05-02T00:00:00Z"),
            # Isolated (must never leak)
            ("11111111-1111-1111-1111-111111111110", "topic_isolated_secret", "ISOLATED_TITLE_NEVER_SHOW", "ISOLATED_BODY_NEVER_SHOW", "principle", "isolated", "NoteA", "2026-05-03T00:00:00Z"),
            # Excluded & catalog_only sources (must NEVER appear in counts, topics, HTML, JSON, links!)
            ("11111111-1111-1111-1111-111111111111", "topic_excluded_secret", "EXCLUDED_TITLE_NEVER_SHOW", "EXCLUDED_BODY_NEVER_SHOW", "principle", "active", "PrivateExcluded", "2026-06-02T00:00:00Z"),
            ("11111111-1111-1111-1111-111111111112", "topic_catalog_secret", "CATALOG_TITLE_NEVER_SHOW", "CATALOG_BODY_NEVER_SHOW", "principle", "candidate", "CatalogOnly", "2026-06-02T01:00:00Z"),
        ]
        for kid, tp, tit, con, knd, st, sp, ts in items:
            cond_j = json.dumps([f"Cond {bad_t}"]) if xss and kid.endswith("01") else "[]"
            exc_j = json.dumps(["Exc A"]) if kid.endswith("01") else "[]"
            sup_id = "11111111-1111-1111-1111-111111111108" if kid.endswith("01") else ""
            conn.execute(
                """
                INSERT INTO knowledge_items
                (knowledge_id, graph_id, topic, title, content, kind, status,
                 conditions_json, exceptions_json, created_at, updated_at, revision,
                 supersedes_id, evidence_scope)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, 'full')
                """,
                (kid, gid, tp, tit, con, knd, st, cond_j, exc_j, ts, ts, sup_id),
            )
            conn.execute(
                "INSERT INTO knowledge_sources (knowledge_id, graph_id, source_page, source_block_id, source_fingerprint, role) "
                "VALUES (?, ?, ?, '', 'fp1', 'primary')",
                (kid, gid, sp),
            )

        # Legacy manual_corrections row (tracked separately as correction_legacy, no double-count!)
        conn.execute(
            "INSERT INTO manual_corrections (graph_id, page, correction_text, isolated) VALUES (?, 'NoteA', 'legacy fix', 0)",
            (gid,),
        )
        conn.execute(
            "INSERT INTO manual_corrections (graph_id, page, correction_text, isolated) VALUES (?, 'PrivateExcluded', 'excluded fix', 0)",
            (gid,),
        )
        # Seed a cue on formal item
        conn.execute(
            "INSERT INTO knowledge_cues (cue_id, knowledge_id, graph_id, cue_kind, cue_text, cue_norm, fact_hash, status, created_at) "
            "VALUES ('cue1', '11111111-1111-1111-1111-111111111101', ?, 'phenomenon_cue', 'example symptom', 'example symptom', 'fh1', 'active', '2026-06-01T01:00:00Z')",
            (gid,),
        )
        conn.commit()

        # Authorized-to-authorized AND authorized-to-excluded links
        set_concept_link(
            conn, paths, gid,
            from_id="11111111-1111-1111-1111-111111111101",
            to_target="11111111-1111-1111-1111-111111111104",
            role="related",
            effective_rules=rules,
        )
    finally:
        conn.close()

    # Manually inject a forbidden link to excluded item directly into sidecar to verify runtime filtering
    lp = paths.data_root / "concept_links" / f"{gid}.json"
    ldata = json.loads(lp.read_text(encoding="utf-8"))
    ldata["links"].append({
        "from_id": "11111111-1111-1111-1111-111111111101",
        "to_target": "11111111-1111-1111-1111-111111111111",
        "to_kind": "knowledge_id",
        "role": "related",
        "basis": "user_confirmed",
    })
    lp.write_text(json.dumps(ldata, ensure_ascii=False), encoding="utf-8")

    # Seed checkpoints (authorized paused task, restricted task, custom statuses)
    save_checkpoint(
        paths,
        graph_id=gid,
        task_id="task-auth-paused",
        topic="topic_alpha",
        goal="Review authorized study batch",
        status="paused_batch1_done",
        pause_reason="Waiting for next reading session",
        next_step="Read NoteB next",
        knowledge_ids=["11111111-1111-1111-1111-111111111101"],
        agent="tester",
    )
    save_checkpoint(
        paths,
        graph_id=gid,
        task_id="task-restricted",
        topic="topic_alpha",
        goal="SECRET_TASK_GOAL_MUST_HIDE",
        status="active_formal",
        pause_reason="SECRET_PAUSE_MUST_HIDE",
        knowledge_ids=["11111111-1111-1111-1111-111111111111"],
        agent="tester",
    )
    save_checkpoint(
        paths,
        graph_id=gid,
        task_id="task-blind-verify",
        topic="topic_alpha",
        goal="Blind test pass",
        status="ready_for_blind_test",
        agent="tester",
    )
    save_checkpoint(
        paths,
        graph_id=gid,
        task_id="task-mystery",
        topic="topic_alpha",
        goal="Mystery custom status",
        status="custom_vendor_flag",
        agent="tester",
    )
    return paths, gid


class TestV0140StatsAndMemory(unittest.TestCase):
    def test_classify_task_bucket(self) -> None:
        self.assertEqual(classify_task_bucket("active"), "active")
        self.assertEqual(classify_task_bucket("active_formal"), "active")
        self.assertEqual(classify_task_bucket("paused_batch1_done"), "paused")
        self.assertEqual(classify_task_bucket("ready_for_blind_test"), "waiting_verify")
        self.assertEqual(classify_task_bucket("waiting_review"), "waiting_verify")
        self.assertEqual(classify_task_bucket("completed"), "completed")
        self.assertEqual(classify_task_bucket("done"), "completed")
        self.assertEqual(classify_task_bucket("custom_vendor_flag"), "other")
        self.assertEqual(classify_task_bucket(""), "other")

    def test_stats_parity_across_cli_dashboard_and_memory(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "vault_a"
            gdir = Path(td) / "notes_a"
            paths, gid = _seed_vault(root, gdir, alias="alpha", xss=True)

            # 1) Plain `status`
            rc, out, err = _run_cli("status", data_root=root)
            self.assertEqual(rc, 0, err + out)
            st_json = json.loads(out)
            k = st_json["knowledge"]
            self.assertTrue(k["available"])
            self.assertEqual(k["formal_excl_correction"], 2)
            self.assertEqual(k["correction"], 1)
            self.assertEqual(k["formal"], 3)
            self.assertEqual(k["correction_legacy"], 1)
            self.assertEqual(k["candidate"], 3)  # 2 status='candidate' + 1 active ai_inference
            self.assertEqual(k["current_total"], 6)
            self.assertEqual(k["needs_review"], 1)
            self.assertEqual(k["superseded"], 1)
            self.assertEqual(k["withdrawn"], 1)
            self.assertEqual(k["all_records_total"], 9)  # excludes isolated, excluded, catalog_only
            # Topics across ALL current authorized items: alpha, cand_only_1, cand_only_2, cand_only_3
            self.assertEqual(k["topics"], 4)
            self.assertEqual(k["topics_formal"], 1)
            self.assertEqual(k["topics_candidate"], 3)

            # 2) `status --summary --json` (must redact full paths!)
            rc, out, err = _run_cli("status", "--summary", "--json", data_root=root)
            self.assertEqual(rc, 0, err + out)
            sum_json = json.loads(out)
            self.assertEqual(sum_json["knowledge"]["current_total"], 6)
            self.assertEqual(sum_json["knowledge"]["candidate"], 3)
            self.assertEqual(sum_json["knowledge"]["topics"], 4)
            self.assertNotIn("data_root_full", sum_json["vault"])
            self.assertNotIn(str(root), sum_json["summary"])

            # 3) Tasks visibility: authorized shows real pause_reason; restricted hides secrets
            tasks_list = sum_json["tasks"]["items"]
            by_tid = {t["task_id"]: t for t in tasks_list}
            self.assertEqual(by_tid["task-auth-paused"]["status_bucket"], "paused")
            self.assertEqual(by_tid["task-auth-paused"]["pause_reason"], "Waiting for next reading session")
            self.assertFalse(by_tid["task-auth-paused"]["restricted"])
            self.assertTrue(by_tid["task-restricted"]["restricted"])
            self.assertNotIn("SECRET_TASK_GOAL_MUST_HIDE", json.dumps(by_tid["task-restricted"]))
            self.assertNotIn("SECRET_PAUSE_MUST_HIDE", json.dumps(by_tid["task-restricted"]))
            self.assertEqual(by_tid["task-blind-verify"]["status_bucket"], "waiting_verify")
            self.assertEqual(by_tid["task-mystery"]["status_bucket"], "other")

            # 4) `dashboard --with-memory` (creates linked files + full paths in private HTML only)
            rc, out, err = _run_cli("dashboard", "--with-memory", data_root=root)
            self.assertEqual(rc, 0, err + out)
            d_resp = json.loads(out)
            self.assertTrue(d_resp["ok"])
            dash_path = Path(d_resp["path"])
            mem_path = Path(d_resp["memory_path"])
            self.assertTrue(dash_path.is_file())
            self.assertTrue(mem_path.is_file())

            dash_html = dash_path.read_text(encoding="utf-8")
            mem_html = mem_path.read_text(encoding="utf-8")

            # Plain dashboard has full local path, links memory, NEVER embeds full knowledge body!
            self.assertIn(mem_path.name, dash_html)
            self.assertIn("data_root_full", dash_html)
            self.assertNotIn("FULL_BODY_FORMAL_SECRET_MARKER_01", dash_html)
            self.assertNotIn("FULL_BODY_CAND_MARKER_04", dash_html)
            self.assertNotIn("EXCLUDED_TITLE_NEVER_SHOW", dash_html)
            self.assertNotIn("CATALOG_TITLE_NEVER_SHOW", dash_html)
            self.assertNotIn("ISOLATED_TITLE_NEVER_SHOW", dash_html)

            # Memory HTML has authorized full body, cross-link back, zero excluded/catalog/isolated leak!
            self.assertIn(dash_path.name, mem_html)
            self.assertIn("FULL_BODY_FORMAL_SECRET_MARKER_01", mem_html)
            self.assertIn("FULL_BODY_CAND_MARKER_04", mem_html)
            self.assertNotIn("EXCLUDED_TITLE_NEVER_SHOW", mem_html)
            self.assertNotIn("EXCLUDED_BODY_NEVER_SHOW", mem_html)
            self.assertNotIn("CATALOG_TITLE_NEVER_SHOW", mem_html)
            self.assertNotIn("ISOLATED_TITLE_NEVER_SHOW", mem_html)
            self.assertNotIn("topic_excluded_secret", mem_html)
            self.assertNotIn("topic_catalog_secret", mem_html)
            self.assertNotIn("topic_isolated_secret", mem_html)
            # Forbidden link to excluded item must be stripped!
            self.assertNotIn("11111111-1111-1111-1111-111111111111", mem_html)

            # XSS & CSP checks on BOTH HTMLs
            for html_doc in (dash_html, mem_html):
                self.assertIn("script-src 'sha256-", html_doc)
                self.assertNotIn("</script><script>alert(1)</script>", html_doc)
                self.assertNotIn("<img src=x onerror=alert(2)>", html_doc)
                # Zero external resources
                self.assertIsNone(re.search(r'(?:src|href)=["\']https?://', html_doc, re.I))

            # Memory snapshot counts match status exactly
            mem_snap = collect_memory_snapshot(paths, graph_arg="alpha")
            self.assertEqual(mem_snap["counts"]["current_total"], 6)
            self.assertEqual(mem_snap["counts"]["candidate"], 3)
            self.assertEqual(mem_snap["counts"]["topics"], 4)

            # 5) Recall unaffected for active & candidate items
            rc, out, err = _run_cli("recall", "--cards", "--include-candidates", "--query", "Candidate", "--limit", "10", data_root=root)
            self.assertEqual(rc, 0, err + out)
            rec = json.loads(out)
            self.assertTrue(any("Candidate One" in str(it.get("t", "")) for it in rec.get("candidates", [])))
            self.assertEqual(len(rec.get("candidates", [])), 3)

            # 6) Owned-snapshot cleanup deletes ONLY dashboard_*.html / memory_*.html
            unrelated = paths.cache_root / "keep_me.html"
            unrelated.write_text("<html>keep</html>", encoding="utf-8")
            cl_res = clean_owned_snapshots(paths)
            self.assertEqual(cl_res["removed_count"], 2)
            self.assertFalse(dash_path.exists())
            self.assertFalse(mem_path.exists())
            self.assertTrue(unrelated.is_file())

    def test_corrupt_rules_never_fake_zero(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "vault_bad"
            gdir = Path(td) / "notes_bad"
            paths, gid = _seed_vault(root, gdir, alias="bad")
            cnt = _safe_knowledge_counts(paths, gid, effective_rules=None, rules_unreadable=True)
            self.assertFalse(cnt["available"])
            self.assertEqual(cnt["stats_error"], "rules_unreadable")

    def test_session_readonly_blocks_writes_and_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "vault_ro"
            gdir = Path(td) / "notes_ro"
            paths, _gid = _seed_vault(root, gdir, alias="ro")

            rc, out, err = _run_cli("memory", "--session-readonly", data_root=root)
            self.assertEqual(rc, 0, err + out)
            m_ro = json.loads(out)
            self.assertEqual(m_ro["status"], "session_readonly_text_only")
            self.assertEqual(m_ro["counts"]["current_total"], 6)
            self.assertFalse(list(paths.cache_root.glob("memory_*.html")))

            rc, out, err = _run_cli("dashboard", "--clean-snapshots", "--session-readonly", data_root=root)
            self.assertEqual(rc, 2)
            self.assertEqual(json.loads(out)["status"], "session_readonly")

            rc, out, err = _run_cli("memory", "--clean-snapshots", "--session-readonly", data_root=root)
            self.assertEqual(rc, 2)
            self.assertEqual(json.loads(out)["status"], "session_readonly")

    def test_refuse_repo_output_path(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "vault_repo"
            gdir = Path(td) / "notes_repo"
            paths, _gid = _seed_vault(root, gdir, alias="rp")
            snap = collect_memory_snapshot(paths)
            ok, info = write_memory_browser(paths, snap, out_path=REPO_ROOT / "bad_mem.html")
            self.assertFalse(ok)
            self.assertEqual(info["error"], "refuse_memory_inside_repo")

    def test_multivault_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root_a = Path(td) / "va"
            root_b = Path(td) / "vb"
            _seed_vault(root_a, Path(td) / "ga", alias="alpha")
            paths_b, gid_b = _seed_vault(root_b, Path(td) / "gb", alias="beta")
            # Add one extra candidate only to vault B (with valid provenance)
            conn = open_store(paths_b.state_db)
            conn.execute(
                "INSERT INTO knowledge_items (knowledge_id, graph_id, topic, title, content, kind, status, created_at, updated_at, revision) "
                "VALUES ('22222222-2222-2222-2222-222222222299', ?, 'topic_only_b', 'Only B Item', 'Only B Body', 'experience', 'candidate', '2026-06-05T00:00:00Z', '2026-06-05T00:00:00Z', 1)",
                (gid_b,),
            )
            conn.execute(
                "INSERT INTO knowledge_sources (knowledge_id, graph_id, source_page, source_block_id, source_fingerprint, role) "
                "VALUES ('22222222-2222-2222-2222-222222222299', ?, 'NoteA', '', 'fp1', 'primary')",
                (gid_b,),
            )
            conn.commit()
            conn.close()

            rc_a, out_a, _ = _run_cli("dashboard", "--with-memory", data_root=root_a)
            rc_b, out_b, _ = _run_cli("dashboard", "--with-memory", data_root=root_b)
            self.assertEqual(rc_a, 0)
            self.assertEqual(rc_b, 0)
            da, db = json.loads(out_a), json.loads(out_b)
            self.assertNotEqual(da["instance_short"], db["instance_short"])
            self.assertNotEqual(da["path"], db["path"])
            self.assertNotIn("Only B Body", Path(da["memory_path"]).read_text(encoding="utf-8"))
            self.assertIn("Only B Body", Path(db["memory_path"]).read_text(encoding="utf-8"))

    def test_max_items_truncation_honest(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "vault_tr"
            gdir = Path(td) / "notes_tr"
            paths, gid = _seed_vault(root, gdir, alias="tr")
            conn = open_store(paths.state_db)
            for i in range(60):
                kid = f"33333333-3333-3333-3333-{i:012d}"
                conn.execute(
                    "INSERT INTO knowledge_items (knowledge_id, graph_id, topic, title, content, kind, status, created_at, updated_at, revision) "
                    "VALUES (?, ?, 'bulk_topic', ?, 'bulk body', 'experience', 'candidate', '2026-06-01T00:00:00Z', '2026-06-01T00:00:00Z', 1)",
                    (kid, gid, f"Bulk {i}"),
                )
                conn.execute(
                    "INSERT INTO knowledge_sources (knowledge_id, graph_id, source_page, source_block_id, source_fingerprint, role) "
                    "VALUES (?, ?, 'NoteA', '', 'fp1', 'primary')",
                    (kid, gid),
                )
            conn.commit()
            conn.close()
            snap = collect_memory_snapshot(paths, max_items=50)
            self.assertTrue(snap["truncated"])
            self.assertEqual(len(snap["items"]), 50)
            # Full count still accurately reflects all 66 authorized current items!
            self.assertEqual(snap["counts"]["current_total"], 66)
            # Post-truncation items must have zero dangling links
            kept_ids = {it["id"] for it in snap["items"]}
            for it in snap["items"]:
                for lk in it["links"]:
                    self.assertIn(lk["to_id"], kept_ids)

    def test_p1_fail_closed_provenance_images_rules_and_approval(self) -> None:
        from lindy_assistant.knowledge import USER_APPROVAL_NOTE_MARKER
        from lindy_assistant.scope import graph_rules_path

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "vault_sec"
            gdir = Path(td) / "notes_sec"
            paths, gid = _seed_vault(root, gdir, alias="sec")
            conn = open_store(paths.state_db)
            # 1) Orphan item (no knowledge_sources) -> MUST NOT count or render
            conn.execute(
                "INSERT INTO knowledge_items (knowledge_id, graph_id, topic, title, content, kind, status, created_at, updated_at, revision) "
                "VALUES ('44444444-4444-4444-4444-000000000001', ?, 'orphan_tp', 'ORPHAN_SECRET', 'ORPHAN_BODY', 'principle', 'active', '2026-06-01T00:00:00Z', '2026-06-01T00:00:00Z', 1)",
                (gid,),
            )
            # 2) Item referencing page missing from catalog_state -> MUST NOT count or render
            conn.execute(
                "INSERT INTO knowledge_items (knowledge_id, graph_id, topic, title, content, kind, status, created_at, updated_at, revision) "
                "VALUES ('44444444-4444-4444-4444-000000000002', ?, 'nocat_tp', 'NOCAT_SECRET', 'NOCAT_BODY', 'principle', 'active', '2026-06-01T00:00:00Z', '2026-06-01T00:00:00Z', 1)",
                (gid,),
            )
            conn.execute(
                "INSERT INTO knowledge_sources (knowledge_id, graph_id, source_page, source_block_id, source_fingerprint, role) "
                "VALUES ('44444444-4444-4444-4444-000000000002', ?, 'MissingCatalogPage', '', 'fp1', 'primary')",
                (gid,),
            )
            # 3) Item with changed image_evidence -> MUST NOT count or render
            conn.execute(
                "INSERT INTO knowledge_items (knowledge_id, graph_id, topic, title, content, kind, status, created_at, updated_at, revision) "
                "VALUES ('44444444-4444-4444-4444-000000000003', ?, 'img_tp', 'STALE_IMG_SECRET', 'STALE_IMG_BODY', 'principle', 'active', '2026-06-01T00:00:00Z', '2026-06-01T00:00:00Z', 1)",
                (gid,),
            )
            conn.execute(
                "INSERT INTO knowledge_sources (knowledge_id, graph_id, source_page, source_block_id, source_fingerprint, role) "
                "VALUES ('44444444-4444-4444-4444-000000000003', ?, 'NoteA', '', 'fp1', 'primary')",
                (gid,),
            )
            conn.execute(
                "INSERT INTO image_evidence (knowledge_id, graph_id, source_page, source_block_id, relative_path, size_bytes, mtime_ns, content_hash, verified_at, evidence_status) "
                "VALUES ('44444444-4444-4444-4444-000000000003', ?, 'NoteA', '', 'assets/a.png', 10, 1, 'h1', '2026-06-01T00:00:00Z', 'changed')",
                (gid,),
            )
            # 4) User-approved active ai_inference -> MUST count as formal_excl_correction!
            conn.execute(
                "INSERT INTO knowledge_items (knowledge_id, graph_id, topic, title, content, kind, status, unverified_notes_json, created_at, updated_at, revision) "
                "VALUES ('44444444-4444-4444-4444-000000000004', ?, 'topic_alpha', 'Approved AI Principle', 'Body ok', 'ai_inference', 'active', ?, '2026-06-01T00:00:00Z', '2026-06-01T00:00:00Z', 1)",
                (gid, json.dumps([USER_APPROVAL_NOTE_MARKER])),
            )
            conn.execute(
                "INSERT INTO knowledge_sources (knowledge_id, graph_id, source_page, source_block_id, source_fingerprint, role) "
                "VALUES ('44444444-4444-4444-4444-000000000004', ?, 'NoteA', '', 'fp1', 'primary')",
                (gid,),
            )
            # 5) Legacy manual_correction on page missing from catalog_state -> MUST NOT count
            conn.execute(
                "INSERT INTO manual_corrections (graph_id, page, correction_text, isolated) VALUES (?, 'MissingCatalogPage', 'should skip', 0)",
                (gid,),
            )
            conn.commit()
            conn.close()

            mem_s = collect_memory_snapshot(paths, graph_arg="sec")
            self.assertEqual(mem_s["counts"]["formal_excl_correction"], 3)  # 2 seeded + 1 user-approved AI
            self.assertEqual(mem_s["counts"]["candidate"], 3)
            self.assertEqual(mem_s["counts"]["current_total"], 7)
            mem_titles = {it["title"] for it in mem_s["items"]}
            self.assertNotIn("ORPHAN_SECRET", mem_titles)
            self.assertNotIn("NOCAT_SECRET", mem_titles)
            self.assertNotIn("STALE_IMG_SECRET", mem_titles)
            self.assertIn("Approved AI Principle", mem_titles)

            cnt_s = _safe_knowledge_counts(paths, gid)
            self.assertEqual(cnt_s["correction_legacy"], 1)  # only NoteA, not PrivateExcluded or MissingCatalogPage

            # Unknown --graph MUST fail closed (never fall back to default graph)
            rc_u, out_u, _ = _run_cli("status", "--graph", "does-not-exist", data_root=root)
            self.assertEqual(rc_u, 2)
            self.assertEqual(json.loads(out_u)["error"], "graph_not_found")
            self.assertEqual(collect_memory_snapshot(paths, graph_arg="does-not-exist")["error"], "graph_not_found")
            self.assertFalse(collect_runtime_status(paths, graph_arg="does-not-exist")["knowledge"]["available"])

            # Unexpectedly deleted persisted rules -> MUST fail closed everywhere!
            conn = open_store(paths.state_db)
            conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, '1')", (f"rules_persisted:{gid}",))
            conn.commit()
            conn.close()
            rp = graph_rules_path(paths.data_root, gid)
            if rp.is_file():
                rp.unlink()

            mem_miss = collect_memory_snapshot(paths, graph_arg="sec")
            self.assertFalse(mem_miss["available"])
            self.assertEqual(mem_miss["error"], "rules_missing_unexpectedly")
            self.assertEqual(mem_miss["items"], [])
            rs_miss = collect_runtime_status(paths, graph_arg="sec")
            self.assertFalse(rs_miss["knowledge"]["available"])
            self.assertEqual(rs_miss["knowledge"]["stats_error"], "rules_missing_unexpectedly")
            rc_m, out_m, _ = _run_cli("status", "--graph", "sec", data_root=root)
            self.assertEqual(rc_m, 0)
            self.assertFalse(json.loads(out_m)["knowledge"]["available"])
            self.assertEqual(json.loads(out_m)["knowledge"]["stats_error"], "rules_missing_unexpectedly")

    def test_snapshot_ownership_anti_misdelete_and_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root_a = Path(td) / "va"
            root_b = Path(td) / "vb"
            paths_a, _ga = _seed_vault(root_a, Path(td) / "ga", alias="alpha")
            paths_b, _gb = _seed_vault(root_b, Path(td) / "gb", alias="beta")

            # Generate legitimate verified snapshots for A
            rc_a, out_a, err_a = _run_cli("dashboard", "--with-memory", data_root=root_a)
            self.assertEqual(rc_a, 0, err_a + out_a)
            da = json.loads(out_a)
            dash_a = Path(da["path"])
            mem_a = Path(da["memory_path"])
            self.assertTrue(dash_a.is_file() and mem_a.is_file())

            # Refreshing OWN snapshot MUST succeed
            rc_a2, out_a2, _ = _run_cli("dashboard", "--with-memory", data_root=root_a)
            self.assertEqual(rc_a2, 0, out_a2)

            # Generate B's snapshot and copy it into A's cache_root (simulating shared cache dir)
            rc_b, out_b, _ = _run_cli("dashboard", "--with-memory", data_root=root_b)
            self.assertEqual(rc_b, 0)
            db = json.loads(out_b)
            other_copy = paths_a.cache_root / Path(db["memory_path"]).name
            other_copy.write_text(Path(db["memory_path"]).read_text(encoding="utf-8"), encoding="utf-8")

            # Create user/loose-regex/legacy/forged HTML files in A's cache_root
            user_html = paths_a.cache_root / "my_notes.html"
            user_html.write_text("<html><body>personal</body></html>", encoding="utf-8")
            loose_backup = paths_a.cache_root / "memory_backup.html"
            loose_backup.write_text("<html><body>manual backup</body></html>", encoding="utf-8")
            loose_personal = paths_a.cache_root / "memory_personal.html"
            loose_personal.write_text("<html><body>personal</body></html>", encoding="utf-8")
            loose_old = paths_a.cache_root / "dashboard_old.html"
            loose_old.write_text("<html><body>old</body></html>", encoding="utf-8")

            # Dry-run under --session-readonly MUST succeed & delete nothing!
            rc_dr, out_dr, _ = _run_cli("memory", "--clean-snapshots", "--dry-run", "--session-readonly", data_root=root_a)
            self.assertEqual(rc_dr, 0, out_dr)
            dr = json.loads(out_dr)
            self.assertTrue(dr["dry_run"])
            self.assertEqual(sorted(dr["would_remove"]), sorted([dash_a.name, mem_a.name]))
            self.assertEqual(dr["removed_count"], 0)
            self.assertTrue(dash_a.is_file() and mem_a.is_file())
            skipped_names = {s["name"] for s in dr["skipped"]}
            self.assertIn("memory_backup.html", skipped_names)
            self.assertIn("memory_personal.html", skipped_names)
            self.assertIn("dashboard_old.html", skipped_names)
            self.assertIn(other_copy.name, skipped_names)

            # Real clean deletes ONLY A's verified snapshots!
            cl = clean_owned_snapshots(paths_a)
            self.assertTrue(cl["ok"])
            self.assertEqual(sorted(cl["removed"]), sorted([dash_a.name, mem_a.name]))
            self.assertFalse(dash_a.exists() or mem_a.exists())
            for keep in (user_html, loose_backup, loose_personal, loose_old, other_copy):
                self.assertTrue(keep.is_file(), f"Must NOT delete {keep.name}")

            # Repeat clean is idempotent (0 removed)
            cl2 = clean_owned_snapshots(paths_a)
            self.assertTrue(cl2["ok"])
            self.assertEqual(cl2["removed_count"], 0)

            # Forged/corrupt owner tag inside exact filename MUST be skipped AND refuse overwrite!
            dash_a.write_text(
                '<!doctype html><html><head>'
                '<meta name="lindy-snapshot" content="dashboard">'
                f'<meta name="lindy-instance" content="{da["instance_short"]}">'
                '<meta name="lindy-schema" content="lindy.dashboard/1">'
                '<meta name="lindy-owner" content="00000000000000000000">'
                '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'">'
                '</head><body>forged</body></html>',
                encoding="utf-8",
            )
            # Legacy snapshot missing lindy-owner meta MUST be skipped AND refuse overwrite!
            mem_a.write_text(
                '<!doctype html><html><head>'
                '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'">'
                '</head><body>legacy</body></html>',
                encoding="utf-8",
            )
            cl3 = clean_owned_snapshots(paths_a)
            self.assertEqual(cl3["removed_count"], 0)
            self.assertTrue(dash_a.is_file() and mem_a.is_file())
            # Normal write refuses to overwrite unowned/forged/legacy files!
            ok_ow_d, info_ow_d = write_dashboard_snapshot(paths_a, collect_runtime_status(paths_a), out_path=dash_a)
            self.assertFalse(ok_ow_d)
            self.assertEqual(info_ow_d["error"], "refuse_overwrite_unowned_file")
            ok_ow_m, info_ow_m = write_memory_browser(paths_a, collect_memory_snapshot(paths_a), out_path=mem_a)
            self.assertFalse(ok_ow_m)
            self.assertEqual(info_ow_m["error"], "refuse_overwrite_unowned_file")
            # Anti-overwrite on user personal file via --out
            ok_u, info_u = write_memory_browser(paths_a, collect_memory_snapshot(paths_a), out_path=user_html)
            self.assertFalse(ok_u)
            self.assertEqual(info_u["error"], "refuse_overwrite_unowned_file")
            self.assertIn("personal", user_html.read_text(encoding="utf-8"))

            # dashboard --with-memory MUST NOT partially write memory HTML if dashboard target is unowned!
            mem_a.unlink()
            rc_pw, out_pw, _ = _run_cli("dashboard", "--with-memory", "--out", str(dash_a), data_root=root_a)
            self.assertEqual(rc_pw, 2)
            self.assertEqual(json.loads(out_pw)["error"], "refuse_overwrite_unowned_file")
            self.assertFalse(mem_a.exists())

            # Uninitialized vault deletes NOTHING
            uninit_paths = resolve_paths(str(Path(td) / "uninit_v"))
            cl_u = clean_owned_snapshots(uninit_paths)
            self.assertTrue(cl_u["ok"])
            self.assertEqual(cl_u["removed_count"], 0)
            self.assertEqual(cl_u.get("reason"), "uninitialized_instance")

            # Missing cache dir succeeds cleanly with 0 removed
            empty_cache_paths = resolve_paths(str(Path(td) / "nocache_v"))
            ensure_dirs(empty_cache_paths)
            ensure_instance_id(empty_cache_paths)
            if empty_cache_paths.cache_root.exists():
                import shutil as _sh
                _sh.rmtree(empty_cache_paths.cache_root)
            cl_e = clean_owned_snapshots(empty_cache_paths)
            self.assertTrue(cl_e["ok"])
            self.assertEqual(cl_e["removed_count"], 0)

    def test_keyset_full_history_walk_and_full_search_over_5000(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "vault_big"
            gdir = Path(td) / "notes_big"
            paths, gid = _seed_vault(root, gdir, alias="big")
            conn = open_store(paths.state_db)
            total_extra = 5200
            rows, srcs = [], []
            for i in range(total_extra):
                kid = f"55555555-5555-5555-5555-{i:012d}"
                # Intentionally create clusters of IDENTICAL timestamps to verify tie-breaking!
                day = (i // 200) + 1
                ts = f"2025-{(day // 28) + 1:02d}-{(day % 28) + 1:02d}T12:00:00Z"
                if i == 0:
                    tit, con = "SENTINEL_EARLIEST_ITEM", "needle_earliest_unique_token_xyz"
                    ts = "2024-01-01T00:00:00Z"
                elif i == total_extra // 2:
                    tit, con = "SENTINEL_MIDDLE_ITEM", "middle body"
                    ts = "2025-06-15T12:00:00Z"
                elif i == total_extra - 1:
                    tit, con = "SENTINEL_LATEST_ITEM", "latest body"
                    ts = "2026-12-30T23:59:59Z"
                else:
                    tit, con = f"History Item {i}", f"compact body {i}"
                sp = "PrivateExcluded" if i in (10, 2599, 5190) else "NoteA"
                rows.append((kid, gid, f"tp_{i % 10}", tit, con, "experience", "candidate", "[]", "[]", ts, ts, 1, "", "full"))
                srcs.append((kid, gid, sp, "", "fp1", "primary"))
            conn.executemany(
                "INSERT INTO knowledge_items (knowledge_id,graph_id,topic,title,content,kind,status,conditions_json,exceptions_json,created_at,updated_at,revision,supersedes_id,evidence_scope) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                rows,
            )
            conn.executemany(
                "INSERT INTO knowledge_sources (knowledge_id,graph_id,source_page,source_block_id,source_fingerprint,role) VALUES (?,?,?,?,?,?)",
                srcs,
            )
            conn.commit()
            # Link latest sentinel to earliest sentinel (tests unloaded authorized link!)
            set_concept_link(
                conn, paths, gid,
                from_id=f"55555555-5555-5555-5555-{total_extra - 1:012d}",
                to_target="55555555-5555-5555-5555-000000000000",
                role="related",
            )
            conn.close()

            # Walk ALL authorized current items in batches of 1000 via keyset cursor
            seen_ids: set[str] = set()
            seen_titles: set[str] = set()
            cursor = ""
            batches = 0
            first_snap = None
            while True:
                sn = collect_memory_snapshot(paths, status_filter="current", before_cursor=cursor, max_items=1000)
                self.assertTrue(sn["available"], sn.get("error"))
                if first_snap is None:
                    first_snap = sn
                batches += 1
                self.assertLessEqual(len(sn["items"]), 1000)
                for it in sn["items"]:
                    self.assertNotIn(it["id"], seen_ids, f"Duplicate item {it['id']} across batches!")
                    seen_ids.add(it["id"])
                    seen_titles.add(it["title"])
                if not sn["has_more"]:
                    break
                self.assertTrue(sn["next_cursor"])
                cursor = sn["next_cursor"]
                self.assertLessEqual(batches, 10)

            assert first_snap is not None
            self.assertEqual(batches, 6)
            self.assertEqual(len(seen_ids), first_snap["counts"]["current_total"])
            self.assertEqual(len(seen_ids), 6 + total_extra - 3)  # 3 excluded rows MUST be absent!
            self.assertIn("SENTINEL_EARLIEST_ITEM", seen_titles)
            self.assertIn("SENTINEL_MIDDLE_ITEM", seen_titles)
            self.assertIn("SENTINEL_LATEST_ITEM", seen_titles)
            self.assertNotIn("EXCLUDED_TITLE_NEVER_SHOW", seen_titles)

            # First batch contains latest sentinel linking to unloaded earliest sentinel honestly!
            latest_it = next(it for it in first_snap["items"] if it["title"] == "SENTINEL_LATEST_ITEM")
            self.assertTrue(any(lk.get("unloaded") and lk.get("short_id") == "55555555" for lk in latest_it["links"]))

            # Full-vault SQL search finds the EARLIEST item beyond position 5,000!
            srch = collect_memory_snapshot(paths, query_text="needle_earliest_unique_token_xyz", max_items=50)
            self.assertEqual(srch["scope_mode"], "full_search")
            self.assertEqual(len(srch["items"]), 1)
            self.assertEqual(srch["items"][0]["title"], "SENTINEL_EARLIEST_ITEM")
            self.assertFalse(srch["has_more"])

            # Invalid cursor fails closed via CLI (exit 2)
            rc_c, out_c, _ = _run_cli("memory", "--before-cursor", "not-valid-cursor!!!", data_root=root)
            self.assertEqual(rc_c, 2)
            self.assertEqual(json.loads(out_c)["error"], "invalid_cursor")


if __name__ == "__main__":
    unittest.main()
