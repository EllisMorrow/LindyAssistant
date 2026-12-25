"""P3.1.1 targeted regression tests for GPT independent audit findings (zero private data).

Covers:
1. Full revocation lifecycle:
   - Before `rules-set`: active item + manual_correction visible in recall & L2 Markdown.
   - Immediately after `rules-set` (NO re-scan!): recall returns 0 AND L2 Markdown body/source redacted!
   - Multi-source/embedded knowledge depending on excluded page is ALSO isolated & redacted!
   - `show_checkpoint` hides newly excluded page names!
   - After `backup-export` + `backup-restore` to clean empty dir: L2 Markdown stays redacted!
   - After relaxing rules back to allow NoteB: previously excluded manual_correction does NOT auto-resurrect!
2. Safe empty-directory-only restore:
   - Restoring into a non-empty directory is refused EVEN WITH `--force`!
   - Restoring to a clean empty directory succeeds and reports `unverified_graphs` when source path is absent.
3. Checkpoint silent-overwrite prevention:
   - Updating an existing checkpoint WITHOUT `--expected-rev` is refused (`expected_rev_required_for_update`).
4. Concurrent multi-Agent writes to the same topic converge cleanly to SQLite state in L2 Markdown.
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


def spawn_cli(*args: str) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [sys.executable, str(LAUNCHER), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        cwd=str(tempfile.gettempdir()),
    )


def run_cli(*args: str) -> tuple[int, dict[str, object]]:
    p = spawn_cli(*args)
    out, _ = p.communicate(timeout=20)
    return p.returncode, (json.loads(out) if out.strip() else {})


def _read_all_l2(data_root: Path) -> str:
    kdir = data_root / "knowledge"
    if not kdir.is_dir():
        return ""
    return "\n".join(f.read_text(encoding="utf-8") for f in sorted(kdir.glob("L2-*.md")))


def main() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy_p3_1_1_") as tmp:
        root = Path(tmp)
        data_root = root / "data"
        g1 = root / "graph"
        (g1 / "pages").mkdir(parents=True)

        (g1 / "pages" / "NoteA.md").write_text("- A\n  - refers ((22222222-2222-2222-2222-222222222222))\n", encoding="utf-8")
        (g1 / "pages" / "NoteB.md").write_text("- B\n  id:: 22222222-2222-2222-2222-222222222222\n  - secret B body\n", encoding="utf-8")
        (g1 / "pages" / "NoteC.md").write_text("- C\n  - independent C\n", encoding="utf-8")

        r_all = root / "rules_all.json"
        r_all.write_text(json.dumps({"core_pages": ["NoteA", "NoteB", "NoteC"]}), encoding="utf-8")
        r_excl_b = root / "rules_excl_b.json"
        r_excl_b.write_text(json.dumps({"core_pages": ["NoteA", "NoteC"], "exclude_pages": ["NoteB"]}), encoding="utf-8")

        run_cli("graph-add", "--path", str(g1), "--name", "G", "--default", "--data-root", str(data_root), "--json")
        run_cli("rules-set", "--rules", str(r_all), "--data-root", str(data_root), "--json")
        run_cli("scan", "--data-root", str(data_root), "--json")

        _, rd_a = run_cli("read", "--page", "NoteA", "--data-root", str(data_root), "--json")
        _, rd_b = run_cli("read", "--page", "NoteB", "--data-root", str(data_root), "--json")
        _, rd_c = run_cli("read", "--page", "NoteC", "--data-root", str(data_root), "--json")
        fp_a, fp_b, fp_c = str(rd_a["fingerprint"]), str(rd_b["fingerprint"]), str(rd_c["fingerprint"])

        # Seed: experience on NoteB, multi-source experience on NoteA (refs NoteB), manual correction on NoteB, plus NoteC
        run_cli("ingest", "--topic", "T", "--title", "ItemB", "--content", "SECRET_B_TEXT", "--kind", "experience", "--source-page", "NoteB", "--source-fp", fp_b, "--agent", "gemini", "--data-root", str(data_root), "--json")
        run_cli("ingest", "--topic", "T", "--title", "ItemA_Refs_B", "--content", "INDIRECT_B_TEXT", "--kind", "experience", "--source-page", "NoteA", "--source-fp", fp_a, "--agent", "gemini", "--data-root", str(data_root), "--json")
        run_cli("correct", "--topic", "T", "--title", "CorrB", "--content", "SECRET_CORR_B", "--source-page", "NoteB", "--agent", "gemini", "--data-root", str(data_root), "--json")
        run_cli("ingest", "--topic", "T", "--title", "ItemC", "--content", "KEEP_C_TEXT", "--kind", "experience", "--source-page", "NoteC", "--source-fp", fp_c, "--agent", "codex", "--data-root", str(data_root), "--json")

        # Save checkpoint referencing NoteB
        run_cli("task-save", "--task-id", "t1", "--goal", "Test", "--completed", "NoteB", "NoteC", "--pending", "NoteA", "--agent", "gemini", "--data-root", str(data_root), "--json")

        # Checkpoint update WITHOUT --expected-rev must be refused!
        rc_norev, out_norev = run_cli("task-save", "--task-id", "t1", "--next-step", "Silent overwrite", "--agent", "codex", "--data-root", str(data_root), "--json")
        checks["checkpoint_requires_expected_rev_on_update"] = (
            rc_norev == 2
            and (out_norev.get("checkpoint") or {}).get("status") == "conflict"
            and (out_norev.get("checkpoint") or {}).get("error") == "expected_rev_required_for_update"
        )

        # Before revocation: bodies present
        l2_before = _read_all_l2(data_root)
        checks["before_revocation_present"] = ("SECRET_B_TEXT" in l2_before and "INDIRECT_B_TEXT" in l2_before and "SECRET_CORR_B" in l2_before)

        # 1a. Revoke NoteB via rules-set (NO re-scan!)
        rc_rs, rs_out = run_cli("rules-set", "--rules", str(r_excl_b), "--data-root", str(data_root), "--json")
        _, rec_after = run_cli("recall", "--topic", "T", "--data-root", str(data_root), "--json")
        rec_titles = {it["title"] for it in (rec_after.get("items") or [])}
        l2_after = _read_all_l2(data_root)
        _, tshow = run_cli("task-show", "--task-id", "t1", "--data-root", str(data_root), "--json")
        tshow_cp = tshow.get("checkpoint") or {}
        checks["revocation_redacts_md_and_checkpoint_immediately"] = (
            rc_rs == 0
            and int((rs_out.get("revocation_sync") or {}).get("isolated_items", 0)) >= 3
            and rec_titles == {"ItemC"}
            and "SECRET_B_TEXT" not in l2_after
            and "INDIRECT_B_TEXT" not in l2_after
            and "SECRET_CORR_B" not in l2_after
            and "KEEP_C_TEXT" in l2_after
            and "NoteB" not in (tshow_cp.get("completed_pages") or [])
            and "NoteB" not in (tshow_cp.get("completed_fingerprints") or {})
        )

        # 1b. Backup & restore to clean empty dir preserves redaction in rebuilt L2 Markdown!
        archive = root / "bkp.zip"
        run_cli("backup-export", "--out", str(archive), "--data-root", str(data_root), "--json")

        # Non-empty target refused EVEN WITH --force!
        rc_force_ref, out_force_ref = run_cli("backup-restore", "--archive", str(archive), "--target-data-root", str(data_root), "--force", "--json")
        checks["restore_refuses_non_empty_even_with_force"] = (
            rc_force_ref == 2 and out_force_ref.get("status") == "target_not_empty"
        )

        # Simulate new computer where original graph path is removed before restore
        moved_g = root / "moved_elsewhere"
        shutil.move(str(g1), str(moved_g))
        new_data = root / "clean_new_pc"
        rc_rst, rst_out = run_cli("backup-restore", "--archive", str(archive), "--target-data-root", str(new_data), "--json")
        l2_restored = _read_all_l2(new_data)
        # Before relocate: recall safely refuses unverified restored graph (even before checking path existence!)
        rc_rec_unrel, out_rec_unrel = run_cli("recall", "--topic", "T", "--data-root", str(new_data), "--json")
        # After explicit relocate to moved_g: recall returns ONLY ItemC (NoteB stays excluded!)
        rc_rel_new, _ = run_cli("graph-relocate", "--name", "G", "--path", str(moved_g), "--data-root", str(new_data), "--json")
        _, rec_rst = run_cli("recall", "--topic", "T", "--data-root", str(new_data), "--json")
        checks["restore_rebuilds_redacted_md_and_flags_unverified_graph"] = (
            rc_rst == 0
            and rst_out.get("status") == "restored"
            and "G" in (rst_out.get("unverified_graphs") or [])
            and rc_rec_unrel == 2
            and out_rec_unrel.get("status") == "graph_binding_unverified"
            and rc_rel_new == 0
            and (rec_rst.get("count") == 1)
            and "SECRET_B_TEXT" not in l2_restored
            and "INDIRECT_B_TEXT" not in l2_restored
            and "SECRET_CORR_B" not in l2_restored
            and "KEEP_C_TEXT" in l2_restored
        )

        # 1c. Relaxing rules back to allow NoteB must NOT auto-resurrect excluded manual_correction!
        shutil.move(str(moved_g), str(g1))
        run_cli("rules-set", "--rules", str(r_all), "--data-root", str(data_root), "--json")
        _, rec_relax = run_cli("recall", "--topic", "T", "--data-root", str(data_root), "--json")
        relax_titles = {it["title"] for it in (rec_relax.get("items") or [])}
        l2_relax = _read_all_l2(data_root)
        checks["relaxed_rules_do_not_auto_resurrect_excluded_correction"] = (
            "CorrB" not in relax_titles
            and "ItemB" not in relax_titles
            and "SECRET_CORR_B" not in l2_relax
            and "KEEP_C_TEXT" in l2_relax
        )

        # 2. Concurrent multi-Agent writes to same topic converge cleanly in L2 Markdown
        procs = [
            spawn_cli("ingest", "--topic", "T", "--title", f"ConcC{i}", "--content", f"CONC_BODY_{i}", "--kind", "experience", "--source-page", "NoteC", "--source-fp", fp_c, "--agent", f"a{i}", "--data-root", str(data_root), "--json")
            for i in range(4)
        ]
        rcs = [p.communicate(timeout=20) and p.returncode for p in procs]
        l2_final = _read_all_l2(data_root)
        checks["concurrent_same_topic_md_converges"] = (
            all(rc == 0 for rc in rcs)
            and all(f"CONC_BODY_{i}" in l2_final for i in range(4))
        )

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
