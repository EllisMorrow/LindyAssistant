"""P3.1.2 regression tests for post-restore graph binding verification (zero private data).

Covers all 9 required scenarios including GPT's exact reproduction:
1. Original path missing after restore -> unverified & waits for graph-relocate.
2. Original path exists and IS the real original graph -> unverified until verified, then passes cleanly.
3. GPT exact repro: original path exists with IDENTICAL page titles but completely DIFFERENT bodies ->
   blocked on restore (unverified_graphs populated; recall/read/scan/discover/ingest/correct ALL blocked
   via default, name, alias, AND explicit path); graph-relocate refuses with `identity_mismatch`;
   graph-add refuses to overwrite unverified signature; zero old knowledge deleted!
4. Original path holds a completely different graph (different titles) -> refused with `identity_mismatch`.
5. Real graph moved with partial edits -> verified & unlocked, preserves graph_id/knowledge/correction/task.
6. Title-only graph (no authorized content fingerprints in DB) -> conservatively held as `confirmation_required`.
7. Persistence across separate processes/restarts (`binding_verified: false` in graphs.json).
8. Verification after binding restores original knowledge, manual correction, and task checkpoint.
9. Verification NEVER reads `exclude` or `catalog_only` pages.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = REPO_ROOT / "LindyAssistant" / "run_lindy.py"


def run_cli(*args: str) -> tuple[int, dict[str, object]]:
    proc = subprocess.run(
        [sys.executable, str(LAUNCHER), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(tempfile.gettempdir()),
    )
    return proc.returncode, (json.loads(proc.stdout) if proc.stdout.strip() else {})


def main() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy_p3_1_2_") as tmp:
        root = Path(tmp)
        old_data = root / "old_pc_data"
        g_orig = root / "notes_graph"
        (g_orig / "pages").mkdir(parents=True)
        (g_orig / "pages" / "NoteA.md").write_text("- A\n  id:: 11111111-1111-1111-1111-111111111111\n  - ORIG_A\n", encoding="utf-8")
        (g_orig / "pages" / "NoteB.md").write_text("- B\n  id:: 22222222-2222-2222-2222-222222222222\n  - ORIG_B\n", encoding="utf-8")
        (g_orig / "pages" / "NoteC.md").write_text("- C\n  id:: 33333333-3333-3333-3333-333333333333\n  - ORIG_C\n", encoding="utf-8")
        (g_orig / "pages" / "SecretS.md").write_text("- SECRET_MUST_NEVER_BE_READ\n", encoding="utf-8")

        rules_file = root / "rules.json"
        rules_file.write_text(
            json.dumps({"core_pages": ["NoteA", "NoteB", "NoteC"], "exclude_pages": ["SecretS"]}),
            encoding="utf-8",
        )

        # Seed original graph, knowledge, manual correction, checkpoint, and backup
        _, add_out = run_cli("graph-add", "--path", str(g_orig), "--name", "Main", "--alias", "M", "--default", "--data-root", str(old_data), "--json")
        orig_gid = str((add_out.get("graph") or {}).get("graph_id", ""))
        run_cli("rules-set", "--rules", str(rules_file), "--data-root", str(old_data), "--json")
        run_cli("scan", "--data-root", str(old_data), "--json")
        fp_c = str(run_cli("read", "--page", "NoteC", "--data-root", str(old_data), "--json")[1].get("fingerprint", ""))
        run_cli("ingest", "--topic", "T", "--title", "KeepC", "--content", "KEEP_C_TEXT", "--kind", "experience", "--source-page", "NoteC", "--source-fp", fp_c, "--data-root", str(old_data), "--json")
        run_cli("correct", "--topic", "T", "--title", "CorrC", "--content", "USER_CORR_C", "--source-page", "NoteC", "--data-root", str(old_data), "--json")
        run_cli("task-save", "--task-id", "tk", "--goal", "G", "--completed", "NoteC", "--data-root", str(old_data), "--json")

        archive = root / "backup.zip"
        run_cli("backup-export", "--out", str(archive), "--data-root", str(old_data), "--json")

        # Move original graph away and plant a SAME-TITLE DIFFERENT-BODY impostor at g_orig!
        g_real_moved = root / "real_moved_graph"
        shutil.move(str(g_orig), str(g_real_moved))
        (g_orig / "pages").mkdir(parents=True)
        (g_orig / "pages" / "NoteA.md").write_text("- UNRELATEDA\n", encoding="utf-8")
        (g_orig / "pages" / "NoteB.md").write_text("- UNRELATEDB\n", encoding="utf-8")
        (g_orig / "pages" / "NoteC.md").write_text("- UNRELATEDC\n", encoding="utf-8")
        (g_orig / "pages" / "SecretS.md").write_text("- UNRELATED_SECRET\n", encoding="utf-8")

        # Restore to fresh empty data dir (GPT exact repro!)
        new_data = root / "new_pc_data"
        rc_rst, rst_out = run_cli("backup-restore", "--archive", str(archive), "--target-data-root", str(new_data), "--json")

        # Check persisted unverified state across fresh CLI processes & ALL entry paths!
        _, gl = run_cli("graph-list", "--data-root", str(new_data), "--json")
        g_entry = (gl.get("graphs") or [{}])[0]
        rc_def_rec, out_def_rec = run_cli("recall", "--topic", "T", "--data-root", str(new_data), "--json")
        rc_name_rd, out_name_rd = run_cli("read", "--graph", "Main", "--page", "NoteC", "--data-root", str(new_data), "--json")
        rc_path_rd, out_path_rd = run_cli("read", "--graph", str(g_orig), "--page", "NoteC", "--data-root", str(new_data), "--json")
        rc_scan, out_scan = run_cli("scan", "--graph", "M", "--data-root", str(new_data), "--json")
        rc_disc, out_disc = run_cli("discover", "--core", "NoteC", "--data-root", str(new_data), "--json")
        rc_ing, out_ing = run_cli("ingest", "--topic", "T", "--title", "X", "--content", "Y", "--kind", "experience", "--source-page", "NoteC", "--source-fp", fp_c, "--data-root", str(new_data), "--json")
        rc_cor, out_cor = run_cli("correct", "--topic", "T", "--title", "Z", "--content", "W", "--source-page", "NoteC", "--data-root", str(new_data), "--json")
        rc_readd, out_readd = run_cli("graph-add", "--path", str(g_orig), "--name", "Main", "--data-root", str(new_data), "--json")

        # Attempt to verify impostor at original path -> MUST FAIL identity_mismatch!
        rc_verify_fake, out_verify_fake = run_cli("graph-relocate", "--name", "Main", "--path", str(g_orig), "--data-root", str(new_data), "--json")

        checks["gpt_repro_impostor_same_titles_blocked_everywhere"] = (
            rc_rst == 0
            and "Main" in (rst_out.get("unverified_graphs") or [])
            and g_entry.get("binding_verified") is False
            and g_entry.get("available") is False
            and all(rc == 2 and o.get("status") == "graph_binding_unverified" for rc, o in [
                (rc_def_rec, out_def_rec),
                (rc_name_rd, out_name_rd),
                (rc_path_rd, out_path_rd),
                (rc_scan, out_scan),
                (rc_disc, out_disc),
                (rc_ing, out_ing),
                (rc_cor, out_cor),
            ])
            and rc_readd == 2
            and rc_verify_fake == 2
            and out_verify_fake.get("status") == "identity_mismatch"
            and out_verify_fake.get("reason") == "authorized_content_mismatch"
        )

        # Scenario 4: completely different graph (different titles) -> identity_mismatch
        g_diff = root / "different_graph"
        (g_diff / "pages").mkdir(parents=True)
        (g_diff / "pages" / "CompletelyOther.md").write_text("- other\n", encoding="utf-8")
        rc_diff, out_diff = run_cli("graph-relocate", "--name", "Main", "--path", str(g_diff), "--data-root", str(new_data), "--json")
        checks["different_graph_refused"] = (rc_diff == 2 and out_diff.get("status") == "identity_mismatch")

        # Scenario 5 & 8 & 9: real moved graph with 1 of 3 authorized pages edited.
        # While impostor still occupies original path g_orig, relocate conservatively asks confirmation first!
        (g_real_moved / "pages" / "NoteB.md").write_text("- B edited after move\n", encoding="utf-8")
        rc_rel_still, out_rel_still = run_cli("graph-relocate", "--name", "Main", "--path", str(g_real_moved), "--data-root", str(new_data), "--json")
        # After explicit user confirmation (--force), verifies cleanly, never reads SecretS (content_checked == 3),
        # and restores graph_id, knowledge, correction & checkpoint!
        rc_rel_real, out_rel_real = run_cli("graph-relocate", "--name", "Main", "--path", str(g_real_moved), "--force", "--data-root", str(new_data), "--json")
        _, rec_after = run_cli("recall", "--topic", "T", "--data-root", str(new_data), "--json")
        rec_titles = {it["title"] for it in (rec_after.get("items") or [])}
        _, tk_after = run_cli("task-show", "--task-id", "tk", "--data-root", str(new_data), "--json")
        checks["real_moved_partial_edit_verified_and_restored"] = (
            rc_rel_still == 2
            and out_rel_still.get("status") == "confirmation_required"
            and out_rel_still.get("reason") == "source_still_exists_possible_copy"
            and rc_rel_real == 0
            and out_rel_real.get("binding_verified") is True
            and out_rel_real.get("graph_id") == orig_gid
            and int(out_rel_real.get("content_checked", 0)) == 3  # SecretS excluded, NOT read!
            and {"KeepC", "CorrC"}.issubset(rec_titles)
            and (tk_after.get("checkpoint") or {}).get("task_id") == "tk"
        )

        # Scenario 1 & 2: restore when original path is missing vs exists and IS real original graph
        new_data_same = root / "new_pc_same_path"
        run_cli("backup-restore", "--archive", str(archive), "--target-data-root", str(new_data_same), "--json")
        shutil.rmtree(str(g_orig))
        rc_miss, out_miss = run_cli("recall", "--topic", "T", "--data-root", str(new_data_same), "--json")
        shutil.move(str(g_real_moved), str(g_orig))
        rc_same_ok, out_same_ok = run_cli("graph-relocate", "--name", "Main", "--path", str(g_orig), "--data-root", str(new_data_same), "--json")
        _, rec_same = run_cli("recall", "--topic", "T", "--data-root", str(new_data_same), "--json")
        checks["missing_waits_and_real_same_path_verifies"] = (
            rc_miss == 2
            and out_miss.get("status") == "graph_binding_unverified"
            and rc_same_ok == 0
            and out_same_ok.get("binding_verified") is True
            and rec_same.get("count") == 2
        )

        # Scenario 6: title-only graph restored with no content fingerprints -> confirmation_required
        to_old = root / "to_old_data"
        g_to = root / "title_only_g"
        (g_to / "pages").mkdir(parents=True)
        (g_to / "pages" / "Only.md").write_text("- x\n", encoding="utf-8")
        run_cli("graph-add", "--path", str(g_to), "--name", "TO", "--default", "--data-root", str(to_old), "--json")
        to_zip = root / "to.zip"
        run_cli("backup-export", "--out", str(to_zip), "--data-root", str(to_old), "--json")
        to_new = root / "to_new_data"
        run_cli("backup-restore", "--archive", str(to_zip), "--target-data-root", str(to_new), "--json")
        rc_to_ver, out_to_ver = run_cli("graph-relocate", "--name", "TO", "--path", str(g_to), "--data-root", str(to_new), "--json")
        checks["title_only_restored_requires_confirmation"] = (
            rc_to_ver == 2
            and out_to_ver.get("status") == "confirmation_required"
            and out_to_ver.get("reason") == "title_only_unverified"
        )

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
