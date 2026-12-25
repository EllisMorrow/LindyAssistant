"""P3.1 real-multiprocess, provenance, checkpoint, revocation, and backup/restore tests (zero private data).

Covers:
1. Two independent processes sharing the same data_root (`instance_id` matches).
2. Agent A (`gemini`) ingests item -> Agent B (`codex`) recalls it with provenance (`created_by`, `kind`, `revision`).
3. Agent A records manual_correction -> Agent B cannot overwrite it via ingest.
4. Real concurrent subprocess writes (distinct items + duplicate idempotency + scan/recall/correct/ingest).
5. Real concurrent graph registrations (zero lost updates, valid JSON).
6. Stale dead-PID lock recovery (simulates crashed Agent leaving .lock file).
7. Multi-graph identity isolation (distinct graph_ids when running concurrently).
8. Instant rules revocation WITHOUT full re-scan + most-restrictive merge blocks looser CLI rules.
9. Same-name collision blocks Tine bypass in BOTH `auto` and explicit `tine` modes.
10. Cross-Agent checkpoint handoff, optimistic `expected_rev` conflict, and stale source detection.
11. Portable WAL-safe backup export, verify, corruption rejection, future-schema rejection,
    refuse overwrite without `--force`, and restore to fresh simulated new-computer directory
    preserving graph_id, knowledge_id, manual_correction, rules, and checkpoints.
12. Legacy schema v6 -> v7 migration with automatic `.bak-v6` backup.
13. Trial vs formal environment isolation.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = REPO_ROOT / "LindyAssistant" / "run_lindy.py"
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.fsutil import file_lock
from lindy_assistant.store import open_store


def spawn_cli(*args: str, env_extra: dict[str, str] | None = None) -> subprocess.Popen[str]:
    env = os.environ.copy()
    if env_extra:
        env.update(env_extra)
    return subprocess.Popen(
        [sys.executable, str(LAUNCHER), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        cwd=str(tempfile.gettempdir()),
        env=env,
    )


def run_cli(*args: str, env_extra: dict[str, str] | None = None) -> tuple[int, dict[str, object]]:
    proc = spawn_cli(*args, env_extra=env_extra)
    out, _ = proc.communicate(timeout=20)
    return proc.returncode, (json.loads(out) if out.strip() else {})


def main() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy_p3_1_") as tmp:
        root = Path(tmp)
        data_root = root / "shared_data"
        g1 = root / "graph_alpha"
        g2 = root / "graph_beta"
        (g1 / "pages").mkdir(parents=True)
        (g2 / "pages").mkdir(parents=True)

        (g1 / "pages" / "NoteA.md").write_text("- Alpha\n  - core insight alpha\n", encoding="utf-8")
        (g1 / "pages" / "NoteB.md").write_text("- Beta\n  - core insight beta\n", encoding="utf-8")
        (g2 / "pages" / "OtherX.md").write_text("- Other\n  - isolated graph beta\n", encoding="utf-8")

        rules_base = root / "rules_base.json"
        rules_base.write_text(json.dumps({"core_pages": ["NoteA", "NoteB"]}), encoding="utf-8")
        rules_revoke_b = root / "rules_revoke_b.json"
        rules_revoke_b.write_text(json.dumps({"core_pages": ["NoteA"], "exclude_pages": ["NoteB"]}), encoding="utf-8")

        # 1. Uninitialized status does NOT create directories/files; after graph-add, instance_id is shared & isolated from trial
        rc_s0, st0 = run_cli("status", "--data-root", str(data_root), "--json")
        uninit_clean = (rc_s0 == 0 and st0.get("initialized") is False and st0.get("env_state") == "missing_dir" and not data_root.exists())

        # Register graphs & persist baseline rules
        rc_g1, g1_info = run_cli("graph-add", "--path", str(g1), "--name", "Alpha", "--default", "--data-root", str(data_root), "--json")
        gid1 = str((g1_info.get("graph") or {}).get("graph_id", ""))
        rc_s1, st1 = run_cli("status", "--data-root", str(data_root), "--json")
        rc_s2, st2 = run_cli("status", "--data-root", str(data_root), "--json")
        rc_tr, st_tr = run_cli("status", "--trial", "--json")
        checks["shared_instance_id_and_trial_isolated"] = (
            uninit_clean
            and rc_s1 == 0
            and rc_s2 == 0
            and bool(st1.get("instance_id"))
            and st1.get("instance_id") == st2.get("instance_id")
            and st1.get("env_mode") == "custom"
            and rc_tr == 0
            and st_tr.get("env_mode") == "trial"
            and st_tr.get("instance_id") != st1.get("instance_id")
        )
        run_cli("rules-set", "--graph", "Alpha", "--rules", str(rules_base), "--data-root", str(data_root), "--json")
        run_cli("scan", "--graph", "Alpha", "--data-root", str(data_root), "--json")

        # Read NoteA fingerprint
        _, r_a = run_cli("read", "--graph", "Alpha", "--page", "NoteA", "--data-root", str(data_root), "--json")
        _, r_b = run_cli("read", "--graph", "Alpha", "--page", "NoteB", "--data-root", str(data_root), "--json")
        fp_a = str(r_a.get("fingerprint", ""))
        fp_b = str(r_b.get("fingerprint", ""))

        # 2. Agent A (gemini) writes ai_inference (now defaults to candidate!); Agent B (codex) recalls with provenance
        rc_ing, ing_out = run_cli(
            "ingest", "--graph", "Alpha", "--topic", "T1", "--title", "HintA",
            "--content", "Gemini inference about NoteA", "--kind", "ai_inference",
            "--source-page", "NoteA", "--source-fp", fp_a, "--agent", "gemini",
            "--data-root", str(data_root), "--json",
        )
        kid_a = str(ing_out.get("result", ""))
        rc_rec_f, rec_out_f = run_cli(
            "recall", "--graph", "Alpha", "--topic", "T1", "--data-root", str(data_root), "--json",
            env_extra={"LINDY_AGENT": "codex"},
        )
        rc_rec, rec_out = run_cli(
            "recall", "--graph", "Alpha", "--topic", "T1", "--include-candidates",
            "--data-root", str(data_root), "--json",
            env_extra={"LINDY_AGENT": "codex"},
        )
        recalled_cands = rec_out.get("candidates") or []
        checks["cross_agent_write_recall_with_provenance"] = (
            rc_g1 == 0
            and rc_ing == 0
            and rc_rec_f == 0
            and len(rec_out_f.get("items") or []) == 0
            and rc_rec == 0
            and len(recalled_cands) == 1
            and recalled_cands[0].get("created_by") == "gemini"
            and recalled_cands[0].get("kind") == "ai_inference"
            and recalled_cands[0].get("status") == "candidate"
            and recalled_cands[0].get("revision") == 1
        )

        # 3. Manual correction by Agent A cannot be overwritten by Agent B ingest
        rc_mc, mc_out = run_cli(
            "correct", "--graph", "Alpha", "--topic", "T1", "--title", "RuleA",
            "--content", "User explicit rule on NoteA", "--source-page", "NoteA",
            "--agent", "gemini", "--data-root", str(data_root), "--json",
        )
        mc_id = str(mc_out.get("knowledge_id", ""))
        rc_ow, ow_out = run_cli(
            "ingest", "--graph", "Alpha", "--topic", "T1", "--title", "RuleA",
            "--content", "Codex stale attempt", "--kind", "experience",
            "--source-page", "NoteA", "--source-fp", fp_a, "--agent", "codex",
            "--data-root", str(data_root), "--json",
        )
        checks["manual_correction_blocks_other_agent_overwrite"] = (
            rc_mc == 0
            and bool(mc_id)
            and rc_ow == 2
            and ow_out.get("result") == "protected_by_manual_correction"
        )

        # 4. Real concurrent subprocesses: duplicate idempotency + distinct writes + scan + recall
        dup_procs = [
            spawn_cli(
                "ingest", "--graph", "Alpha", "--topic", "T2", "--title", "DupItem",
                "--content", "Same body", "--kind", "experience",
                "--source-page", "NoteB", "--source-fp", fp_b, "--agent", f"agent-{i}",
                "--data-root", str(data_root), "--json",
            )
            for i in range(4)
        ]
        dist_procs = [
            spawn_cli(
                "ingest", "--graph", "Alpha", "--topic", "T2", "--title", f"Distinct{i}",
                "--content", f"Body {i}", "--kind", "experience",
                "--source-page", "NoteA", "--source-fp", fp_a, "--agent", f"worker-{i}",
                "--data-root", str(data_root), "--json",
            )
            for i in range(4)
        ]
        p_scan = spawn_cli("scan", "--graph", "Alpha", "--data-root", str(data_root), "--json")
        p_recall = spawn_cli("recall", "--graph", "Alpha", "--data-root", str(data_root), "--json")
        dup_results = []
        for p in dup_procs:
            out, _ = p.communicate(timeout=20)
            dup_results.append((p.returncode, json.loads(out) if out.strip() else {}))
        dist_results = []
        for p in dist_procs:
            out, _ = p.communicate(timeout=20)
            dist_results.append((p.returncode, json.loads(out) if out.strip() else {}))
        p_scan.communicate(timeout=20)
        p_recall.communicate(timeout=20)

        dup_ids = {r[1].get("result") for r in dup_results if r[0] == 0}
        dist_ok = all(r[0] == 0 for r in dist_results)
        _, rec_t2 = run_cli("recall", "--graph", "Alpha", "--topic", "T2", "--data-root", str(data_root), "--json")
        t2_titles = {it.get("title") for it in (rec_t2.get("items") or [])}
        checks["concurrent_multiprocess_idempotent_and_safe"] = (
            all(r[0] == 0 for r in dup_results)
            and len(dup_ids) == 1
            and dist_ok
            and {"DupItem", "Distinct0", "Distinct1", "Distinct2", "Distinct3"}.issubset(t2_titles)
            and p_scan.returncode == 0
            and p_recall.returncode == 0
        )

        # 5. Real concurrent graph registrations -> zero lost updates
        g_extras = []
        reg_procs = []
        for i in range(4):
            gp = root / f"graph_conc_{i}"
            (gp / "pages").mkdir(parents=True)
            (gp / "pages" / f"P{i}.md").write_text(f"- {i}\n", encoding="utf-8")
            g_extras.append(gp)
            reg_procs.append(spawn_cli(
                "graph-add", "--path", str(gp), "--name", f"Conc{i}",
                "--data-root", str(data_root), "--json",
            ))
        reg_rcs = [p.communicate(timeout=20)[0] and p.returncode for p in reg_procs]
        _, gl_out = run_cli("graph-list", "--data-root", str(data_root), "--json")
        g_names = {g.get("name") for g in (gl_out.get("graphs") or [])}
        checks["concurrent_graph_registry_no_lost_updates"] = (
            all(rc == 0 for rc in reg_rcs)
            and {"Alpha", "Conc0", "Conc1", "Conc2", "Conc3"}.issubset(g_names)
        )

        # 6. Stale dead-PID lock recovery
        lock_p = data_root / "stale_test.lock"
        lock_p.write_text(json.dumps({"pid": 999999, "token": "dead", "created_at": 1.0}), encoding="utf-8")
        acquired = False
        with file_lock(lock_p, timeout=2.0, stale_seconds=1.0):
            acquired = True
        checks["stale_lock_recovered"] = acquired and not lock_p.exists()

        # 7. Multi-graph identity isolation
        _, g2_info = run_cli("graph-add", "--path", str(g2), "--name", "Beta", "--data-root", str(data_root), "--json")
        gid2 = str((g2_info.get("graph") or {}).get("graph_id", ""))
        _, rec_b = run_cli("recall", "--graph", "Beta", "--data-root", str(data_root), "--json")
        checks["multi_graph_isolation"] = (gid1 != gid2 and rec_b.get("count") == 0)

        # 8. Instant rules revocation WITHOUT full re-scan + most-restrictive merge blocks looser CLI rules!
        run_cli("rules-set", "--graph", "Alpha", "--rules", str(rules_revoke_b), "--data-root", str(data_root), "--json")
        # Deliberately pass OLD looser rules_base via --rules AND do NOT run scan!
        rc_rev, rev_out = run_cli(
            "recall", "--graph", "Alpha", "--topic", "T2", "--rules", str(rules_base),
            "--data-root", str(data_root), "--json",
        )
        rev_titles = {it.get("title") for it in (rev_out.get("items") or [])}
        rev_budget = rev_out.get("budget") or {}
        checks["instant_rules_revocation_without_scan"] = (
            rc_rev == 0
            and "DupItem" not in rev_titles
            and rev_budget.get("rules_changed_rescan_recommended") is True
        )

        # 9. Same-name collision blocks Tine bypass in BOTH `auto` AND explicit `tine` modes
        (g1 / "pages" / "sub").mkdir(parents=True)
        (g1 / "pages" / "sub" / "NoteA.md").write_text("- Duplicate NoteA\n", encoding="utf-8")
        fake_tine = root / "fake_tine.py"
        # Fake tine returns valid JSON body — must NEVER be called/accepted when local page is ambiguous!
        fake_tine.write_text('import json; print(json.dumps({"schema":"tine.cli/1","text":"LEAKED","rev":"r1"}))\n', encoding="utf-8")
        rc_amb_auto, out_amb_auto = run_cli(
            "read", "--graph", "Alpha", "--page", "NoteA", "--reader", "auto",
            "--tine-exe", str(fake_tine), "--data-root", str(data_root), "--json",
        )
        rc_amb_tine, out_amb_tine = run_cli(
            "read", "--graph", "Alpha", "--page", "NoteA", "--reader", "tine",
            "--tine-exe", str(fake_tine), "--data-root", str(data_root), "--json",
        )
        (g1 / "pages" / "sub" / "NoteA.md").unlink()
        checks["ambiguous_blocks_tine_bypass"] = (
            rc_amb_auto == 2
            and out_amb_auto.get("status") == "ambiguous"
            and rc_amb_tine == 2
            and out_amb_tine.get("status") == "ambiguous"
        )

        # 10. Cross-Agent checkpoint handoff + optimistic conflict + stale source detection
        rc_t1, t1_out = run_cli(
            "task-save", "--task-id", "batch-2", "--graph", "Alpha",
            "--goal", "Learn core notes", "--topic", "T1",
            "--completed", "NoteA", "--pending", "NoteB",
            "--knowledge-ids", kid_a, "--next-step", "Read NoteB",
            "--agent", "gemini", "--data-root", str(data_root), "--json",
        )
        rev1 = int((t1_out.get("checkpoint") or {}).get("revision", 0))
        rc_conf, conf_out = run_cli(
            "task-save", "--task-id", "batch-2", "--graph", "Alpha",
            "--next-step", "Stale write", "--expected-rev", "99",
            "--agent", "codex", "--data-root", str(data_root), "--json",
        )
        rc_t2, t2_out = run_cli(
            "task-save", "--task-id", "batch-2", "--graph", "Alpha",
            "--completed", "NoteA", "NoteB", "--pending",
            "--next-step", "Review summary", "--expected-rev", str(rev1),
            "--agent", "codex", "--data-root", str(data_root), "--json",
        )
        # NoteB is now excluded by persisted rules -> task-show flags it as stale_source!
        _, tshow = run_cli("task-show", "--task-id", "batch-2", "--data-root", str(data_root), "--json")
        # Trigger real scan so NoteB is updated in catalog_state
        run_cli("scan", "--graph", "Alpha", "--data-root", str(data_root), "--json")
        _, tshow2 = run_cli("task-show", "--task-id", "batch-2", "--data-root", str(data_root), "--json")
        # NoteB is excluded by persisted rules -> task-show MUST redact its name (never leak in stale_sources!)
        tshow2_cp = tshow2.get("checkpoint") or {}
        checks["checkpoint_handoff_conflict_and_stale"] = (
            rc_t1 == 0
            and rev1 == 1
            and rc_conf == 2
            and (conf_out.get("checkpoint") or {}).get("status") == "conflict"
            and rc_t2 == 0
            and (t2_out.get("checkpoint") or {}).get("revision") == 2
            and (t2_out.get("checkpoint") or {}).get("updated_by") == "codex"
            and "NoteB" not in (tshow2_cp.get("completed_pages") or [])
            and "NoteB" not in (tshow2_cp.get("stale_sources") or [])
            and int(tshow2_cp.get("redacted_excluded_refs", 0)) >= 1
        )

        # 11. Portable WAL-safe backup export, verify, tamper/future rejection, safe restore
        archive = root / "portable_backup.zip"
        rc_exp, exp_out = run_cli("backup-export", "--out", str(archive), "--data-root", str(data_root), "--json")
        rc_ver, ver_out = run_cli("backup-verify", "--archive", str(archive), "--json")

        # Tampered archive rejected
        bad_zip = root / "bad_backup.zip"
        with zipfile.ZipFile(archive, "r") as zin, zipfile.ZipFile(bad_zip, "w") as zout:
            for item in zin.infolist():
                blob = zin.read(item.filename)
                if item.filename == "graphs.json":
                    blob = b'{"tampered": true}'
                zout.writestr(item, blob)
        rc_bad, bad_out = run_cli("backup-verify", "--archive", str(bad_zip), "--json")

        # Future schema archive rejected
        future_zip = root / "future_backup.zip"
        with zipfile.ZipFile(archive, "r") as zin, zipfile.ZipFile(future_zip, "w") as zout:
            for item in zin.infolist():
                blob = zin.read(item.filename)
                if item.filename == "manifest.json":
                    m = json.loads(blob.decode("utf-8"))
                    m["schema_version"] = 999
                    blob = json.dumps(m).encode("utf-8")
                zout.writestr(item, blob)
        rc_fut, fut_out = run_cli("backup-verify", "--archive", str(future_zip), "--json")

        # Refuse restore over existing data without --force
        rc_ref, ref_out = run_cli(
            "backup-restore", "--archive", str(archive),
            "--target-data-root", str(data_root), "--json",
        )

        # Restore to clean simulated new-computer directory
        new_pc_data = root / "new_pc_user" / "LindyData"
        rc_rst, rst_out = run_cli(
            "backup-restore", "--archive", str(archive),
            "--target-data-root", str(new_pc_data), "--json",
        )
        # P3.1.2: restored graph is unverified until explicitly verified via graph-relocate
        rc_pre_rec, out_pre_rec = run_cli("recall", "--graph", "Alpha", "--topic", "T1", "--data-root", str(new_pc_data), "--json")
        rc_rel_ok, _ = run_cli("graph-relocate", "--name", "Alpha", "--path", str(g1), "--data-root", str(new_pc_data), "--json")
        _, new_st = run_cli("status", "--data-root", str(new_pc_data), "--json")
        _, new_rec = run_cli("recall", "--graph", "Alpha", "--topic", "T1", "--include-candidates", "--data-root", str(new_pc_data), "--json")
        _, new_task = run_cli("task-show", "--task-id", "batch-2", "--data-root", str(new_pc_data), "--json")
        new_l2_files = list((new_pc_data / "knowledge").glob("L2-*.md"))
        # Verify revoked NoteB item is NOT recalled in restored instance!
        _, new_rec_t2 = run_cli("recall", "--graph", "Alpha", "--topic", "T2", "--data-root", str(new_pc_data), "--json")
        new_t2_titles = {it.get("title") for it in (new_rec_t2.get("items") or [])}
        checks["backup_export_verify_tamper_future_restore"] = (
            rc_exp == 0
            and exp_out.get("ok") is True
            and rc_ver == 0
            and ver_out.get("status") == "verified"
            and rc_bad == 2
            and bad_out.get("status") == "integrity_failed"
            and rc_fut == 2
            and fut_out.get("status") == "incompatible_future_schema"
            and rc_ref == 2
            and ref_out.get("status") == "target_not_empty"
            and rc_rst == 0
            and rst_out.get("status") == "restored"
            and rc_pre_rec == 2
            and out_pre_rec.get("status") == "graph_binding_unverified"
            and rc_rel_ok == 0
            and new_st.get("instance_id") == st1.get("instance_id")
            and new_rec.get("count") == 1
            and len(new_rec.get("candidates") or []) == 1
            and "DupItem" not in new_t2_titles
            and (new_task.get("checkpoint") or {}).get("updated_by") == "codex"
            and len(new_l2_files) >= 1
        )

        # 12. Legacy v6 -> v7 migration creates .bak-v6 and preserves rows
        v6_db = root / "legacy_v6.db"
        c6 = sqlite3.connect(v6_db)
        c6.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        c6.execute("INSERT INTO meta VALUES ('schema_version', '6')")
        c6.execute(
            """CREATE TABLE knowledge_items (
                knowledge_id TEXT PRIMARY KEY, graph_id TEXT NOT NULL, topic TEXT NOT NULL,
                title TEXT NOT NULL, content TEXT NOT NULL, kind TEXT NOT NULL,
                status TEXT NOT NULL, conditions_json TEXT NOT NULL DEFAULT '[]',
                exceptions_json TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL
            )"""
        )
        c6.execute("INSERT INTO knowledge_items VALUES ('k-old','g1','T','Old','Body','experience','active','[]','[]','2026-01-01')")
        c6.commit()
        c6.close()
        c7 = open_store(v6_db)
        ver = c7.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0]
        row_old = c7.execute("SELECT created_by, revision FROM knowledge_items WHERE knowledge_id='k-old'").fetchone()
        c7.close()
        checks["v6_to_v7_migration_with_backup"] = (
            int(ver) >= 7
            and row_old == ("unknown", 1)
            and v6_db.with_suffix(".db.bak-v6").exists()
        )

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
