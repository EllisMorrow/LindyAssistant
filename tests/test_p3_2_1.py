"""P3.2.1 regression tests: live source freshness on ingest & exact recall JSON budget (zero private data)."""
from __future__ import annotations

import json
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

    with tempfile.TemporaryDirectory(prefix="lindy_p3_2_1_") as tmp:
        root = Path(tmp)
        data_root = root / "data"
        graph = root / "graph"
        (graph / "pages" / "sub").mkdir(parents=True)

        p_a = graph / "pages" / "NoteA.md"
        p_b = graph / "pages" / "NoteB.md"
        p_s = graph / "pages" / "SecretS.md"
        p_a.write_text("- Original A\n  - ((99999999-9999-9999-9999-999999999999))\n", encoding="utf-8")
        p_b.write_text("- Original B\n", encoding="utf-8")
        p_s.write_text("- SECRET\n", encoding="utf-8")

        rules_file = root / "rules.json"
        rules_file.write_text(
            json.dumps({"core_pages": ["NoteA", "NoteB"], "exclude_pages": ["SecretS"]}),
            encoding="utf-8",
        )

        run_cli("graph-add", "--path", str(graph), "--name", "G", "--default", "--data-root", str(data_root), "--json")
        run_cli("rules-set", "--rules", str(rules_file), "--data-root", str(data_root), "--json")
        run_cli("scan", "--data-root", str(data_root), "--json")

        _, rd_a = run_cli("read", "--page", "NoteA", "--no-expand", "--data-root", str(data_root), "--json")
        old_fp_a = str(rd_a["primary_fingerprint"])
        _, rd_b = run_cli("read", "--page", "NoteB", "--no-expand", "--data-root", str(data_root), "--json")
        fp_b = str(rd_b["primary_fingerprint"])

        # 1. Unchanged source writes cleanly
        rc_ok, ok_out = run_cli(
            "ingest", "--topic", "T", "--title", "FreshOK", "--content", "Valid claim from B",
            "--kind", "candidate", "--source-page", "NoteB", "--source-fp", fp_b,
            "--primary-only", "--independent-primary-evidence",
            "--data-root", str(data_root), "--json",
        )
        checks["unchanged_source_writes_ok"] = (rc_ok == 0 and ok_out.get("ok") is True)

        # 2. GPT EXACT REPRO: modify NoteA on disk WITHOUT re-scan, try ingest with old_fp_a -> REJECTED!
        p_a.write_text("- COMPLETELY REWRITTEN A\n  - ((99999999-9999-9999-9999-999999999999))\n", encoding="utf-8")
        rc_chg, out_chg = run_cli(
            "ingest", "--topic", "T", "--title", "StaleWrite", "--content", "Based on old A",
            "--kind", "candidate", "--source-page", "NoteA", "--source-fp", old_fp_a,
            "--primary-only", "--independent-primary-evidence",
            "--data-root", str(data_root), "--json",
        )
        checks["modified_source_blocks_old_fp_without_scan"] = (
            rc_chg == 2 and out_chg.get("result") == "source_changed_on_disk_rescan_required"
        )

        # 3. Deleted/missing source rejected
        p_a.unlink()
        rc_del, out_del = run_cli(
            "ingest", "--topic", "T", "--title", "DelWrite", "--content", "Based on deleted A",
            "--kind", "candidate", "--source-page", "NoteA", "--source-fp", old_fp_a,
            "--primary-only", "--independent-primary-evidence",
            "--data-root", str(data_root), "--json",
        )
        checks["deleted_source_rejected"] = (
            rc_del == 2 and out_del.get("result") == "source_missing_or_moved_rescan_required"
        )

        # 4. Ambiguous collision blocks ingest before write
        p_a.write_text("- Rebuilt A\n", encoding="utf-8")
        dup_a = graph / "pages" / "sub" / "NoteA.md"
        dup_a.write_text("- Dup A\n", encoding="utf-8")
        rc_amb, out_amb = run_cli(
            "ingest", "--topic", "T", "--title", "AmbWrite", "--content", "Based on ambiguous A",
            "--kind", "candidate", "--source-page", "NoteA", "--source-fp", old_fp_a,
            "--primary-only", "--independent-primary-evidence",
            "--data-root", str(data_root), "--json",
        )
        dup_a.unlink()
        checks["ambiguous_source_rejected_on_ingest"] = (
            rc_amb == 2 and out_amb.get("result") == "source_ambiguous_rescan_required"
        )

        # 5. Re-scan + re-read allows normal write with new fingerprint
        run_cli("scan", "--data-root", str(data_root), "--json")
        _, rd_a2 = run_cli("read", "--page", "NoteA", "--no-expand", "--data-root", str(data_root), "--json")
        new_fp_a = str(rd_a2["primary_fingerprint"])
        rc_reok, _ = run_cli(
            "ingest", "--topic", "T", "--title", "UpdatedOK", "--content", "Valid claim from updated A",
            "--kind", "candidate", "--source-page", "NoteA", "--source-fp", new_fp_a,
            "--primary-only", "--independent-primary-evidence",
            "--data-root", str(data_root), "--json",
        )
        checks["rescan_and_reread_allows_write"] = (rc_reok == 0 and new_fp_a != old_fp_a)

        # 6. Excluded page denied before live disk read
        rc_ex, out_ex = run_cli(
            "ingest", "--topic", "T", "--title", "ExWrite", "--content", "Leak",
            "--kind", "candidate", "--source-page", "SecretS", "--source-fp", "0000000000000000",
            "--primary-only", "--independent-primary-evidence",
            "--data-root", str(data_root), "--json",
        )
        checks["excluded_page_blocked_before_disk_read"] = (
            rc_ex == 2 and "source_revoked_by_rules" in str(out_ex.get("result", ""))
        )

        # 7. Default recall still excludes candidates + exact JSON budget boundary (never exceeds max_chars even by 1!)
        _, rec_def = run_cli("recall", "--topic", "T", "--data-root", str(data_root), "--json")
        _, rec_full = run_cli("recall", "--topic", "T", "--candidates-only", "--max-chars", "8000", "--data-root", str(data_root), "--json")
        cands_full = rec_full.get("candidates") or []
        exact_1_len = len(json.dumps([cands_full[0]], ensure_ascii=False)) if cands_full else 0
        _, rec_minus1 = run_cli("recall", "--topic", "T", "--candidates-only", "--max-chars", str(max(1, exact_1_len - 1)), "--data-root", str(data_root), "--json")
        _, rec_exact = run_cli("recall", "--topic", "T", "--candidates-only", "--max-chars", str(exact_1_len), "--data-root", str(data_root), "--json")
        len_minus1 = len(json.dumps(rec_minus1.get("candidates") or [], ensure_ascii=False))
        len_exact = len(json.dumps(rec_exact.get("candidates") or [], ensure_ascii=False))
        checks["exact_recall_budget_and_default_isolation"] = (
            rec_def.get("count") == 0
            and len_minus1 <= max(1, exact_1_len - 1)
            and len_exact <= exact_1_len
            and (rec_exact.get("candidate_count") or 0) >= 1
            and int((rec_minus1.get("budget") or {}).get("omitted_count", 0)) >= 1
        )

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
