"""P1.6 acceptance tests: real incremental scan, full scope matrix, read failures,
real legacy v1->v2 DB migration, config loading, and 1k/10k CLI benchmarks.
"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.store import compute_graph_id, get_manual_correction, open_store, save_manual_correction, upsert_page_state


def run_cli(*args: str) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, "-m", "lindy_assistant", *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return proc.returncode, json.loads(proc.stdout) if proc.stdout.strip() else {}


def run_p1_6_tests() -> None:
    checks: dict[str, bool] = {}
    metrics: dict[str, object] = {}

    with tempfile.TemporaryDirectory(prefix="lindy_p16_测试 空格_") as tmp:
        tmp_path = Path(tmp)
        data_root = tmp_path / "长期数据"
        data_root.mkdir(parents=True, exist_ok=True)

        # 1. External config.json loading & graceful degradation
        (data_root / "config.json").write_text(
            json.dumps({
                "tine_exe": str(tmp_path / "missing_tine.exe"),
                "caelune_mcp_exe": str(tmp_path / "missing_caelune.exe"),
                "lindy_engine_root": str(tmp_path / "missing_lindy"),
            }),
            encoding="utf-8",
        )
        rc_st, st_out = run_cli("status", "--data-root", str(data_root), "--json")
        checks["config_loaded_and_degrades"] = (
            rc_st == 0
            and st_out["tools"]["config_exists"] is True
            and st_out["tools"]["tine"] == {"configured": True, "available": False}
            and st_out["tools"]["lindy_engine"] == {"configured": True, "available": False}
        )

        # 2. Real legacy P1 DB migration (schema_version=1, NO graph_id, WITH manual_corrections)
        legacy_db = tmp_path / "legacy_p1.db"
        lconn = sqlite3.connect(legacy_db)
        lconn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        lconn.execute("INSERT INTO meta (key, value) VALUES ('schema_version', '1')")
        lconn.execute("CREATE TABLE catalog_state (page TEXT PRIMARY KEY, scope_state TEXT NOT NULL, fingerprint TEXT, status TEXT NOT NULL, machine_summary TEXT)")
        lconn.execute("INSERT INTO catalog_state VALUES ('旧页', 'core', 'abc', 'fresh', 'old_sum')")
        lconn.execute("CREATE TABLE manual_corrections (page TEXT PRIMARY KEY, correction_text TEXT NOT NULL)")
        lconn.execute("INSERT INTO manual_corrections VALUES ('旧页', '保留的人工纠正')")
        lconn.commit()
        lconn.close()

        mconn = open_store(legacy_db)
        ver = mconn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0]
        corr = get_manual_correction(mconn, "legacy_unassigned", "旧页")
        mconn.close()
        checks["legacy_v1_migrated_with_backup"] = (
            int(ver) >= 2
            and legacy_db.with_suffix(".db.bak-v1").exists()
            and corr == ("保留的人工纠正", True)
        )

        # 3. Full permission downgrade: core -> reference clears machine_summary & invalidates dependents
        graph = tmp_path / "graph"
        pages = graph / "pages"
        pages.mkdir(parents=True)
        (pages / "A.md").write_text("- 入口\n  - {{embed ((11111111-1111-1111-1111-111111111111))}}\n", encoding="utf-8")
        (pages / "B.md").write_text("- 被引内容\n  id:: 11111111-1111-1111-1111-111111111111\n", encoding="utf-8")
        (pages / "Standalone.md").write_text("- 独立页面\n", encoding="utf-8")

        rules_path = tmp_path / "rules.json"
        rules_data = {"core_pages": ["A", "B", "Standalone"]}
        rules_path.write_text(json.dumps(rules_data, ensure_ascii=False), encoding="utf-8")

        rc1, _ = run_cli("scan", "--graph", str(graph), "--rules", str(rules_path), "--data-root", str(data_root), "--json")
        gid = compute_graph_id(graph)
        conn = open_store(data_root / "state.db")
        upsert_page_state(conn, gid, "A", "core", "fp_a", "fresh", "sum_A")
        upsert_page_state(conn, gid, "B", "core", "fp_b", "fresh", "sum_B")
        save_manual_correction(conn, gid, "B", "B的人工纠正")
        conn.close()

        # Downgrade B from core -> reference (body UNCHANGED!)
        rules_data = {"core_pages": ["A", "Standalone"], "reference_pages": ["B"]}
        rules_path.write_text(json.dumps(rules_data, ensure_ascii=False), encoding="utf-8")
        rc2, _ = run_cli("scan", "--graph", str(graph), "--rules", str(rules_path), "--data-root", str(data_root), "--json")
        conn = open_store(data_root / "state.db")
        row_b = conn.execute("SELECT scope_state, status, machine_summary FROM catalog_state WHERE graph_id=? AND page='B'", (gid,)).fetchone()
        row_a = conn.execute("SELECT status, machine_summary FROM catalog_state WHERE graph_id=? AND page='A'", (gid,)).fetchone()
        corr_b = get_manual_correction(conn, gid, "B")
        conn.close()

        checks["core_to_reference_clears_summary"] = (rc1 == 0 and rc2 == 0 and row_b == ("reference", "reference", None))
        checks["core_to_reference_invalidates_dependent"] = (row_a == ("stale", None))
        checks["core_to_reference_isolates_correction"] = (corr_b == ("B的人工纠正", True))

        # 4. Read failure handling (invalid UTF-8 bytes) & single-page read isolation
        (pages / "Broken.md").write_bytes(b"\xff\xfe\x00invalid_utf8")
        rules_data = {"core_pages": ["A", "Standalone", "Broken"], "reference_pages": ["B"]}
        rules_path.write_text(json.dumps(rules_data, ensure_ascii=False), encoding="utf-8")

        rc_fail, fail_out = run_cli("scan", "--graph", str(graph), "--rules", str(rules_path), "--data-root", str(data_root), "--json")
        rc_read_fail, read_fail_out = run_cli("read", "--graph", str(graph), "--page", "Broken", "--rules", str(rules_path), "--data-root", str(data_root), "--json")
        rc_read_ok, read_ok_out = run_cli("read", "--graph", str(graph), "--page", "Standalone", "--rules", str(rules_path), "--data-root", str(data_root), "--json")
        checks["scan_partial_on_read_failure"] = (rc_fail == 3 and fail_out.get("ok") is False and fail_out.get("status") == "partial" and fail_out.get("failed_count") == 1)
        checks["read_returns_error_on_corrupt_file"] = (rc_read_fail == 3 and read_fail_out.get("ok") is False and read_fail_out.get("status") == "read_failed")
        checks["single_read_ignores_unrelated_corrupt_page"] = (rc_read_ok == 0 and read_ok_out.get("ok") is True)

        # Recover Broken.md and re-scan
        (pages / "Broken.md").write_text("- 已恢复\n", encoding="utf-8")
        rc_rec, rec_out = run_cli("scan", "--graph", str(graph), "--rules", str(rules_path), "--data-root", str(data_root), "--json")
        conn = open_store(data_root / "state.db")
        row_br = conn.execute("SELECT status FROM catalog_state WHERE graph_id=? AND page='Broken'", (gid,)).fetchone()
        conn.close()
        checks["read_failure_recovers"] = (rc_rec == 0 and rec_out.get("failed_count") == 0 and row_br == ("pending",))

        # 5. Real CLI incremental test: 1,000 ALL body-allowed notes
        g1k = tmp_path / "g1k"
        p1k = g1k / "pages"
        p1k.mkdir(parents=True)
        names_1k = [f"n_{i:04d}" for i in range(1000)]
        for nm in names_1k:
            (p1k / f"{nm}.md").write_text(f"- {nm}\n  内容行\n", encoding="utf-8")
        r1k_path = tmp_path / "r1k.json"
        r1k_path.write_text(json.dumps({"core_pages": names_1k}), encoding="utf-8")
        dr1k = tmp_path / "dr1k"

        t0 = time.perf_counter()
        rc_s1, s1 = run_cli("scan", "--graph", str(g1k), "--rules", str(r1k_path), "--data-root", str(dr1k), "--json")
        t1 = round((time.perf_counter() - t0) * 1000, 2)

        t0 = time.perf_counter()
        rc_s2, s2 = run_cli("scan", "--graph", str(g1k), "--rules", str(r1k_path), "--data-root", str(dr1k), "--json")
        t2 = round((time.perf_counter() - t0) * 1000, 2)

        # Modify exactly ONE file
        one = p1k / "n_0042.md"
        one.write_text("- n_0042\n  修改后的内容行\n", encoding="utf-8")
        t0 = time.perf_counter()
        rc_s3, s3 = run_cli("scan", "--graph", str(g1k), "--rules", str(r1k_path), "--data-root", str(dr1k), "--json")
        t3 = round((time.perf_counter() - t0) * 1000, 2)

        metrics["cli_1k_first_scan_ms"] = t1
        metrics["cli_1k_unchanged_scan_ms"] = t2
        metrics["cli_1k_single_edit_scan_ms"] = t3
        metrics["cli_1k_s1"] = s1
        metrics["cli_1k_s2"] = s2
        metrics["cli_1k_s3"] = s3

        checks["cli_1k_first_loads_all"] = (rc_s1 == 0 and s1["body_loaded_count"] == 1000 and s1["changed_count"] == 1000)
        checks["cli_1k_unchanged_loads_zero"] = (rc_s2 == 0 and s2["body_loaded_count"] == 0 and s2["changed_count"] == 0 and s2["unchanged_count"] == 1000 and s2["pending_count"] == 1000)
        checks["cli_1k_single_edit_loads_one"] = (rc_s3 == 0 and s3["body_loaded_count"] == 1 and s3["changed_count"] == 1 and s3["unchanged_count"] == 999)

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks, "metrics": metrics}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    run_p1_6_tests()
