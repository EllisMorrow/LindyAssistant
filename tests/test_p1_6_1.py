"""P1.6.1 end-to-end tests proving the incremental cross-page dependency bug is completely fixed."""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from lindy_assistant.store import compute_graph_id, open_store, upsert_page_state


def run_cli(*args: str) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, "-m", "lindy_assistant", *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return proc.returncode, json.loads(proc.stdout) if proc.stdout.strip() else {}


def run_p1_6_1_tests() -> None:
    checks: dict[str, bool] = {}

    with tempfile.TemporaryDirectory(prefix="lindy_p161_") as tmp:
        tmp_path = Path(tmp)
        data_root = tmp_path / "data"
        graph = tmp_path / "graph"
        pages = graph / "pages"
        pages.mkdir(parents=True)

        (pages / "A.md").write_text(
            "- 多周期分析\n  - {{embed ((11111111-1111-1111-1111-111111111111))}}\n",
            encoding="utf-8",
        )
        (pages / "B.md").write_text(
            "- FROM_B原则\n  id:: 11111111-1111-1111-1111-111111111111\n  - 适用条件\n",
            encoding="utf-8",
        )
        rules_path = tmp_path / "rules.json"
        rules_data = {"core_pages": ["A", "B"]}
        rules_path.write_text(json.dumps(rules_data), encoding="utf-8")

        gid = compute_graph_id(graph)

        # 1. First scan establishes A -> B dependency and keeps new pages pending (not stale!)
        rc1, s1 = run_cli("scan", "--graph", str(graph), "--rules", str(rules_path), "--data-root", str(data_root), "--json")
        conn = open_store(data_root / "state.db")
        deps1 = conn.execute("SELECT src_page, dst_page FROM dependencies WHERE graph_id=?", (gid,)).fetchall()
        status_a1 = conn.execute("SELECT status FROM catalog_state WHERE graph_id=? AND page='A'", (gid,)).fetchone()[0]
        conn.close()
        checks["first_scan_establishes_dep"] = (rc1 == 0 and ("A", "B") in deps1)
        checks["first_scan_not_stale"] = (status_a1 == "pending")

        # 2. Modify ONLY A (keep embed unchanged, B untouched) -> A->B dep MUST survive!
        a_path = pages / "A.md"
        a_path.write_text(a_path.read_text(encoding="utf-8") + "- 新增普通正文行\n", encoding="utf-8")
        rc2, s2 = run_cli("scan", "--graph", str(graph), "--rules", str(rules_path), "--data-root", str(data_root), "--json")
        conn = open_store(data_root / "state.db")
        deps2 = conn.execute("SELECT src_page, dst_page FROM dependencies WHERE graph_id=?", (gid,)).fetchall()
        fp_scan_a = conn.execute("SELECT fingerprint FROM catalog_state WHERE graph_id=? AND page='A'", (gid,)).fetchone()[0]
        conn.close()
        checks["modify_a_preserves_dep_to_b"] = (rc2 == 0 and ("A", "B") in deps2)

        # 3. scan vs read fingerprint consistency (using --data-root indexed lookup)
        rc_r, read_a = run_cli("read", "--graph", str(graph), "--page", "A", "--rules", str(rules_path), "--data-root", str(data_root), "--json")
        checks["scan_read_fp_consistent"] = (rc_r == 0 and read_a["fingerprint"] == fp_scan_a and read_a["completeness"] == "complete")

        # 4. Simulate fresh summary on A containing FROM_B, then exclude B -> A MUST become stale & summary cleared!
        conn = open_store(data_root / "state.db")
        upsert_page_state(conn, gid, "A", "core", fp_scan_a, "fresh", "FROM_B")
        conn.close()

        rules_data = {"core_pages": ["A"], "exclude_pages": ["B"]}
        rules_path.write_text(json.dumps(rules_data), encoding="utf-8")
        rc3, _ = run_cli("scan", "--graph", str(graph), "--rules", str(rules_path), "--data-root", str(data_root), "--json")
        conn = open_store(data_root / "state.db")
        row_a = conn.execute("SELECT status, machine_summary FROM catalog_state WHERE graph_id=? AND page='A'", (gid,)).fetchone()
        conn.close()
        checks["exclude_b_invalidates_a_after_a_edit"] = (rc3 == 0 and row_a == ("stale", None))

        # 5. Fresh-DB full scan vs incremental scan equivalence on the final graph
        fresh_data = tmp_path / "fresh_data"
        rc_f, _ = run_cli("scan", "--graph", str(graph), "--rules", str(rules_path), "--data-root", str(fresh_data), "--json")
        conn_inc = open_store(data_root / "state.db")
        conn_fr = open_store(fresh_data / "state.db")
        inc_b = conn_inc.execute("SELECT page FROM catalog_state WHERE graph_id=? AND page='B'", (gid,)).fetchone()
        fr_b = conn_fr.execute("SELECT page FROM catalog_state WHERE graph_id=? AND page='B'", (gid,)).fetchone()
        inc_fp_a = conn_inc.execute("SELECT fingerprint FROM catalog_state WHERE graph_id=? AND page='A'", (gid,)).fetchone()
        fr_fp_a = conn_fr.execute("SELECT fingerprint FROM catalog_state WHERE graph_id=? AND page='A'", (gid,)).fetchone()
        conn_inc.close()
        conn_fr.close()
        checks["fresh_vs_incremental_consistent"] = (rc_f == 0 and inc_b is None and fr_b is None and inc_fp_a == fr_fp_a)

    all_ok = all(checks.values())
    print(json.dumps({"result": "PASS" if all_ok else "FAIL", "checks": checks}, ensure_ascii=False, indent=2))
    if not all_ok:
        raise SystemExit(1)


if __name__ == "__main__":
    run_p1_6_1_tests()
