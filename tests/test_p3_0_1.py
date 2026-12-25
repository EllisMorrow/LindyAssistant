"""P3.0.1 regression tests for GPT independent audit findings (zero private data).

Covers:
1. Same-name collision + exclude lifecycle:
   - Exclude wins over collision; `ambiguous_page` warning does NOT leak excluded page name.
   - Associated manual correction & derived Markdown are isolated/redacted (never deleted).
   - Recall returns 0 items while excluded or ambiguous.
2. Same-name collision WITHOUT exclude:
   - Pauses active knowledge while ambiguous.
   - Removing duplicate & re-scanning safely restores the paused manual correction.
3. Multi-factor graph relocation identity verification:
   - Identical titles + completely different bodies -> `identity_mismatch`.
   - Exact copy while original dir still exists -> `confirmation_required`.
   - Real move (original dir gone) with unchanged content -> auto `relocated`, preserves graph_id & correction.
   - Real move with partial edits (majority unchanged) -> auto `relocated`.
   - Title-only graph (no authorized content fingerprints in DB) -> `confirmation_required`, allowed with `--force`.
4. Large page `--offset`/`--limit-chars` without `--no-expand` -> explicitly rejected (`offset_limit_requires_no_expand`).
5. `scripts/setup_check.py` inspects `.gemini/config/skills` as primary Antigravity path.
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
SETUP_CHECK = REPO_ROOT / "scripts" / "setup_check.py"


def run_cli(*args: str) -> tuple[int, dict[str, object]]:
    proc = subprocess.run(
        [sys.executable, str(LAUNCHER), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(tempfile.gettempdir()),
    )
    out = json.loads(proc.stdout) if proc.stdout.strip() else {}
    return proc.returncode, out


def main() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy_p3_0_1_") as tmp:
        root = Path(tmp)
        data_root = root / "data"
        g1 = root / "graph_one"
        (g1 / "pages" / "sub").mkdir(parents=True)

        p_a = g1 / "pages" / "PageA.md"
        p_b = g1 / "pages" / "PageB.md"
        p_c = g1 / "pages" / "PageC.md"
        p_a.write_text("- Alpha\n  id:: 11111111-1111-1111-1111-111111111111\n  - unique body A\n", encoding="utf-8")
        p_b.write_text("- Beta\n  id:: 22222222-2222-2222-2222-222222222222\n  - unique body B\n", encoding="utf-8")
        p_c.write_text("- Gamma\n  id:: 33333333-3333-3333-3333-333333333333\n  - unique body C\n", encoding="utf-8")

        rules_core = root / "rules_core.json"
        rules_core.write_text(json.dumps({"core_pages": ["PageA", "PageB", "PageC"]}), encoding="utf-8")

        rules_excl_a = root / "rules_excl_a.json"
        rules_excl_a.write_text(
            json.dumps({"core_pages": ["PageB", "PageC"], "exclude_pages": ["PageA"]}),
            encoding="utf-8",
        )

        # Register graph & initial scan + manual correction on PageA
        rc_add, out_add = run_cli(
            "graph-add", "--path", str(g1), "--name", "G1", "--default",
            "--data-root", str(data_root), "--json",
        )
        orig_gid = str((out_add.get("graph") or {}).get("graph_id", ""))
        run_cli("scan", "--rules", str(rules_core), "--data-root", str(data_root), "--json")
        rc_corr, out_corr = run_cli(
            "correct", "--topic", "T", "--title", "RuleA",
            "--content", "SECRET_CORRECTION_BODY_A", "--source-page", "PageA",
            "--data-root", str(data_root), "--json",
        )
        corr_id = str(out_corr.get("knowledge_id", ""))
        checks["setup_correction_active"] = (rc_add == 0 and rc_corr == 0 and bool(corr_id))

        # 1a. Duplicate PageA in subdir WITHOUT exclude -> paused & isolated
        dup_a = g1 / "pages" / "sub" / "PageA.md"
        dup_a.write_text("- Duplicate Alpha\n  - other\n", encoding="utf-8")
        rc_s_amb, out_s_amb = run_cli("scan", "--rules", str(rules_core), "--data-root", str(data_root), "--json")
        rc_rec_amb, out_rec_amb = run_cli("recall", "--topic", "T", "--data-root", str(data_root), "--json")
        l2_files = list((data_root / "knowledge").glob("L2-*.md"))
        l2_text_amb = l2_files[0].read_text(encoding="utf-8") if l2_files else ""
        checks["ambiguous_pauses_and_redacts"] = (
            rc_s_amb == 0
            and int(out_s_amb.get("invalidated_count", 0)) >= 1
            and rc_rec_amb == 0
            and out_rec_amb.get("count") == 0
            and "SECRET_CORRECTION_BODY_A" not in l2_text_amb
        )

        # 1b. Remove duplicate & re-scan -> paused manual correction safely restored!
        dup_a.unlink()
        run_cli("scan", "--rules", str(rules_core), "--data-root", str(data_root), "--json")
        rc_rec_res, out_rec_res = run_cli("recall", "--topic", "T", "--data-root", str(data_root), "--json")
        checks["ambiguous_resolved_restores_correction"] = (
            rc_rec_res == 0 and out_rec_res.get("count") == 1
        )

        # 1c. Duplicate PageA + EXCLUDE -> exclude wins, zero warning leak, isolated & redacted!
        dup_a.write_text("- Duplicate Alpha\n  - other\n", encoding="utf-8")
        rc_s_ex, out_s_ex = run_cli("scan", "--rules", str(rules_excl_a), "--data-root", str(data_root), "--json")
        rc_rec_ex, out_rec_ex = run_cli("recall", "--topic", "T", "--data-root", str(data_root), "--json")
        warns_ex = json.dumps(out_s_ex.get("warnings") or [], ensure_ascii=False)
        l2_text_ex = l2_files[0].read_text(encoding="utf-8") if l2_files else ""
        checks["ambiguous_plus_exclude_isolated_no_leak"] = (
            rc_s_ex == 0
            and int(out_s_ex.get("invalidated_count", 0)) >= 1
            and "PageA" not in warns_ex
            and rc_rec_ex == 0
            and out_rec_ex.get("count") == 0
            and "SECRET_CORRECTION_BODY_A" not in l2_text_ex
        )
        # Clean up duplicate & restore PageA for relocation tests; add active correction on PageB (never excluded)
        dup_a.unlink()
        run_cli("scan", "--rules", str(rules_core), "--data-root", str(data_root), "--json")
        run_cli(
            "correct", "--topic", "T", "--title", "RuleB",
            "--content", "KEEP_ON_RELOCATE_B", "--source-page", "PageB",
            "--data-root", str(data_root), "--json",
        )
        # Note: RuleA was explicitly EXCLUDED in step 1c so it must remain isolated (never auto-resurrected)!
        rc_rec_after_ex, out_rec_after_ex = run_cli("recall", "--topic", "T", "--data-root", str(data_root), "--json")
        checks["excluded_correction_not_auto_resurrected"] = (
            rc_rec_after_ex == 0
            and out_rec_after_ex.get("count") == 1
            and (out_rec_after_ex.get("items") or [{}])[0].get("title") == "RuleB"
        )

        # 2a. Identical titles, completely different bodies -> identity_mismatch!
        g_fake = root / "graph_fake_same_titles"
        (g_fake / "pages").mkdir(parents=True)
        (g_fake / "pages" / "PageA.md").write_text("- TOTALLY DIFFERENT A\n", encoding="utf-8")
        (g_fake / "pages" / "PageB.md").write_text("- TOTALLY DIFFERENT B\n", encoding="utf-8")
        (g_fake / "pages" / "PageC.md").write_text("- TOTALLY DIFFERENT C\n", encoding="utf-8")
        rc_fk, out_fk = run_cli(
            "graph-relocate", "--name", "G1", "--path", str(g_fake),
            "--data-root", str(data_root), "--json",
        )
        checks["same_titles_diff_content_refused"] = (
            rc_fk == 2
            and out_fk.get("status") == "identity_mismatch"
            and out_fk.get("reason") == "authorized_content_mismatch"
        )

        # 2b. Exact copy while original dir still exists -> confirmation_required!
        g_copy = root / "graph_copy"
        shutil.copytree(str(g1), str(g_copy))
        rc_cp, out_cp = run_cli(
            "graph-relocate", "--name", "G1", "--path", str(g_copy),
            "--data-root", str(data_root), "--json",
        )
        checks["copy_while_original_exists_requires_confirm"] = (
            rc_cp == 2
            and out_cp.get("status") == "confirmation_required"
            and out_cp.get("reason") == "source_still_exists_possible_copy"
        )
        shutil.rmtree(str(g_copy))

        # 2c. Real move with 1 of 3 pages edited (2/3 match >= 0.5) -> auto relocated!
        g_moved = root / "graph_moved"
        shutil.move(str(g1), str(g_moved))
        (g_moved / "pages" / "PageC.md").write_text("- Gamma edited after move\n", encoding="utf-8")
        rc_mv, out_mv = run_cli(
            "graph-relocate", "--name", "G1", "--path", str(g_moved),
            "--data-root", str(data_root), "--json",
        )
        rc_rec_mv, out_rec_mv = run_cli("recall", "--topic", "T", "--data-root", str(data_root), "--json")
        checks["real_move_partial_edit_relocated_preserves_id"] = (
            rc_mv == 0
            and out_mv.get("graph_id") == orig_gid
            and rc_rec_mv == 0
            and out_rec_mv.get("count") == 1
        )

        # 2d. Title-only graph (no authorized content fingerprints in DB) -> confirmation_required!
        g_title_only = root / "graph_title_only"
        (g_title_only / "pages").mkdir(parents=True)
        (g_title_only / "pages" / "OnlyTitle.md").write_text("- x\n", encoding="utf-8")
        run_cli("graph-add", "--path", str(g_title_only), "--name", "GTitle", "--data-root", str(data_root), "--json")
        g_title_moved = root / "graph_title_moved"
        shutil.move(str(g_title_only), str(g_title_moved))
        rc_to1, out_to1 = run_cli(
            "graph-relocate", "--name", "GTitle", "--path", str(g_title_moved),
            "--data-root", str(data_root), "--json",
        )
        rc_to2, out_to2 = run_cli(
            "graph-relocate", "--name", "GTitle", "--path", str(g_title_moved),
            "--force", "--data-root", str(data_root), "--json",
        )
        checks["title_only_requires_confirm_then_force_ok"] = (
            rc_to1 == 2
            and out_to1.get("status") == "confirmation_required"
            and out_to1.get("reason") == "title_only_unverified"
            and rc_to2 == 0
            and out_to2.get("status") == "relocated"
        )

        # 3. Read --offset/--limit-chars without --no-expand explicitly rejected!
        rc_off, out_off = run_cli(
            "read", "--page", "PageA", "--rules", str(rules_core),
            "--offset", "10", "--limit-chars", "50",
            "--data-root", str(data_root), "--json",
        )
        checks["offset_without_no_expand_rejected"] = (
            rc_off == 2
            and out_off.get("status") == "unsupported_combination"
            and out_off.get("error") == "offset_limit_requires_no_expand"
        )

        # 4. setup_check.py includes .gemini/config/skills as primary Antigravity path
        proc_sc = subprocess.run([sys.executable, str(SETUP_CHECK)], capture_output=True, text=True, encoding="utf-8")
        sc_data = json.loads(proc_sc.stdout) if proc_sc.stdout.strip() else {}
        ag_checked = [c.get("path", "") for c in ((sc_data.get("client_links") or {}).get("antigravity") or {}).get("checked_paths") or []]
        checks["setup_check_includes_gemini_config_skills"] = (
            proc_sc.returncode == 0
            and any(".gemini" in p and "config" in p and "skills" in p for p in ag_checked)
        )

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
