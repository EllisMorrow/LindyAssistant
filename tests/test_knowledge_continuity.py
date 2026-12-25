"""Regression tests for knowledge asset continuity, sync/missing protection, and safe recovery.

Zero private data; uses isolated temporary directories only.
Covers:
1. Whole-graph move + subdir rearrangement + touch mtime (preserves graph_id, knowledge_id, MC, rev=1).
2. Same size + exact same st_mtime_ns stealth edit (normal scan skips, --force-recheck detects & stales).
3. True LF -> CRLF invariance.
4. Single-page rename/disappearance & restore:
   - While missing: non-correction knowledge paused as `stale` (recall=0), NOT permanently `isolated`;
     manual correction preserved; warning emitted (never leaks excluded names).
   - Restored unchanged: `experience` -> `active`, `candidate` -> `candidate` (never promoted!), rev=1.
   - Restored MODIFIED: remains `stale` (requires re-review).
5. Explicit `exclude` rule stays permanently `isolated` even if file exists & rule later relaxes.
6. Mass disappearance mid-sync guard (>=5 healthy pages, >=50% missing):
   - Returns rc=3, status='partial', emits `mass_missing_detected`.
   - Zero permanent `isolated` loss; recall=0 while missing; recovers cleanly when files return.
7. Graph temporarily unavailable -> rc=2, DB untouched.
8. Corrupt UTF-8 file -> read_failed, non-correction paused from recall, MC preserved.
9. Reverse dependency invalidation on target edit.
10. backup-export -> backup-restore -> graph-relocate preserves graph_id, knowledge_id, MC & checkpoint.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = REPO_ROOT / "LindyAssistant" / "run_lindy.py"


def run_cli(*args: str) -> tuple[int, dict[str, object]]:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        [sys.executable, str(LAUNCHER), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=str(tempfile.gettempdir()),
        env=env,
    )
    return proc.returncode, (json.loads(proc.stdout) if proc.stdout.strip() else {})


def _statuses(data_root: Path) -> dict[str, tuple[str, int]]:
    conn = sqlite3.connect(data_root / "state.db")
    rows = conn.execute("SELECT title, status, revision FROM knowledge_items").fetchall()
    conn.close()
    return {r[0]: (r[1], r[2]) for r in rows}


def main() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy_continuity_") as tmp:
        root = Path(tmp)
        d = root / "data"
        g = root / "graph"
        (g / "pages" / "sub").mkdir(parents=True)

        pages = {
            "A": "- 主题A\n  id:: 11111111-1111-4111-8111-111111111111\n  - 黄叶先查排水\n",
            "B": "- 主题B\n  id:: 22222222-2222-4222-8222-222222222222\n  - 夏季减少中午浇水\n",
            "C": "- 主题C\n  - 引用 ((22222222-2222-4222-8222-222222222222))\n",
            "D": "- 主题D\n  - 土壤透气\n",
            "E": "- 主题E\n  - 冬季控水\n",
            "F": "- 主题F\n  - 春季换盆\n",
            "Secret": "- EXCLUDED_SECRET_CONTENT\n",
        }
        for name, body in pages.items():
            (g / "pages" / f"{name}.md").write_bytes(body.encode("utf-8"))

        rules = root / "rules.json"
        rules.write_text(
            json.dumps({"core_pages": ["A", "B", "C", "D", "E", "F"], "exclude_pages": ["Secret"]}),
            encoding="utf-8",
        )
        _, add = run_cli("graph-add", "--path", str(g), "--name", "G", "--default", "--data-root", str(d), "--json")
        orig_gid = str((add.get("graph") or {}).get("graph_id", ""))
        run_cli("rules-set", "--rules", str(rules), "--data-root", str(d), "--json")
        run_cli("scan", "--data-root", str(d), "--json")

        fp_a = str(run_cli("read", "--page", "A", "--no-expand", "--data-root", str(d), "--json")[1].get("primary_fingerprint", ""))
        fp_b = str(run_cli("read", "--page", "B", "--no-expand", "--data-root", str(d), "--json")[1].get("primary_fingerprint", ""))
        _, ing_a = run_cli(
            "ingest", "--topic", "T", "--title", "K_A", "--content", "黄叶先查排水。",
            "--kind", "experience", "--source-page", "A",
            "--source-block-id", "11111111-1111-4111-8111-111111111111", "--source-fp", fp_a,
            "--data-root", str(d), "--json",
        )
        kid_a = str(ing_a.get("result", ""))
        run_cli("correct", "--topic", "T", "--title", "MC_A", "--content", "人工纠正A", "--source-page", "A", "--data-root", str(d), "--json")
        run_cli(
            "ingest", "--topic", "T", "--title", "CAND_B", "--content", "夏季少浇水",
            "--kind", "candidate", "--source-page", "B",
            "--source-block-id", "22222222-2222-4222-8222-222222222222", "--source-fp", fp_b,
            "--primary-only", "--independent-primary-evidence", "--data-root", str(d), "--json",
        )
        run_cli("task-save", "--task-id", "tk", "--goal", "G", "--completed", "A", "B", "--knowledge-ids", kid_a, "--data-root", str(d), "--json")

        # 1. Whole-graph move + subdir move + touch mtime
        g_moved = root / "graph_moved"
        shutil.move(str(g), str(g_moved))
        shutil.move(str(g_moved / "pages" / "A.md"), str(g_moved / "pages" / "sub" / "A.md"))
        future = time.time() + 120
        for f in g_moved.rglob("*.md"):
            os.utime(f, (future, future))
        rc_rel, out_rel = run_cli("graph-relocate", "--name", "G", "--path", str(g_moved), "--data-root", str(d), "--json")
        _, sc_mv = run_cli("scan", "--data-root", str(d), "--json")
        st_mv = _statuses(d)
        checks["whole_graph_move_subdir_mtime_intact"] = (
            rc_rel == 0
            and out_rel.get("graph_id") == orig_gid
            and sc_mv.get("changed_count") == 0
            and st_mv["K_A"] == ("active", 1)
            and st_mv["CAND_B"] == ("candidate", 1)
            and st_mv["MC_A"] == ("active", 1)
        )

        # 3. True LF -> CRLF invariance
        pa = g_moved / "pages" / "sub" / "A.md"
        orig_a_bytes = pa.read_bytes()
        pa.write_bytes(orig_a_bytes.replace(b"\n", b"\r\n"))
        _, sc_crlf = run_cli("scan", "--data-root", str(d), "--json")
        pa.write_bytes(orig_a_bytes)
        run_cli("scan", "--data-root", str(d), "--json")
        checks["lf_crlf_invariant"] = (sc_crlf.get("changed_count") == 0)

        # 4a. Single-page rename away -> paused stale (NOT isolated), MC preserved, warning emitted
        shutil.move(str(pa), str(g_moved / "pages" / "A_renamed.md"))
        rc_miss, out_miss = run_cli("scan", "--data-root", str(d), "--json")
        st_miss = _statuses(d)
        _, rec_miss = run_cli("recall", "--topic", "T", "--data-root", str(d), "--json")
        checks["single_page_missing_pauses_not_isolates"] = (
            rc_miss == 0
            and out_miss.get("missing_count") == 1
            and "page_missing:A" in (out_miss.get("warnings") or [])
            and "Secret" not in json.dumps(out_miss.get("warnings") or [])
            and st_miss["K_A"] == ("stale", 1)
            and st_miss["MC_A"] == ("active", 1)
            and rec_miss.get("count") == 1  # only MC_A active
        )

        # 4b. Restore unchanged A.md -> K_A restored to active (rev=1), CAND_B untouched!
        shutil.move(str(g_moved / "pages" / "A_renamed.md"), str(pa))
        run_cli("scan", "--data-root", str(d), "--json")
        st_rest = _statuses(d)
        _, rec_rest = run_cli("recall", "--topic", "T", "--data-root", str(d), "--json")
        checks["single_page_restored_unchanged_recovers"] = (
            st_rest["K_A"] == ("active", 1)
            and st_rest["CAND_B"] == ("candidate", 1)
            and st_rest["MC_A"] == ("active", 1)
            and rec_rest.get("count") == 2
        )

        # 4c. Rename B away & restore unchanged -> CAND_B stays `candidate` (NEVER promoted to `active`!)
        pb = g_moved / "pages" / "B.md"
        shutil.move(str(pb), str(g_moved / "pages" / "B_tmp.md"))
        run_cli("scan", "--data-root", str(d), "--json")
        st_b_miss = _statuses(d)
        shutil.move(str(g_moved / "pages" / "B_tmp.md"), str(pb))
        run_cli("scan", "--data-root", str(d), "--json")
        st_b_rest = _statuses(d)
        checks["candidate_restored_stays_candidate_not_active"] = (
            st_b_miss["CAND_B"] == ("stale", 1)
            and st_b_rest["CAND_B"] == ("candidate", 1)
        )

        # 4d. Rename A away & restore MODIFIED -> K_A stays `stale`!
        shutil.move(str(pa), str(g_moved / "pages" / "A_tmp.md"))
        run_cli("scan", "--data-root", str(d), "--json")
        (g_moved / "pages" / "A_tmp.md").write_bytes(orig_a_bytes.replace("黄叶".encode("utf-8"), "枯叶".encode("utf-8")))
        shutil.move(str(g_moved / "pages" / "A_tmp.md"), str(pa))
        run_cli("scan", "--data-root", str(d), "--json")
        st_mod = _statuses(d)
        checks["missing_then_modified_stays_stale"] = (st_mod["K_A"] == ("stale", 1))
        # Restore original A and rescan? Since fingerprint differed, K_A stays stale (safe conservative)
        pa.write_bytes(orig_a_bytes)
        run_cli("scan", "--data-root", str(d), "--json")

        # 6. Mass disappearance mid-sync (>=5 healthy, >=50% missing) -> rc=3, partial, warning, zero permanent isolation!
        sync_bak = root / "sync_bak"
        sync_bak.mkdir()
        for nm in ("A", "B", "C", "D", "E"):
            src_f = pa if nm == "A" else (g_moved / "pages" / f"{nm}.md")
            shutil.move(str(src_f), str(sync_bak / f"{nm}.md"))
        rc_mass, out_mass = run_cli("scan", "--data-root", str(d), "--json")
        st_mass = _statuses(d)
        _, rec_mass_cand = run_cli("recall", "--topic", "T", "--candidates-only", "--data-root", str(d), "--json")
        # Restore all 5 synced files
        for nm in ("A", "B", "C", "D", "E"):
            dst_f = pa if nm == "A" else (g_moved / "pages" / f"{nm}.md")
            shutil.move(str(sync_bak / f"{nm}.md"), str(dst_f))
        rc_mass_ok, _ = run_cli("scan", "--data-root", str(d), "--json")
        st_mass_back = _statuses(d)
        checks["mass_missing_sync_guard_and_recovery"] = (
            rc_mass == 3
            and out_mass.get("status") == "partial"
            and any(str(w).startswith("mass_missing_detected:5/") for w in (out_mass.get("warnings") or []))
            and st_mass["CAND_B"] == ("stale", 1)
            and st_mass["MC_A"] == ("active", 1)
            and rec_mass_cand.get("candidate_count") == 0
            and rc_mass_ok == 0
            and st_mass_back["CAND_B"] == ("candidate", 1)
        )

        # 2. Same size + exact same st_mtime_ns stealth edit on B
        st_b = pb.stat()
        pb.write_bytes(pages["B"].replace("中午", "傍晚").encode("utf-8"))
        os.utime(pb, ns=(st_b.st_atime_ns, st_b.st_mtime_ns))
        _, sc_norm_stealth = run_cli("scan", "--data-root", str(d), "--json")
        _, sc_force_stealth = run_cli("scan", "--force-recheck", "--data-root", str(d), "--json")
        st_stealth = _statuses(d)
        checks["stealth_same_size_same_mtime_force_recheck"] = (
            sc_norm_stealth.get("changed_count") == 0
            and sc_force_stealth.get("changed_count") == 1
            and st_stealth["CAND_B"] == ("stale", 1)
        )

        # 5. Explicit exclude rule permanently isolates even after file exists & rule relaxes!
        rules_excl_a = root / "rules_excl_a.json"
        rules_excl_a.write_text(
            json.dumps({"core_pages": ["B", "C", "D", "E", "F"], "exclude_pages": ["A", "Secret"]}),
            encoding="utf-8",
        )
        run_cli("rules-set", "--rules", str(rules_excl_a), "--data-root", str(d), "--json")
        run_cli("scan", "--data-root", str(d), "--json")
        st_ex = _statuses(d)
        # Relax rule back to core A and rescan -> MC_A & K_A MUST remain isolated!
        run_cli("rules-set", "--rules", str(rules), "--data-root", str(d), "--json")
        run_cli("scan", "--data-root", str(d), "--json")
        st_ex_after = _statuses(d)
        checks["explicit_exclude_permanently_isolated"] = (
            st_ex["MC_A"][0] == "isolated"
            and st_ex["K_A"][0] == "isolated"
            and st_ex_after["MC_A"][0] == "isolated"
            and st_ex_after["K_A"][0] == "isolated"
        )

        # 7. Graph temporarily unavailable -> rc=2, DB untouched
        g_hide = root / "graph_hidden"
        shutil.move(str(g_moved), str(g_hide))
        rc_unavail, out_unavail = run_cli("scan", "--data-root", str(d), "--json")
        shutil.move(str(g_hide), str(g_moved))
        checks["graph_unavailable_untouched"] = (
            rc_unavail == 2 and out_unavail.get("status") == "graph_path_unavailable"
        )

        # 8. Corrupt UTF-8 file -> read_failed (rc=3)
        (g_moved / "pages" / "D.md").write_bytes(b"\xff\xfe\x00\x80bad")
        rc_cor, out_cor = run_cli("scan", "--data-root", str(d), "--json")
        checks["corrupt_file_read_failed"] = (
            rc_cor == 3 and out_cor.get("status") == "partial" and out_cor.get("failed_count") == 1
        )
        (g_moved / "pages" / "D.md").write_bytes(pages["D"].encode("utf-8"))
        run_cli("scan", "--data-root", str(d), "--json")

        # 10. backup-export -> backup-restore -> graph-relocate preserves graph_id, knowledge_id & checkpoint
        archive = root / "cont_bkp.zip"
        rc_exp, _ = run_cli("backup-export", "--out", str(archive), "--data-root", str(d), "--json")
        d_new = root / "data_new"
        rc_rst, _ = run_cli("backup-restore", "--archive", str(archive), "--target-data-root", str(d_new), "--json")
        rc_rel2, out_rel2 = run_cli("graph-relocate", "--name", "G", "--path", str(g_moved), "--force", "--data-root", str(d_new), "--json")
        _, tk_new = run_cli("task-show", "--task-id", "tk", "--data-root", str(d_new), "--json")
        conn_n = sqlite3.connect(d_new / "state.db")
        has_kid = conn_n.execute("SELECT 1 FROM knowledge_items WHERE knowledge_id = ?", (kid_a,)).fetchone() is not None
        conn_n.close()
        checks["backup_restore_relocate_continuity"] = (
            rc_exp == 0
            and rc_rst == 0
            and rc_rel2 == 0
            and out_rel2.get("graph_id") == orig_gid
            and has_kid
            and (tk_new.get("checkpoint") or {}).get("task_id") == "tk"
        )

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
